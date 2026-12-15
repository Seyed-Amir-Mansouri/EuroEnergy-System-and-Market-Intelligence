import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from euroenergy.french_audit import _check
from euroenergy.french_grid import _match, replace_fr
from euroenergy.french_independent import CASES, PRIMARY, improvements
from euroenergy.french_inventory import coverage, verify_extension
from euroenergy.french_meters import API_URL, TERMS, _receipt, compare, paired_exports
from euroenergy.french_windows import BORDERS, FINGERPRINT, _meter_queries, period, windows


def test_reallocation_preserves_non_french_buses_market_slack_and_totals():
    arrays = tuple(np.array([1., 3., 5., 8.]) for _ in range(5))
    fr = np.array([3, 0])
    new = replace_fr(arrays, fr, [np.array([5., 4.])] * 3)
    for before, after in zip(arrays[:3], new[:3], strict=True):
        np.testing.assert_array_equal(before, [1., 3., 5., 8.])
        np.testing.assert_array_equal(after, [4., 3., 5., 5.])
    assert new[3] is arrays[3] and new[4] is arrays[4]
    for bus, replacement in [([3, 0], [3, 5]), ([-1, 0], [8, 1]), ([3, 3], [8, 8]),
                             ([3, 0], [-4, 13]), ([3, 0], [np.nan, 3])]:
        with pytest.raises(ValueError):
            replace_fr(arrays, np.array(bus), [np.array(replacement)] * 3)
    with pytest.raises(ValueError, match="archived"):
        _match(np.array([1.]), np.array([1.01]), "control")
    with pytest.raises(ValueError, match="disagree"):
        _check(np.nan, np.nan)


def test_native_meter_directions_must_be_whole_and_signed_from_france():
    clock = pd.date_range(*period("july", "meter"), freq="15min", inclusive="left")
    a, b = pd.Series(1., index=clock), pd.Series(3., index=clock)
    assert (paired_exports(a, b) == -2.).all()
    for x, y in [(a[::4], b[::4]), (a.shift(1), b), (a, b[:-1]), (a, -b), (a.shift(1, freq="15min"), b)]:
        with pytest.raises(ValueError, match="native"):
            paired_exports(x, y)


def test_hourly_meter_evidence_covers_time_without_incrementing_observations():
    row = {"native_minutes": 60, "native_intervals": 168, "dataset": "A11",
           "usage": "validation_only", "missing_utc": []}
    result = coverage(row)
    assert result["covered_quarters"] == 672 and result["native_intervals"] == 168
    assert result["missing_quarters"] == 0 and "covered_quarters" not in row
    partial = coverage(dict(row, native_intervals=167, missing_utc=["2026-07-07T12:00:00+00:00"]))
    assert partial["covered_quarters"] == 668 and partial["missing_quarters"] == 4
    for changed in ({"usage": "development"}, {"native_intervals": 672}, {"native_minutes": 15}, {"dataset": "A09"}):
        with pytest.raises(ValueError):
            coverage({**row, **changed})


def test_extension_rejects_replaced_original_evidence_before_comparing_new_sources(tmp_path):
    a, b = tmp_path / "march", tmp_path / "combined"
    for folder in (a, b):
        folder.mkdir()
        (folder / "inventory.json").write_text(json.dumps({"french_independent": {}}))
        (folder / "records.json").write_text(json.dumps([{"original": folder == a}]))
    with pytest.raises(ValueError, match="preceding"):
        verify_extension(a, b)


def test_french_inventory_preserves_unusable_weeks_and_native_measurement_counts():
    root = Path("docs/benchmarks")
    verified = json.loads((root / "source-inventory-france-2026.json").read_bytes())
    study = json.loads((root / "france-independent-2026.json").read_bytes())
    extra = verified["extension"]
    assert extra["rte"] == study["regional"]["evidence"]
    assert extra["a11"] == study["meter"]["evidence"]
    assert verified["records"] == verified["unchanged_records"] + extra["rte"]["records"] + extra["a11"]["records"]
    assert verified["forecast_eligible_records"] == 0
    assert set(extra["unavailable"]) == {"august-calibration", "november-calibration", "november-evaluation"}
    meters = verified["additional_a11"]
    assert meters["source_cadences_minutes"] == {"15": 24, "60": 12}
    assert meters["native_intervals"] == 24 * 672 + 12 * 168
    assert meters["covered_quarters"] == 36 * 672 and meters["missing_quarters"] == 0


