"""Audit only the matched national periods, preserving native clocks and unrecoverable gaps."""

from datetime import datetime
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from euroenergy.national_load_checks import EIRGRID, actual, compare, ireland, query, requests, within_interval


def test_separate_irish_area_requests_and_no_forecast_window():
    targets = requests()
    ie, sem = (targets["october-A65-"+area] for area in ("IE", "IE(SEM)"))
    assert ie["outBiddingZone_Domain"] == EIRGRID != sem["outBiddingZone_Domain"]
    assert {q["periodStart"] for q in targets.values()} == {"202603160000", "202606290000", "202608170000", "202610120000"}
    assert all(v["processType"] == "A16" and v["documentType"] == "A65" for v in targets.values())
    with pytest.raises(ValueError):
        query("holdout", "IE")


def test_actual_load_keeps_gaps_between_half_hour_periods():
    period = """<Period><timeInterval><start>2026-10-12T00:00Z</start><end>2026-10-12T01:00Z</end></timeInterval>
    <resolution>PT30M</resolution><Point><position>1</position><quantity>2500</quantity></Point></Period>"""
    raw = f"""<doc><type>A65</type><process.processType>A16</process.processType><TimeSeries>
    <businessType>A04</businessType><outBiddingZone_Domain.mRID>{EIRGRID}</outBiddingZone_Domain.mRID>
    <quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>A03</curveType>
    {period}{period.replace("T00:", "T02:").replace("T01:", "T03:")}</TimeSeries></doc>"""
    t = pd.date_range("2026-10-12T00:00Z", periods=12, freq="15min")
    values = actual(raw, EIRGRID, t, 30)
    assert values.iloc[4:8].isna().all() and values.dropna().tolist() == [2500.]*8
    for changes in (("A16", "A01"), ("MAW", "MWH"), (EIRGRID, "all-island"), ("T02:", "T00:"),
                    ("PT30M", "PT60M"), ("2500", "-1")):
        with pytest.raises(ValueError):
            actual(raw.replace(*changes), EIRGRID, t, 30)


def test_dublin_fall_back_uses_each_record_offset():
    # The same sequence of local times occurs twice at two different offsets.
    t = pd.date_range("2026-10-25T00:00Z", periods=8, freq="15min")
    rows = [(datetime(2026, 10, 25, 1, 15*(i%4)), int(i < 4), 4000.+i) for i in range(8)]
    values = ireland(rows, t)
    assert values.index.equals(t) and values.iloc[4] == 4004.
    for bad in (rows[:4]*2, rows[1:], rows[::-1], rows[:-1]+[(rows[-1][0], 0, np.nan)],
                rows[:-1]+[(datetime(2026, 10, 25, 0, 45), 0, 123.)]):
        with pytest.raises(ValueError):
            ireland(bad, t)


def test_sampling_summary_requires_native_support():
    t = pd.date_range("2026-10-25T00:00Z", periods=12, freq="15min")
    reported = pd.Series([50.]*8+[np.nan]*4, index=t)
    finer = pd.Series([50., 100., 50., 0., 50., np.nan, 40., 60.]+[100.]*4, index=t)
    sampling = within_interval(reported, finer, 60)
    assert sampling["common_intervals"] == 1 and sampling["mean_mae_mw"] == 0.
    assert sampling["quarter_mae_mw_in_order"] == [0., 50., 0., 50.]
    comparison = compare(reported, finer, 60)
    assert comparison["additional_calibration_quarters"] == 4 and comparison["missing_from_alternative_only"] == 1
    reported.iloc[3] = 60.
    with pytest.raises(ValueError, match="within"):
        within_interval(reported, finer, 60)


def test_archived_gaps_and_complementary_coverage():
    base = Path(__file__).resolve().parents[1] / "docs" / "benchmarks"
    report = json.loads((base / "national-load-checks-2026.json").read_bytes())
    original = json.loads((base / "source-inventory-national-2026.json").read_bytes())
    assert report["national_inventory_sha256"] == original["records_sha256"]
    assert not report["forecast_eligible"] and report["applied_substitutions"] == 0
    assert len(report["documents"]) == 15 and len(report["comparisons"]) == 13
    assert sum(x["native_intervals"] for x in report["documents"].values()) == 9229
    assert report["unavailable"]["october-A65-IE(SEM)"]["reasons"] == ["999"]
    for key, row in report["comparisons"].items():
        window, country = key.split("/")
        gap = original["extension"]["windows"][window]["national"]["load_gaps_before_substitution"][country]
        checked = row["national_vs_A65"]
        assert sum(checked[k] for k in ("shared_gap_quarters", "additional_calibration_quarters",
                                        "additional_evaluation_quarters")) == gap["calibration_missing"] + gap["evaluation_missing"]
        assert checked["missing_from_alternative_only"] == 0
        assert checked["additional_evaluation_quarters"] == {"march/GR": 3, "november/DK": 672}.get(key, 0)
    ireland_check = report["comparisons"]["october/IE"]["A65_vs_eirgrid"]
    assert ireland_check["additional_evaluation_quarters"] == 56 and ireland_check["common_intervals"] == 640
    assert ireland_check["mae_mw"] == pytest.approx(46.151267)
    greek = report["within_interval_checks"]["national_GR_vs_A65"]
    assert greek["common_intervals"] == 335 and greek["max_abs_mw_in_order"][0] == 0.
    assert greek["mean_mae_mw"] == pytest.approx(105.69403)
