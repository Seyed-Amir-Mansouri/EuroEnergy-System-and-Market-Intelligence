"""Small independent checks for G05 weighting, clocks, regional spreads and the decision boundary."""

import numpy as np
import pandas as pd
import pytest

from scripts import scenario_prices as prices
from scripts.scenario_sources import same_series


@pytest.mark.parametrize("year,physical,matched", [
    (2030, 35040, 35040), (2035, 35040, 35040), (2040, 35136, 35040), (2050, 35036, 35036)])
def test_anchor_clock(year, physical, matched):
    clock = pd.date_range(f"{year}-01-01", periods=physical, freq="15min", tz="UTC")
    mask = prices.matched_clock(year, clock)
    assert mask.sum() == matched
    assert all(t.month == 2 and t.day == 29 for t in clock[~mask])
    with pytest.raises(ValueError):
        prices.matched_clock(year, clock.delete(2))
    with pytest.raises(ValueError):
        prices.matched_clock(year, clock.shift(1))


def test_national_price_and_zero_load_fallback():
    actual = prices.aggregate(np.array([[60., 10.], [-8., 20.], [1., 51.]]),
                              np.array([[3., 2.], [-1., 2.], [0., -3.]]))
    assert np.array_equal(actual, [40., 20., 26.])


def test_quarter_error_survives_hourly_cancellation():
    ref = np.ones((4, 2))*10
    model = np.array([[0, -20], [20, 40]]*2)
    w = np.array([[.25, .75]]*4)
    assert prices.scores(model, ref, w) == dict(load_mwh=4, model=10, reference=10, bias=0, mae=25)
    assert prices.scores(*(prices.in_hours(v) for v in (model, ref, w)))["mae"] == 0
    spreads = prices.spread_table(["X", "Y"], model, ref)
    assert len(spreads) == 1 and spreads.mae[0] == 20
    assert spreads.left[0] == "X" and spreads.right[0] == "Y"


@pytest.mark.parametrize("invalid", [np.nan, np.inf, -1.])
def test_bad_weights_rejected(invalid):
    with pytest.raises(ValueError):
        prices.scores(np.ones(2), np.ones(2), np.array([invalid, 2.]))


def test_disjoint_shortage_categories():
    sums = prices.partition(np.array([1., 2., 4., 8.]), np.ones(4),
                            np.array([True, True, False, False]), np.array([True, False, True, False]))
    assert [s["absolute_eur"] for s in sums.values()] == [1, 2, 12]


def test_exact_equal_year_gate_and_regression_veto():
    years = list(map(str, prices.YEARS))
    base = dict.fromkeys(years, 100.)
    contender = dict(zip(years, [105., 75., 70., 70.]))
    assert prices.performance(base, contender)["price_screen_met"]
    contender["2030"] = np.nextafter(105., np.inf)
    contender["2050"] = 20.
    result = prices.performance(base, contender)
    assert not result["price_screen_met"] and result["over_five_percent_worse"] == ["2030"]
    assert np.isclose(result["leave_one_out"]["2030"], .45)
    assert not prices.performance(base, dict.fromkeys(years, 80.000001))["price_screen_met"]
    with pytest.raises(ValueError):
        prices.performance(base, dict(year=3.))


def test_conditioning_identity_checks_every_shared_series():
    a = {"SE01:price": np.array([10.]), "SE01:fixed_load": np.array([42.])}
    b = a | {"DE00:other_non_res_output": np.array([1.])}
    assert same_series(a, b)["identical_series"] == 2
    for wrong in [b | {"SE01:price": np.array([11.])}, b | {"extra:price": np.ones(1)}, {}]:
        with pytest.raises(ValueError):
            same_series(a, wrong)