def test_retry_receipt_must_include_both_directions_and_original_dates(tmp_path):
    pair = dict(list(_meter_queries("july"))[:2])

    report = {"schema_version": 1, "source": API_URL, "usage": "validation_only", "terms": TERMS,
              "plan_sha256": FINGERPRINT, "source_publication_history_verified": False,
              "files": {name: {"request": query} for name, query in pair.items()}}
    path = tmp_path / "source-receipt.json"
    path.write_text(json.dumps(report))
    assert _receipt(tmp_path, pair)[0] == report["files"]
    with pytest.raises(ValueError):
        _receipt(tmp_path, dict(list(pair.items())[:1]))
    with pytest.raises(ValueError):
        _receipt(tmp_path, dict(list(_meter_queries("august"))[:2]))


def test_snapshot_scoring_rejects_missing_dates_incomplete_cuts_and_control_drift():
    clock = pd.date_range(*period("july", "meter"), freq="15min", inclusive="left")
    observations = {"BE": pd.Series(10., index=clock)}
    row = dict.fromkeys(("unserved_mwh", "artificial_mwh", "up_mwh", "down_mwh", "solve_seconds",
                         "max_balance_residual_mw", "max_overload_mw"), 0.)
    experiment = {"paths": {"BE": 4}, "max_control_gap_mw": 0., "samples": [
        {"utc_start": t.isoformat(), **{c: dict(row, net_exports_mw={"BE": 8. + i}) for i, c in enumerate(CASES[:2])}}
        for t in clock[48::96]]}
    scores = compare(experiment, observations, "july")
    assert scores["cases"][CASES[0]]["overall"]["mae_mw"] == 2.
    for change in ({"max_control_gap_mw": .01}, {"samples": experiment["samples"][1:]},
                   {"paths": {"ES": 3}}, {"paths": {"BE": 4, "ES": 3}}):
        with pytest.raises(ValueError):
            compare({**experiment, **change}, observations, "july")


def test_reviewed_benchmark_preserves_mixed_results_and_blocked_weeks():
    data = json.loads(Path("docs/benchmarks/france-independent-2026.json").read_bytes())
    assert data["plan_sha256"] == FINGERPRINT and data["identical_arrays_and_scores"]
    assert data["forecast_eligible"] is False
    panels = data["regional"]["windows"]
    assert set(panels) == set(windows())
    assert data["regional"]["primary_success"]
    for key in ("february", "june", "july"):
        tests = panels[key]["cases"]
        assert list(tests) == list(CASES)
        assert all(improvements(tests).values())
        for row in tests.values():
            assert row["max_national_change_mw"] < 1e-6
            assert all(row[field]["pairs"] == 4032 for field in PRIMARY)
    assert panels["august"]["inputs"]["calibration"]["failures"][0]["balance_mw"] == -5270
    assert panels["november"]["evaluation"]["raw_rows"] == 0
    for w in ("august", "november"):
        assert panels[w]["status"] == "unscored" and "cases" not in panels[w]
        assert "comparison" not in data["meter"]["windows"][w]
    grid = data["grid"]["windows"]["july"]
    assert grid["max_control_gap_mw"] == 0 and len(grid["samples"]) == 7
    july = data["meter"]["windows"]["july"]
    assert set(july["borders"]) == set(BORDERS)
    assert {k for k, row in july["borders"].items() if row["status"] == "hourly_excluded"} == {"GB", "CH"}
    control, candidate = [july["comparison"]["cases"][k] for k in CASES[:2]]
    for result in (control, candidate):
        assert result["overall"]["pairs"] == 28 and set(result["by_border"]) == {"DE-LU", "IT-NORD", "BE", "ES"}
        assert result["artificial_mwh"] == result["unserved_mwh"] == 0
        assert np.mean([b["mae_mw"] for b in result["by_border"].values()]) == pytest.approx(result["overall"]["mae_mw"])
    assert candidate["overall"]["mae_mw"] > control["overall"]["mae_mw"]
    assert candidate["by_border"]["DE-LU"]["mae_mw"] > control["by_border"]["DE-LU"]["mae_mw"]
