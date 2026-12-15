"""Verify intervention selection and independent checks of exported market solutions."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from euroenergy import joint_driver_audit as audit


def tiny_market():
    demand = pd.DataFrame({"ES": [5.], "FR": [4.]})
    offers = pd.DataFrame({"area": ["ES", "FR"], "fuel": ["Solar", "Solar"], "price": [4., 7.]},
                          index=["one", "two"])
    available = pd.DataFrame({"one": [6.], "two": [10.]})
    borders = pd.DataFrame({"fixed_trade": [False, True]}, index=["route", "fixed"])
    lower = pd.DataFrame({"route": [-2.], "fixed": [1.]})
    upper = pd.DataFrame({"route": [3.], "fixed": [1.]})
    return demand, offers, available, borders, lower, upper


def test_interventions_select_exact_offers_and_trades_without_mutating_sources():
    original = tiny_market()
    edits = [{"field": "available_mw", "area": "ES", "fuel": "Solar", "multiply": 1.4},
             {"field": "price", "fuel": "Solar", "add": -15.},
             {"field": "demand_mw", "ids": ["FR"], "multiply": 1.05},
             {"field": "lower_mw", "ids": ["route"], "add": -1000.}]
    demand, offers, avail, _, lower, upper = audit.perturb(original, edits)
    assert demand.iloc[0].tolist() == [5., 4.2]
    assert offers.price.tolist() == [-11., -8.]
    assert avail.iloc[0].tolist() == pytest.approx([8.4, 10.])
    assert lower.iloc[0].tolist() == [-1002., 1.]
    assert upper.iloc[0].tolist() == [3., 1.]
    for before, after in zip(tiny_market(), original, strict=True):
        pd.testing.assert_frame_equal(before, after)
    with pytest.raises(ValueError, match="Fixed schedule"):
        audit.perturb(original, [dict(edits[-1], ids=["fixed"])])
    with pytest.raises(ValueError, match="No matching"):
        audit.perturb(original, [dict(edits[0], area="AT")])


def test_balance_requires_signed_marginal_penalties_and_feasible_slack():
    check = audit.check_balancing
    price = np.array([4000., -20000., 20000.])
    demand, shed = np.array([10., 4., 3.]), np.array([1., 0., 3.])
    residual = np.array([0., 1., -2.])
    supplied, absorbed = check(price, demand, shed, residual, abs(residual))
    np.testing.assert_array_equal(supplied, [0., 0., 2.])
    np.testing.assert_array_equal(absorbed, [0., 1., 0.])
    with pytest.raises(ValueError, match="scarcity price"):
        check(price-1., demand, shed, residual, abs(residual))
    with pytest.raises(ValueError, match="scarcity price"):
        check(price, demand, shed+1., residual, abs(residual))
    with pytest.raises(ValueError, match="artificial balance"):
        check(price, demand, shed, residual, abs(residual)+1.)
    with pytest.raises(ValueError, match="inconsistent prices"):
        check(price, demand, shed, -residual, abs(residual))


@pytest.mark.parametrize("column,value", [("utc_start", audit.CLOCK[1]), ("case", "other"),
                                         ("offer", "two"), ("fuel", "Gas"), ("mw", np.inf)])
def test_wrong_timeline_labels_or_measurements_rejected(column, value):
    meta = tiny_market()[1][["fuel"]]
    block = pd.DataFrame({"utc_start": audit.CLOCK[:2].repeat(2), "case": "test", "offer": ["one", "two"]*2,
                          "fuel": "Solar", "mw": [1., 2., 3., 4.]})
    args = ("test", "offer", meta.index, ["mw"], meta)
    assert audit.read_block(block, *args, clock=audit.CLOCK[:2])["mw"].tolist() == [[1., 2.], [3., 4.]]
    block.loc[0, column] = value
    with pytest.raises(ValueError):
        audit.read_block(block, *args, clock=audit.CLOCK[:2])


def test_audit_catches_wrong_marginal_price_and_combination_interaction():
    times = audit.CLOCK
    demand = pd.DataFrame({"ES": 5., "FR": 4.}, index=times)
    offers = pd.DataFrame({"area": ["ES"], "fuel": ["Fossil gas"], "price": [20.]}, index=["one"])
    available = pd.DataFrame({"one": 10.}, index=times)
    borders = pd.DataFrame({"origin": ["ES"], "destination": ["FR"], "fixed_trade": [False]}, index=["route"])
    limit = pd.DataFrame({"route": 8.}, index=times)
    market = demand, offers, available, borders, -limit, limit
    p = pd.DataFrame({"case": "baseline", "utc_start": times.repeat(2), "area": ["ES", "FR"]*len(times),
                      "price_eur_per_mwh": 20., "price_change_eur_per_mwh": 0., "interaction_eur_per_mwh": 0.,
                      "demand_mw": [5., 4.]*len(times), "net_import_mw": [-4., 4.]*len(times),
                      "net_import_change_mw": 0., "unserved_mw": 0., "artificial_balance_mw": 0.})
    g = pd.DataFrame({"case": "baseline", "utc_start": times, "offer": "one", "generation_mw": 9.,
                      "generation_change_mw": 0., "available_mw": 10., "offer_eur_per_mwh": 20.,
                      "area": "ES", "fuel": "Fossil gas"})
    x = pd.DataFrame({"case": "baseline", "utc_start": times, "border": "route", "origin": "ES",
                      "destination": "FR", "fixed_trade": False, "exchange_mw": 4., "exchange_change_mw": 0.,
                      "lower_mw": -8., "upper_mw": 8., "touches_lower_limit": False,
                      "touches_upper_limit": False, "new_limit_touch": False})
    expected = {"zone_mean_price_change_eur_per_mwh": {"ES": 0., "FR": 0.}, "drivers": [],
                "new_corridor_limit_touches": 0, "changed_zone_intervals": 0, "unserved_mwh": 0.,
                "artificial_balance_mwh": 0.}
    base, effects = {}, {}
    audit.audit_case("baseline", [p, g, x], market, base, effects, [], expected)
    for frame in (p, g, x):
        frame["case"] = "a+b"
    expected["drivers"] = ["a", "b"]
    effects.update(a=np.full_like(base["price"], 1.), b=np.full_like(base["price"], 2.))

    def verify():
        return audit.audit_case("a+b", [p, g, x], market, base, effects, ["a", "b"], expected)

    with pytest.raises(ValueError, match="interactions"):
        verify()
    p["interaction_eur_per_mwh"] = -3.
    assert verify()["interaction_area_quarters"] == 2*len(times)
    p.loc[0, "price_eur_per_mwh"] = 21.
    with pytest.raises(ValueError, match="marginal price"):
        verify()


def test_require_distinct_directories(tmp_path):
    with pytest.raises(ValueError, match="two distinct"):
        audit.run(tmp_path, [tmp_path, tmp_path], tmp_path/"report.json")


def test_archived_joint_results_cover_every_intervention_and_balance():
    report = json.loads(Path("docs/benchmarks/march-2026-joint-price-drivers.json").read_bytes())
    config = json.loads(audit.CONFIG.read_bytes())
    assert report["config_sha256"] == hashlib.sha256(audit.CONFIG.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    assert report["march_comparison_sha256"] == json.loads(audit.PROOF.read_bytes())["march_comparison_sha256"]
    assert report["forecast_eligible"] is False
    assert set(report["paired_files_sha256"]) == set(audit.FILES)
    assert report["control_differences"]["simulated_price_eur_per_mwh"] == 0.
    cases = report["cases"]
    assert list(cases) == ["baseline", *config["drivers"], *["+".join(x) for x in config["combinations"]]]
    assert report["certified_market_intervals"] == 14*672
    for row in cases.values():
        assert len(row["zone_mean_price_change_eur_per_mwh"]) == 47 and row["max_balance_error_mw"] < audit.TOL
        assert sum(row["unserved_by_area_mwh"].values()) == pytest.approx(row["unserved_mwh"])
        assert sum(row["artificial_absorption_by_area_mwh"].values()) == pytest.approx(row["artificial_balance_mwh"])
        assert row["artificial_supply_mwh"] == 0. and row["artificial_balance_quarters"] == 10
    assert cases["baseline"]["unserved_mwh"] == pytest.approx(38471.7875)
    assert cases["reservoir_headroom"]["unserved_mwh"] == pytest.approx(33844.699)
    assert cases["gas_fuel_cost+carbon_cost"]["interaction_area_quarters"] == 6509
