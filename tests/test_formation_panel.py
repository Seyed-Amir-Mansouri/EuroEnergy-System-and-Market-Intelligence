from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from scripts.formation_clearing import clear, compare
from scripts.formation_inputs import PRICE, Replay
from scripts.formation_panel import Measurements, aggregate_dispatch, capture, dispatch_errors


def tiny_market():
    periods = pd.date_range("2026-03-23", periods=2, freq="15min", tz="UTC")
    offers = pd.DataFrame(dict(area=["E", "W", "W"], price=0., country=["E", "W", "W"],
                               fuel=["Gas", "Gas", "Gas"]), index=["E1", "W1", "W2"])
    borders = pd.DataFrame(dict(origin=["E"], destination=["W"], fixed_trade=[False]), index=["E--W"])
    values = dict(demand_mw=np.array([[4., 5.], [6., 4.]]), available_mw=np.full((2, 3), 10.),
                  price=np.array([[5., 8., 10.], [15., 11., 20.]]),
                  lower_mw=np.full((2, 1), -2.), upper_mw=np.full((2, 1), 2.))
    balance = dict(generation_mwh=4.75, demand_mwh=4.75, artificial_supply_mwh=0., artificial_absorption_mwh=0.)
    comparison = dict(observed_zones=["W", "E"], results={"joint": dict(energy_balance=balance, market_unserved_mwh=0.)})
    return Replay("march", "joint", periods, pd.Index(["E", "W"]), offers, borders, values, {}, comparison,
                  np.zeros((2, 2)), np.zeros((2, 2)), np.array([True, True]), "dummy")


def test_reclear_uses_only_physical_inputs_and_bids():
    r = tiny_market()
    solved, seconds = clear(r)
    assert seconds >= 0 and PRICE not in r.values
    assert solved.simulated.tolist() == [[8., 5.], [11., 15.]]
    assert solved.values["generation_mw"].tolist() == [[6., 3., 0.], [4., 6., 0.]]
    assert solved.values["simulated_exchange_mw"].tolist() == [[2.], [-2.]]
    solved.actual[:] = np.nan
    second, _ = clear(solved)
    assert all(v == 0 for v in compare(solved, second)["maximum_absolute_differences"].values())
    second.values[PRICE][0, 0] += .1
    with pytest.raises(ValueError, match="Different cleared"):
        compare(solved, second)
    changed = replace(solved, values=solved.values | {"price": solved.values["price"]+1.})
    with pytest.raises(ValueError, match="Changed input"):
        compare(solved, changed)


def test_same_profile_capture_preserves_zero_volumes_and_negative_prices():
    weights = {"Solar": np.array([[1., 0.], [3., 0.]])}
    actual = np.array([[-10., 4.], [10., 1.]])
    results = capture(["A", "B"], weights, actual, actual+2.)["Solar"]
    assert results["A"] == dict(observed=5., simulated=7., profile_mwh=1., positive_quarters=2, bias=2.)
    assert results["B"]["observed"] is None and results["B"]["profile_mwh"] == 0.
    weights["Solar"][0, 0] = -1.
    with pytest.raises(ValueError, match="weights"):
        capture(["A", "B"], weights, actual, actual)


def test_country_fuel_aggregation_and_signed_corridor_cannot_admit_fixed_schedules():
    solved, _ = clear(tiny_market())
    generation = pd.DataFrame({("W", "Gas"): [2., 4.], ("E", "Gas"): [3., np.nan]}, index=solved.clock)
    trade = pd.DataFrame({("E", "W"): [-1., -2.]}, index=solved.clock)
    obs = Measurements(generation, trade, {}, solved.fingerprint)
    gen, flow = aggregate_dispatch(solved, obs)
    assert gen.tolist() == [[3., 6.], [6., 4.]] and flow.tolist() == [[2.], [-2.]]
    metrics = dispatch_errors(generation.to_numpy(), gen, solved.clean)
    assert metrics == dict(count=3, missing=1, expected=4, mae_mw=2., bias_mw=2.)
    with pytest.raises(ValueError, match="Mismatched"):
        aggregate_dispatch(solved, replace(obs, trade=trade.iloc[::-1]))
    solved.links["fixed_trade"] = True
    with pytest.raises(ValueError, match="fixed trade"):
        aggregate_dispatch(solved, obs)
    gen[0, 0] = np.nan
    with pytest.raises(ValueError, match="Invalid dispatch"):
        dispatch_errors(generation.to_numpy(), gen, solved.clean)
