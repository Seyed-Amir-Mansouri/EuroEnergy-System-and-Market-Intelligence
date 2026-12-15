"""Incomplete markets remain ineligible even with a complete observation panel."""

import numpy as np
import pandas as pd
import pytest

from euroenergy import routing_diagnostic as diagnostic
from euroenergy import routing_grid, routing_national, routing_reconciliation, validation_plan
from euroenergy.balkan_grid_audit import BORDERS
from euroenergy.routing_plan import PLAN_DIGEST, read_routing_plan


def test_partial_geography_is_explicit_and_never_qualifies(tmp_path, monkeypatch):
    plan = read_routing_plan()
    areas = sorted({diagnostic.MARKET_AREA.get(c, c) for c in diagnostic.COUNTRIES if c not in {"BA", "MD", "AL", "UA"}})
    summary = {"market_areas": areas, "market_corridors": 65, "price_panel": {"plan_sha256": PLAN_DIGEST}}
    diagnostic.check_partial(plan, "national-eur", summary)
    monkeypatch.setattr(validation_plan, "check_settings", lambda *_: "june")
    with pytest.raises(ValueError, match="frozen"):
        validation_plan.check_cases(plan, [tmp_path/"national-eur"], [summary])
    replaced = {**summary, "market_areas": [*areas[1:], "BA"]}
    with pytest.raises(ValueError, match="omissions"):
        diagnostic.check_partial(plan, "national-eur", replaced)
    assert plan["cases"]["national-eur"]["areas"] == 33


def test_june_official_queries_have_no_market_role():
    queries, header = routing_national.configuration()
    assert header["usage"] == "coverage_check_only"
    assert header["source_publication_history_verified"] is False
    assert set(queries) == {"A65-MD", "A65-BA", "A65-DK1", "A65-DK2", "A75-MD"}
    for query in queries.values():
        assert query["periodStart"] == "202606010000" and query["periodEnd"] == "202606150000"
        assert query["processType"] == "A16"
        assert ("in_Domain" in query) == (query["documentType"] == "A75")


def test_schedules_use_all_four_quarters_and_exclude_physical_measurements():
    times = routing_grid.CLOCK[:8]
    keep = pd.Series(True, times)
    keep.iloc[0] = False
    evidence = {("A09", "BG", "RS"): pd.Series([50., 4.], times[::4]),
                ("A11", "BG", "RS"): pd.Series([0., 0.], times[::4])}
    trades = pd.DataFrame({"BG--RS": np.arange(8.)}, index=times)
    borders = pd.DataFrame({"fixed_trade": [True]}, index=["BG--RS"])
    result = diagnostic.regional_score(trades, borders, evidence, keep)
    assert result["BG--RS"]["fixed"] and result["BG--RS"]["minutes"] == 60
    assert result["BG--RS"]["error"] == {"count": 1, "mae_mw": 1.5, "bias_mw": 1.5}
    with pytest.raises(ValueError, match="Incomplete"):
        diagnostic.regional_score(trades.iloc[1:], borders, evidence, keep)


def test_gross_trade_reduction_requires_net_positions_and_fixed_schedule():
    borders = pd.DataFrame({"fixed_trade": [False]*3, "origin": ["A", "B", "C"],
                            "destination": ["B", "C", "A"]}, index=["a", "b", "c"])
    before = pd.DataFrame([[3., 2., 1.]], columns=borders.index)
    after = before-1.
    result = routing_reconciliation.trade_changes(before, after, borders)
    assert result["max_net_position_change_mw"] == 0 and result["gross_reduction_mwh"] == .75
    with pytest.raises(ValueError, match="net position"):
        routing_reconciliation.trade_changes(before, after.assign(c=0.1), borders)
    borders.loc["a", "fixed_trade"] = True
    with pytest.raises(ValueError, match="fixed trade"):
        routing_reconciliation.trade_changes(before, after, borders)


def test_unserved_lower_bound_needs_fixed_imports_and_exhausted_offers():
    balance = pd.DataFrame({"area": ["IE"], "utc_start": [0], "demand_mw": [17.], "unserved_mw": [2.]})
    available = pd.DataFrame({"IE": [11.]})
    trades = pd.DataFrame({"GB--IE": [4.]})
    borders = pd.DataFrame({"fixed_trade": [True], "origin": ["GB"], "destination": ["IE"]}, index=trades.columns)
    assert routing_reconciliation.shortfalls(balance, available, trades, borders)["IE"]["bound_mwh"] == 0.5
    with pytest.raises(ValueError, match="explain"):
        routing_reconciliation.shortfalls(balance, available+1, trades, borders)
    with pytest.raises(ValueError, match="isolated"):
        routing_reconciliation.shortfalls(balance, available, trades, borders.assign(fixed_trade=False))


def test_grid_comparison_rejects_changed_bus_loads_and_unmatched_hour():
    times = routing_grid.NOON
    assert len(times) == 28 and times[0] == pd.Timestamp("2026-06-08T12:00Z")
    frame = pd.DataFrame(1., index=times, columns=BORDERS)
    meters = routing_grid.audit.hourly(frame, times=times)
    assert meters.shape == (7, 7)
    with pytest.raises(ValueError):
        routing_grid.audit.hourly(frame.iloc[:-1], times=times)
    row = {"case": "both", "market_case": "both", "utc_start": times[0].isoformat(), "inputs_sha256": "a"}
    reports = {"original": {"solutions": [row]}, "extended": {"solutions": [{**row, "inputs_sha256": "b"}]}}
    with pytest.raises(ValueError, match="altered"):
        routing_grid.compare(reports, meters)
