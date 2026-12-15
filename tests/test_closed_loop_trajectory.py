import json
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pytest
from scipy import sparse

from euroenergy.closed_loop_trajectory import (
    FIELDS, _batch, _common_inputs, _event_windows, _totals, compare_payloads, supply_changes, trace_increases,
)


def _write_window(path, **updates):
    arrays = {key: np.zeros((192, 3)) for key in FIELDS}
    arrays.update(initial_mwh=np.ones(3))
    arrays.update(updates)
    buf = BytesIO()
    np.savez(buf, **arrays)
    with ZipFile(path, "w") as archive:
        archive.writestr("windows/1.npz", buf.getvalue())


def test_trajectory_counts_only_committed_quarters_and_checks_continuity(tmp_path):
    path = tmp_path / "example.zip"
    charges = np.ones((192, 3))
    charges[96:, :] = 100
    _write_window(path, charge=charges)
    with ZipFile(path) as archive:
        day = _batch(archive, 1, np.ones(3), 3)
        assert _totals(day).tolist() == [72, 0, 0, 0]
        with pytest.raises(ValueError, match="Discontinuous"):
            _batch(archive, 1, np.zeros(3), 3)
        with pytest.raises(ValueError, match="area count"):
            _batch(archive, 1, None, 4)
    _write_window(path, unserved=np.ones((95, 3)))
    with ZipFile(path) as archive, pytest.raises(ValueError, match="Invalid daily"):
        _batch(archive, 1, None, 3)


def test_ten_year_report_balances_signed_changes_and_keeps_original_scenario():
    root = Path(__file__).resolve().parents[1] / "docs" / "benchmarks"
    prior = json.loads((root / "closed-loop-first-2557-days.json").read_bytes())
    report = json.loads((root / "closed-loop-first-3653-days.json").read_bytes())
    for key in ("control_sha256", "split_sha256", "start", "areas"):
        assert report[key] == prior[key]
    assert report["areas"] == 120 and not report["complete_horizon"]
    assert report["end_exclusive"] == "2036-12-03T23:00:00+00:00" and report["quarters"] == 3653*96
    rows = report["areas_with_unserved_energy"]
    delta = np.array([v["change_mwh"] for v in rows.values()])
    assert (delta > 0).sum() == report["areas_with_higher_unserved"] == 13
    assert (delta < 0).sum() == report["areas_with_lower_unserved"] == 10
    assert report["increases_mwh"] == pytest.approx(delta[delta > 0].sum(), abs=.01)
    assert report["reductions_mwh"] == pytest.approx(-delta[delta < 0].sum(), abs=.01)
    assert report["unserved_change_mwh"] == pytest.approx(delta.sum(), abs=.01)
    assert report["unserved_change_mwh"] == 16784.491
    for case in ("control", "split"):
        assert report[case]["artificial_supply_mwh"] == report[case]["artificial_absorption_mwh"] == 0
        assert report[case]["unserved_mwh"] == pytest.approx(sum(v[case+"_mwh"] for v in rows.values()), abs=.02)


@pytest.mark.parametrize("field", ["lower", "upper", "available", "demand", "inflow_mw"])
def test_isolated_storage_comparison_rejects_unrelated_input_differences(field):
    data = {k: np.ones((96, 3)) for k in FIELDS}
    _common_inputs(data, {**data, "charge": np.zeros((96, 3))})
    with pytest.raises(ValueError, match=field):
        _common_inputs(data, {**data, field: np.zeros((96, 3))})


def test_control_reproduction_includes_lookahead(tmp_path):
    original, changed = tmp_path / "baseline.zip", tmp_path / "changed.zip"
    _write_window(original)
    charges = np.zeros((192, 3))
    charges[150, 0] = 1
    _write_window(changed, charge=charges)
    with ZipFile(original) as a, ZipFile(changed) as b:
        assert compare_payloads(a, a, 1)["identical_full_windows"] == 1
        with pytest.raises(ValueError, match="payload in window 1"):
            compare_payloads(a, b, 1)


def test_supply_accounting_keeps_regressions_and_gains_separate():
    a = {k: np.zeros((2, 2)) for k in FIELDS}
    a["exchange"] = np.zeros((2, 1))
    a["unserved"] = np.array([[0., 4.], [2., 0.]])
    b = {**a, "exchange": np.array([[4.], [-1.]]), "unserved": np.array([[4., 0.], [0., 3.]]),
         "generation": np.array([[0., 0.], [1., 0.]]), "charge": np.array([[0., 0.], [0., 2.]])}
    matrices = np.eye(2), np.array([[-1.], [1.]]), np.eye(2)
    higher, lower = supply_changes(a, b, matrices)
    np.testing.assert_array_equal(higher.sum(axis=0), [-1., -0.75])
    np.testing.assert_array_equal(lower.sum(axis=0), [0.5, 1.])
    assert higher[2, 1] == -0.5 and lower[0, 0] == 0.25
    with pytest.raises(ValueError, match="explain"):
        supply_changes(a, {**b, "charge": a["charge"]}, matrices)


def test_shortfall_redistribution_is_not_a_system_increase_or_an_import_limit():
    a = {k: np.zeros((2, 2)) for k in FIELDS}
    a["exchange"] = np.zeros((2, 1))
    a["lower"], a["upper"] = np.full((2, 1), -5.), np.full((2, 1), 5.)
    a["unserved"] = np.array([[0., 4.], [2., 0.]])
    b = {**a, "exchange": np.array([[4.], [-1.]]), "unserved": np.array([[4., 0.], [0., 3.]]),
         "generation": np.array([[0., 0.], [1., 0.]]), "charge": np.array([[0., 0.], [0., 2.]])}
    maps = (sparse.eye(2), sparse.csc_matrix([[-1.], [1.]]), sparse.eye(2))
    traces = {}
    trace_increases(a, b, maps, ["A--B"], ["A:BAT", "B:BAT"], traces)
    assert traces[0]["same_system_shortfall_quarters"] == 1
    assert traces[0]["system_change_mwh"] == 0
    assert traces[0]["net_import_change_mwh/A--B"] == -1
    assert traces[0]["at_import_limit_after_change/A--B"] == 0
    assert traces[1]["charge_change_mwh/B:BAT"] == 0.5
    assert traces[1]["system_change_mwh"] == 0.25


def test_regression_clock_uses_committed_quarters_and_end_of_full_lookahead(tmp_path):
    p = tmp_path / "example.zip"
    floor = np.zeros((192, 3))
    floor[-1] = 2
    _write_window(p, discharge_limit_mw=np.ones_like(floor), minimum_energy_mwh=floor, energy=floor.copy())
    start = pd.DataFrame({"utc_start": [pd.Timestamp("2027-02-15T23:00Z")]})
    affected = {1: {"NOS2": [28, 29], "NOS1": [50]}}
    with ZipFile(p) as archive:
        rows = _event_windows(archive, archive, affected, start, ["NOS1:HRI", "NOS2:HRI", "other"], {"NOS2"})
    assert len(rows) == 1
    assert rows[0]["worse_quarters_utc"] == ["2027-02-16T06:00:00+00:00", "2027-02-16T06:15:00+00:00"]
    assert rows[0]["NOS2:HRI"]["split"]["lookahead_end_minimum_mwh"] == 2
    assert rows[0]["NOS2:HRI"]["control"]["minimum_turbine_headroom_mw"] == 1
