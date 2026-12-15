from datetime import timedelta
from io import BytesIO
from zipfile import ZipFile

import numpy as np
import pytest

from euroenergy.closed_loop_hours import START, annual, check_index, committed, compare_prefix, daily


def test_uncommitted_prices_and_unserved_are_never_counted():
    payload, archive = BytesIO(), BytesIO()
    values = np.ones((192, 2))
    values[96:] = np.nan
    np.savez(payload, price=values, unserved=values)
    with ZipFile(archive, "w") as out:
        out.writestr("windows/1.npz", payload.getvalue())
    with ZipFile(archive) as source:
        power, price = committed(source, 1, 2)
        assert price.shape == (96, 2) and power.sum() == 192.
        with pytest.raises(ValueError):
            committed(source, 1, 3)


def test_index_rejects_repeated_dates_and_partial_windows(tmp_path):
    file = tmp_path/"index.csv"
    text = "utc_start,intervals,window\n2026-12-03T23:00:00Z,96,1\n2026-12-04T23:00:00Z,96,2\n"
    file.write_text(text)
    check_index(file, 2)
    for invalid in [text.replace("12-04", "12-03"), text.replace(",96,2", ",95,2"), text.replace(",96,2", ",96,1")]:
        file.write_text(invalid)
        with pytest.raises(ValueError):
            check_index(file, 2)


def test_hourly_means_hide_offsetting_price_changes_and_quarter_peak():
    zero = np.zeros((96, 2))
    unserved = zero.copy()
    price = zero.copy()
    unserved[1, 0] = 40
    unserved[2:4, 1] = 20
    price[:2, 0] = [100, -100]
    metrics = {k: np.stack([v]) for k, v in daily((zero, zero), (unserved, price)).items()}
    report, years = annual(metrics, ["a", "b"])
    assert report["split"]["system_duration_h"] == .75
    assert report["split"]["peak_shortfall_mw"] == 40
    assert report["split"]["peak_hourly_shortfall_mw"] == 20
    assert report["split"]["affected_area_hours"] == 2
    assert report["split"]["partially_affected_area_hours"] == 2
    assert report["regions"]["b"]["split"]["mwh"] == 10
    assert report["quarter_price_difference_eur_per_mwh"] > 1
    assert report["hourly_price_difference_eur_per_mwh"] == 0
    assert years[0]["unserved_change_mwh"] == 20 and report["higher_system_shortage_quarters"] == 3


def test_annual_boundaries_include_the_leap_day_and_keep_partial_years():
    zeros = np.zeros((96, 1))
    row = daily((zeros, zeros), (zeros, zeros))
    metrics = {k: np.stack([v]*760) for k, v in row.items()}
    combined, annual_results = annual(metrics, ["a"])
    assert [r["quarters"]//96 for r in annual_results] == [28, 365, 366, 1]
    assert combined["quarters"] == 760*96


def test_comparison_rejects_a_regional_duration_change_even_at_the_same_total_mwh():
    zero = np.zeros((96, 1))
    row = daily((zero, zero), (zero, zero))
    metrics = {k: np.stack([v]) for k, v in row.items()}
    expected = dict(quarters=96, areas=1, start=START.isoformat(), complete_horizon=False,
                    end_exclusive=(START+timedelta(days=1)).isoformat(), areas_with_unserved_energy={},
                    control=dict(unserved_mwh=0), split=dict(unserved_mwh=0),
                    mean_absolute_price_change_eur_per_mwh=0.)
    assert compare_prefix(metrics, ["a"], 1, expected)["area_durations_identical"]
    metrics["duration_h"][0, 0, 0] = .25
    with pytest.raises(ValueError, match="duration"):
        compare_prefix(metrics, ["a"], 1, expected)
