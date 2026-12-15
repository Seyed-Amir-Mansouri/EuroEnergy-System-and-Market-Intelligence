"""Validate feasible market transfer intervals independently of schedule fitting."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from euroenergy.trade_ranges import TradeRanges


def model(pairs, costs):
    labels = pd.Index(sorted({a for pair in pairs for a in pair}))
    offers = pd.DataFrame({"area": list(costs), "price": list(costs.values())})
    links = pd.DataFrame(pairs, columns=["origin", "destination"])
    return TradeRanges(labels, offers, links)


def test_one_link_has_no_rerouting_but_marginal_generation_can_change():
    market = model([("a", "b")], {"a": 25., "b": 25.})
    prices = np.array([25., 25.])
    dispatch, available = np.array([8., 2.]), np.array([8., 8.])
    trades, lower, upper = np.array([3.]), np.array([-6.]), np.array([4.])
    needs = np.array([5., 5.])
    args = dispatch, available, trades, lower, upper, needs
    fixed, optimal = market.intervals(prices, *args)
    assert np.allclose(fixed[0], [3., 3.]) and np.allclose(optimal[0], [-3., 3.])
    assert np.allclose(market.linear_check(0, *args), [[3., 3.], [-3., 3.]])
    with pytest.raises(ValueError, match="certificate"):
        market.intervals(np.array([25., 30.]), *args)
    with pytest.raises(ValueError, match="balance"):
        market.intervals(prices, *args[:-1], needs+1.)


def test_price_separation_forces_bound_and_preserves_fixed_flow():
    market = model([("a", "b"), ("b", "a")], {"a": 5., "b": 25.})
    args = (np.array([8., 2.]), np.array([9., 10.]), np.array([4., 1.]),
            np.array([-4., 1.]), np.array([4., 1.]), np.array([5., 5.]))
    fixed, optimal = market.intervals(np.array([5., 25.]), *args)
    assert np.allclose(fixed, [[4., 4.], [1., 1.]])
    assert np.allclose(optimal, fixed)
    assert np.allclose(market.linear_check(0, *args), [[4., 4.], [4., 4.]])


def test_parallel_corridors_and_cycle_cut_match_independent_lp():
    market = model([("a", "b"), ("b", "c"), ("c", "a"), ("a", "b"), ("a", "c")],
                   {"a": 10., "b": 10., "c": 10.})
    rng = np.random.default_rng(20260323)
    for _ in range(5):
        lo, hi = -rng.uniform(0., 4., 5), rng.uniform(0., 4., 5)
        flow = rng.uniform(lo, hi)
        dispatch = rng.uniform(15., 20., 3)
        needs = dispatch + market.incidence @ flow
        args = dispatch, dispatch+1, flow, lo, hi, needs
        fixed, optimal = market.intervals(np.full(3, 10.), *args)
        for k in range(5):
            expected = market.linear_check(k, *args)
            np.testing.assert_allclose([fixed[k], optimal[k]], expected, rtol=0, atol=1e-7)


def test_individual_ranges_are_not_a_joint_fit_and_target_is_optional():
    market = model([("a", "b"), ("b", "c"), ("c", "a")], {"a": 10., "b": 10., "c": 10.})
    needs = np.full(3, 5.)
    args = needs, needs, np.ones(3), np.full(3, -2.), np.full(3, 2.), needs
    fixed, optimal = market.intervals(np.full(3, 10.), *args)
    assert np.allclose(fixed, [-2., 2.]) and np.allclose(optimal, fixed)
    cols = np.arange(3)
    target = np.array([-1., 0., 1.])
    for allow in (False, True):
        best = market.minimum_deviation(*args, cols, target, redispatch=allow)
        assert np.isclose(np.abs(best-target).sum(), 2.)
    assert np.allclose(market.minimum_deviation(*args, cols, np.zeros(3), redispatch=False), 0.)
    with pytest.raises(ValueError, match="targets"):
        market.minimum_deviation(*args, [0, 0], np.zeros(2), redispatch=False)


def test_archived_european_range_evidence():
    base = Path(__file__).resolve().parents[1] / "docs" / "benchmarks"
    report = json.loads((base / "march-2026-trade-ranges.json").read_bytes())
    original = json.loads((base / "march-2026-greek-load.json").read_bytes())
    assert report["march_comparison_sha256"] == original["march_comparison_sha256"]
    assert report["quarters"] == 672 and report["matched_observations"] == 27 * 672
    assert report["runtime"]["lp_endpoints"] == 4*672 and report["runtime"]["max_lp_difference_mw"] < 1e-5
    assert report["free"] == len(report["by_corridor"]) == 66
    assert report["reference_mae_mw"] == pytest.approx(original["cases"]["reference"]["all"]["free_exchanges"]["mae_mw"])
    assert report["joint_floor_is_hindsight"] and not report["forecast_eligible"]
    assert report["reference_mae_mw"] > report["minimum_gross_mae_mw"] > report["ranges"]["fixed"]["joint_floor_mw"]
    assert report["ranges"]["fixed"]["joint_floor_mw"] > report["ranges"]["optimal"]["joint_floor_mw"]
    assert report["bg_gr_schedule"]["fixed"]["forced_opposite"] == 313
    assert report["bg_gr_schedule"]["optimal"]["forced_opposite"] == 156
    for level in ("fixed", "optimal"):
        assert report["ranges"][level]["joint_floor_mw"] >= report["ranges"][level]["matched"]["separate_floor_mw"]
        assert sum(r[level]["variable"] for r in report["by_corridor"].values()) == report["ranges"][level]["all_free"]["variable"]
