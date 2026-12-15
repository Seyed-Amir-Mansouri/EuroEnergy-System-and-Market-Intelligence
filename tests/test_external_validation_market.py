import pandas as pd
import pytest

from euroenergy.external_trade import BORDERS, compare, national, perimeter
from euroenergy.external_trade_grid import structure
from euroenergy.external_trade_grid_audit import POLAND
from euroenergy.external_trade_verify import native_values
from euroenergy.external_validation_grid import FIXED, FREE, LINKS, grid_tests, scores
from euroenergy.external_validation_market import market_tests, prepare
from euroenergy.external_validation_noon import corridor
from euroenergy.external_validation_plan import load_evidence
from euroenergy.external_validation_sources import border_requests


def test_incomplete_italian_panel_blocks_frozen_comparison_before_solving(tmp_path):
    with pytest.raises(ValueError, match="Incomplete load panel"):
        prepare(tmp_path, tmp_path, "winter_trade")
    assert load_evidence("summer_trade")["complete_load_inputs"]


def test_native_trade_clock_and_missing_meter_do_not_shorten_matched_pairs():
    clock = border_requests("winter_trade")[0]
    values = {national(pair): pd.Series(10., index=clock) for pair in BORDERS}
    included = {a for a, _ in values}
    trade, links = perimeter(values, included, dict.fromkeys(included, 60), timeline=clock)
    evidence = {"links": links}
    raw = {"unix_seconds": [int(t.timestamp()) for t in clock[::4]],
           "countries": [{"name": "Malta", "data": [0.01]*168}]}
    assert (native_values(raw, "MT", 60, clock=clock) == 10.).all()
    with pytest.raises(ValueError, match="Missing"):
        native_values(raw, "MT", 60)
    observed = {(kind, pair): trade[pair].copy() for kind in ("A09", "A11") for pair in BORDERS}
    records = {f"{kind}-{a}-to-{b}": {"native_minutes": 15} for kind, pair in observed
               for a, b in (pair, pair[::-1])}
    observed["A11", BORDERS[0]].iloc[2] = float("nan")
    observed["A09", BORDERS[1]][:] = float("nan")
    with pytest.raises(ValueError, match="matching"):
        compare(trade, evidence, observed, {"documents": records})
    result = compare(trade, evidence, observed, {"documents": records}, partial=True)
    assert result["--".join(BORDERS[0])]["A11"]["count"] == 167
    assert result["--".join(BORDERS[0])]["A09"]["count"] == 168
    assert result["--".join(BORDERS[1])]["A09"]["mae_mw"] is None


def test_external_grid_distinguishes_native_and_hourly_errors_and_rejects_missing_meters():
    clock = border_requests("summer_trade")[0]
    observed = pd.DataFrame(0., index=clock, columns=LINKS+["--".join(p) for p in FREE+FIXED])
    rows = [{"utc_start": t.isoformat(), "exports_mw": {**dict.fromkeys(observed, 0.), "GR--AL": 0.,
                                                       POLAND: (-1.)**i}} for i, t in enumerate(clock)]
    metrics = scores(rows, observed)
    assert metrics["external_hourly"]["count"] == 1344 and metrics["external_hourly"]["mae_mw"] == 0.
    assert metrics["poland_quarter_hourly"]["mae_mw"] == 1.
    assert metrics["other_balkan_hourly"]["count"] == 1008
    observed.iloc[0, 0] = float("nan")
    with pytest.raises(ValueError):
        scores(rows, observed)


def test_static_network_hash_includes_ratings_but_excludes_interval_results():
    branches = pd.DataFrame({"bus0": ["a", "b"], "bus1": ["b", "c"], "kind": ["lines", "lines"],
                             "area0": ["GR", "AL"], "area1": ["AL", "ME"], "rating_mw": [200., 100.],
                             "susceptance_mw": [11., 12.], "unconstrained_flow_mw": [20., 35.]},
                            index=pd.Index(["first", "second"], name="branch"))
    assert structure(branches) == structure(branches.assign(unconstrained_flow_mw=55., utc_start="later"))
    assert structure(branches) != structure(branches.assign(rating_mw=201.))
    assert structure(branches) != structure(branches.assign(area0="ME"))
    assert structure(branches) != structure(branches.iloc[::-1])


def test_link_probe_excludes_other_swedish_converters_and_requires_dedicated_terminals():
    branches = pd.DataFrame({"bus0": ["a", "a", "b", "c"], "bus1": ["b", "x", "y", "x"],
                             "kind": ["links", "converters", "converters", "converters"],
                             "rating_mw": [1200., 1200., 1200., 800.]},
                            index=["relation/8184633-300-DC", "conv-a", "conv-b", "conv-c"])
    assert corridor(branches).tolist() == [0, 1, 2]
    branches.loc["conv-c", "bus0"] = "b"
    with pytest.raises(ValueError, match="circuit"):
        corridor(branches)


def test_primary_improvements_are_strict_and_guards_separate():
    base = {"price_eur_per_mwh": {"mae": 2.}, "spread_eur_per_mwh": {"mae": 2.},
            "unserved_mwh": 1., "artificial_supply_mwh": 1., "artificial_absorption_mwh": 1.}
    assert not market_tests({"reference": base, "network": base})["less_unserved_energy"]
    result = market_tests({"reference": base, "network": dict(base, unserved_mwh=0., artificial_supply_mwh=2.)})
    assert result["less_unserved_energy"] and not result["assistance_guard"]
    controls = {"external_hourly": {"mae_mw": 3.}, "grid_unserved_mwh": 0., "grid_artificial_mwh": 0.}
    assert not grid_tests({"reference": controls, "terminals": controls})["lower_external_mae"]
    trial = dict(controls, external_hourly={"mae_mw": 1.}, grid_unserved_mwh=1.)
    result = grid_tests({"reference": controls, "terminals": trial})
    assert result["lower_external_mae"] and not result["unserved_guard"]
