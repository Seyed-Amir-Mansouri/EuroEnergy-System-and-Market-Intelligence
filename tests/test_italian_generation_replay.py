import numpy as np
import pandas as pd
import pytest

from euroenergy.italian_generation_replay import (
    CASES, CHARGE, CLOCK, FULL, PRODUCTION, ZONES, allocate, variants, zonal_scores,
)
from euroenergy.italian_generation_grid import regional_export


def test_prior_peaks_do_not_depend_on_study_dispatch():
    actual = pd.DataFrame({"first": 20., "second": 30.}, index=FULL)
    actual.loc[CLOCK, "second"] = 1e6
    base = pd.DataFrame({"first": 30., "second": 25., "absent": 5.}, index=CLOCK)
    result = allocate("B04", actual, base)
    assert np.allclose(result, [24., 36., 0.])
    assert np.allclose(allocate("B04", actual, base, independent_peaks=True), [22., 33., 0.])
    actual.loc[CLOCK, "second"] = np.nan
    assert allocate("B04", actual, base).equals(result)
    actual.loc[FULL[0], "first"] = np.nan
    with pytest.raises(ValueError, match="calibration"):
        allocate("B04", actual, base)


def test_realized_technology_conserves_each_quarter():
    actual = pd.DataFrame({"first": 2., "second": 1.}, index=FULL)
    base = pd.DataFrame({"first": 1., "second": 2.}, index=CLOCK)
    assert np.allclose(allocate("B16", actual, base), [2., 1.])
    with pytest.raises(ValueError, match="national"):
        allocate("B16", actual, base*2)
    with pytest.raises(ValueError, match="Realized"):
        allocate("B16", actual, base, independent_peaks=True)
    actual.loc[CLOCK[0], "first"] = np.nan
    with pytest.raises(ValueError, match="conditional"):
        allocate("B16", actual, base)


def inputs():
    demand = pd.DataFrame(10., index=CLOCK, columns=[*ZONES, "AT"])
    load = pd.DataFrame(10., index=FULL, columns=ZONES)
    load["IT-North"] += 1.
    load["IT-South"] -= 1.
    rows = {"AT/Fossil gas": ("AT", "AT", "Fossil gas", 20.)}
    actual = {}
    for psr, fuel in PRODUCTION.items():
        for zone in (["IT-Centre-North"] if psr == "B09" else ["IT-South", "IT-North"]):
            rows[zone+"/"+fuel] = (zone, "IT", fuel, 20.)
            actual[zone, psr] = 15. if zone == "IT-North" else 5.
    for psr in CHARGE:
        actual["IT-North", psr+"-load"] = 1.
    for zone in ZONES:
        rows.setdefault(zone+"/Solar", (zone, "IT", "Solar", 20.))
    offers = pd.DataFrame.from_dict(rows, orient="index", columns=["area", "country", "fuel", "price"])
    available = pd.DataFrame(10., index=CLOCK, columns=offers.index)
    for zone in set(ZONES)-{"IT-South", "IT-North"}:
        available[zone+"/Solar"] = 0.
    borders = pd.DataFrame({"origin": ["AT"], "destination": ["IT-North"], "fixed_trade": [False]},
                           index=pd.Index(["AT--IT-North"], name="border"))
    bounds = pd.DataFrame(100., index=CLOCK, columns=borders.index)
    return (demand, offers, available, borders, -bounds, bounds), pd.DataFrame(actual, index=FULL), load


def test_cases_change_only_declared_inputs_without_mutating_reference():
    market, actual, load = inputs()
    models = variants(market, actual, load)
    assert tuple(models) == CASES
    assert market[0].eq(10.).all().all() and market[2].equals(inputs()[0][2])
    for key, (demand, offers, available, borders, lower, upper) in models.items():
        assert offers.equals(market[1]) and borders.equals(market[3])
        assert lower.equals(market[4]) and upper.equals(market[5])
        assert available["AT/Fossil gas"].eq(10.).all() and demand.AT.eq(10.).all()
        assert available["IT-Centre-North/Geothermal"].eq(10.).all()
        assert demand.sum(axis=1).eq(82. if key == "charging" else 80.).all()
    assert models["load"][0]["IT-North"].eq(11.).all()
    assert models["charging"][0]["IT-North"].eq(13.).all()
    assert models["variable"][2]["IT-North/Fossil gas"].eq(10.).all()
    assert models["variable"][2]["IT-North/Solar"].eq(15.).all()
    assert models["geography"][2]["IT-North/Fossil gas"].eq(15.).all()
    assert models["combined"][2].equals(models["geography"][2])
    assert models["zonal_peak"][2]["IT-North/Fossil gas"].eq(16.5).all()
    load.loc[CLOCK[0], "IT-South"] += 1.
    with pytest.raises(ValueError, match="national demand"):
        variants(market, actual, load)


def test_independent_inputs_conserve_demand_and_ignore_evaluation_dispatch():
    market, actual, load = inputs()
    full = pd.date_range("2026-05-11", periods=1344, freq="15min", tz="UTC")
    study = full[672:]
    market = tuple(frame.set_axis(study) if i in (0, 2, 4, 5) else frame for i, frame in enumerate(market))
    actual, load = actual.set_axis(full), load.set_axis(full)*1.5
    actual.loc[study, ("IT-North", "B04")] = 9000.
    cases = variants(market, actual, load, validation_clock=full)
    assert list(cases) == ["reference", "geography", "combined"]
    assert np.allclose(cases["combined"][0].sum(axis=1), market[0].sum(axis=1))
    assert np.allclose(cases["combined"][0]["IT-North"], 11.)
    assert cases["geography"][0].equals(market[0])
    assert cases["geography"][2]["IT-North/Fossil gas"].eq(15.).all()
    assert cases["geography"][2].equals(cases["combined"][2])
    actual.loc[full[0], ("IT-North", "B04")] = np.nan
    with pytest.raises(ValueError, match="calibration"):
        variants(market, actual, load, validation_clock=full)


def test_missing_outcomes_excluded_and_conditional_scores_separate():
    market, actual, _ = inputs()
    actual.loc[CLOCK[:4], ("IT-South", "B17")] = np.nan
    metrics = zonal_scores(market[2], actual.loc[CLOCK])
    assert metrics["dispatchable"]["by_psr"]["B17"]["count"] == 2*len(CLOCK)-4
    assert metrics["conditional"]["count"] == 8*len(CLOCK)
    assert not set(metrics["dispatchable"]["by_psr"]).intersection(metrics["conditional"]["by_psr"])


def test_regional_border_sign_and_offer_aggregation(tmp_path):
    market, _, _ = inputs()
    trades = market[-1].copy()
    trades.iloc[1] = -12.
    balances = pd.DataFrame({"area": ["AT", "IT-North"]})
    folder = tmp_path/"case"
    regional_export(folder, market, {"balance": balances, "dispatch": market[2]*.8, "transfers": trades})
    borders = pd.read_csv(folder/"border_exchanges.csv")
    assert borders.simulated_exchange_mw.iloc[:2].tolist() == [100., -12.]
    assert borders.origin.eq("AT").all() and borders.destination.eq("IT-North").all()
    supply = pd.read_csv(folder/"generation_dispatch.csv")
    assert len(supply) == 7*len(CLOCK)
    assert (supply.loc[supply.area.eq("IT-North")].generation_mw == 8.*(len(PRODUCTION)-1)).all()
