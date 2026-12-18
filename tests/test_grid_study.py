"""Synthetic G03 checks. Never open external observations in tests."""

import numpy as np
import pandas as pd
import pytest

from euroenergy.grid import Grid
from scripts.grid_experiments import commercial, forward_limits, relocate, stress, terminals
from scripts.grid_scorecard import coverage, pooled, within
from scripts.grid_study import output


def test_reversed_trade_and_uniqueness():
    clock = pd.date_range("2026-07-06", periods=2, tz="UTC", freq="15min")
    frame = pd.DataFrame(dict(utc_start=clock, origin="NO2", destination="NO5", simulated_exchange_mw=[4, -7]))
    assert commercial(frame, ("NO5", "NO2"), clock).tolist() == [-4, 7]
    with pytest.raises(ValueError):
        commercial(pd.concat([frame, frame]), ("NO5", "NO2"), clock)
    with pytest.raises(ValueError):
        commercial(frame.iloc[:1], ("NO5", "NO2"), clock)


def test_partial_assignment_conserves_supply_demand_and_reserve():
    powers = np.full((2, 4, 3), 5.)
    share = np.array([0.5, 0.5])
    volumes = {2: np.array([10., 4.]), 1: np.array([2., 3.]), 3: np.array([5., 8.])}
    info = relocate(powers, np.array([0, 1]), share, np.array([0.4, 0.]), volumes)
    assert np.allclose(powers.sum(axis=2), 15)
    assert np.allclose(powers[0, :, 0], [6, 5.4, 7, 6])
    assert np.allclose(powers[:, :, -1], 5)
    assert info["generation"]["proxy_mwh"] == pytest.approx(1.4)
    with pytest.raises(ValueError):
        relocate(powers, np.array([0, 1]), share, np.array([0.6, 0.6]), volumes)


def test_derate_one_direction_and_remove_open_angle_row():
    bounds = [(-50., 50.), (-40., 40.)]
    forward_limits(bounds, [1, 0], [-1, 1])
    assert bounds == [(-50., 45.), (-36., 40.)]
    lines = pd.DataFrame(dict(kind=["lines", "lines"], rating_mw=[50., 50.]), index=["b", "a"])
    region = Grid(pd.DataFrame(), lines, {})
    grid, cut, report = stress(region, pd.Series([1, -1], index=lines.index), "outage", "NO")
    assert report["opened"] == "a"
    assert grid.branches.index.tolist() == cut.index.tolist() == ["b"]
    assert len(region.branches) == 2


def test_quarter_losses_before_hourly_averaging():
    result = terminals(pd.Series([-100, 100, -100, 100]))
    assert result.west.mean() == 1
    assert result.east.mean() == -1
    assert (result.west-result.east).eq(2).all()


def test_no_month_credit_or_partial_week():
    clock = pd.date_range("2026-07-06", periods=672, freq="15min", tz="UTC")
    result = coverage(clock, 15)
    assert result["study_share"] == 1 and result["calendar_share"] == pytest.approx(7/31)
    assert result["unmeasured"] == 24*96
    with pytest.raises(ValueError):
        coverage(clock[1:], 15)
    with pytest.raises(ValueError):
        output("../bad")


def test_best_comparator_and_paired_uncertainty():
    data = [pd.DataFrame({"meter": 5., "national-eur": 6., "joint": 3., "schedule": 8., "candidate": 5.75,
                          "clean": True}, index=pd.date_range(w, periods=7, tz="UTC")) for w in ("2026-07-06", "2026-11-09")]
    row = pooled(data)
    assert row["best"] == "national-eur" and within(row, -0.25)
    assert not within(row, -0.26)
    assert row["descriptive_day_gain_95_mw"] == [0.25, 0.25]
