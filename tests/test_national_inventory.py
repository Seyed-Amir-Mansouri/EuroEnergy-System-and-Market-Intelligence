"""Audit national support, counterparty names, clock alignment and validation-only exchange evidence."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from euroenergy.german_swedish_exchange import compare, requests_for
from euroenergy.history import _load_exchanges
from euroenergy.national_checks import common_intervals, imports_by_reporter
from euroenergy.national_contract import identity
from euroenergy.national_observations import observation
from euroenergy.national_periods import clock, periods
from euroenergy.source_contract import summarize


def national(file, series, minutes, values, missing, window="march", **extra):
    fields = identity(window, file, series)
    manifest = {"status": "available", "source_id": file, "native_minutes": minutes, "unit": fields["native_unit"],
                "geography": fields["areas"][0], "url": fields["provider"], "parameters": fields["parameters"],
                "reuse": "review_provider_terms", "local_file_time_utc": "2026-12-10T00:00Z", "sha256": "a"*64}
    return observation(window, "b"*64, manifest, series, values, missing, **extra)


def test_native_null_and_absent_timestamp_have_separate_masks():
    times = clock("march")[::4]
    data = pd.Series(150., index=times)
    absent = pd.Series(False, index=times)
    data.iloc[7:11] = np.nan
    absent.iloc[7:9] = True
    row = national("public_power/CH.json", "Load", 60, data, absent)
    assert row["missing_native"] == {"absent_timestamp": 2, "null_value": 2}
    assert [g["reason"] for g in row["missing"]] == ["absent_timestamp", "null_value"]
    assert row["native_intervals"] == 332 and row["covered_quarters"] == 1328
    assert row["coverage"] == "partial" and summarize([row])["forecast_eligible_records"] == 0
    for changes in ({"areas": ["DE"]}, {"available_at_utc": "2026-03-01T00:00Z"}, {"usage": "development"},
                    {"missing": row["missing"]*2}, {"native_minutes": 15}, {"native_unit": "MWh"},
                    {"national_period": "july"}, {"coverage": "complete"}, {"provider": "different"},
                    {"native_intervals": 336}, {"normalized_values_sha256": ""}, {"forecast_eligible": True}):
        with pytest.raises(ValueError):
            summarize([row | changes])
    empty = national("public_power/LV.json", "Battery", 60, data*float("nan"), absent)
    assert empty["coverage"] == "empty" and empty["native_intervals"] == 0
    assert summarize([empty])["records"] == 1
    with pytest.raises(ValueError, match="absent timestamp"):
        national("public_power/CH.json", "Load", 60, data.fillna(0.), absent)


def test_mixed_units_and_non_replay_series():
    raw = pd.Series(-.35, index=clock("march"))
    absent = raw.isna()
    trade = national("cbet/DE.json", "Sweden", 15, raw, absent)
    different = national("price/UA-IPS.json", "price", 15, raw, absent)
    unmapped = national("public_power/EE.json", "Fossil oil shale", 15, raw.abs(), absent)
    charge = national("public_power/AT.json", "Hydro pumped storage consumption", 15, raw, absent)
    assert trade["areas"] == ["DE", "SE"] and trade["multiplier"] == 1000 and trade["unit"] == "MW"
    assert different["unit"] == "UAH/MWh"
    assert summarize([trade, different, unmapped, charge])["records"] == 4
    for row in (different, unmapped, charge):
        with pytest.raises(ValueError):
            summarize([row | {"usage": "historical_reconstruction"}])
    with pytest.raises(ValueError):
        national("public_power/AT.json", "Battery Consumption", 15, raw.abs(), absent)
    with pytest.raises(ValueError):
        summarize([trade | {"multiplier": 1}])
    with pytest.raises(ValueError):
        identity("october", "price/DE-LU.json", "price")


def test_gb_fuel_versions_and_exchange_codes_are_distinct():
    data = pd.Series(-60., index=clock("march")[::2])
    version = {"selected_publications_sha256": "c"*64, "selection": "latest_archived_issue",
               "additional_versions": 1, "publication_min_utc": "2026-03-16T00:30Z",
               "publication_max_utc": "2026-03-30T00:00Z"}
    link, storage = [national("gb/generation.json", code, 30, data, data.isna(), **version)
                     for code in ("INTNED", "PS")]
    assert link["usage"] == "validation_only" and storage["usage"] == "historical_reconstruction"
    assert summarize([link, storage])["records"] == 2
    for changes in ({"selection": "first_issue"}, {"additional_versions": -1},
                    {"publication_max_utc": "2026-12-11T00:00Z"}, {"field": "country_generation"}):
        with pytest.raises(ValueError):
            summarize([link | changes])


def test_country_source_priority_survives_reversed_iteration_and_recognizes_bosnia(tmp_path):
    folder = tmp_path / "cbet"
    folder.mkdir()
    t = clock("march")[:2]

    def save(country, names):
        raw = {"unix_seconds": [int(v.timestamp()) for v in t],
               "countries": [{"name": k, "data": [v]*2} for k, v in names.items()]}
        (folder / (country+".json")).write_text(json.dumps(raw))

    save("DE", {"Sweden": -.2})
    save("SE", {"Germany": 0.})
    save("HR", {"Bosnia-Herzegovina": .1})
    panel = _load_exchanges(tmp_path, t, ["SE", "DE", "HR"])
    assert panel["DE-LU--SE"].eq(200.).all() and panel["BA--HR"].eq(100.).all()
    save("HR", {"Bosnia-Herzegovina": .1, "Bosnia and Herzegovina": .1})
    with pytest.raises(ValueError, match="Duplicate"):
        _load_exchanges(tmp_path, t, ["HR"])


def test_trade_hour_comparison_requires_four_values_and_correct_sign():
    times = clock("march")[:8]
    a = pd.Series([50.]*8, index=times)
    b = pd.Series([0., 0., 100., 100., 50., np.nan, 40., 60.], index=times)
    assert common_intervals(a, b, 60).to_dict() == {times[0]: 0.}
    panel = pd.DataFrame({"Sweden": -.12, "Poland": .2, "sum": .081}, index=times)
    pairs, errors = imports_by_reporter({"DE": panel})
    assert pairs["DE", "SE"].eq(-120).all() and errors["DE"] == 1.
    with pytest.raises(ValueError, match="rounding"):
        imports_by_reporter({"DE": panel.assign(sum=.085)})
    with pytest.raises(ValueError, match="trading partner"):
        imports_by_reporter({"DE": panel.assign(Sweden=np.nan)})
    for bad in (panel.drop(columns="sum"), panel.rename(columns={"Poland": "Unknown"}),
                panel.rename(columns={"Poland": "Sweden"}), pd.concat([panel, panel])):
        with pytest.raises(ValueError, match="trading partner"):
            imports_by_reporter({"DE": bad})


def test_only_frozen_windows_and_separate_schedule_and_meter():
    for name in periods():
        requests = requests_for(name)
        assert len(requests) == 4 and {q["documentType"] for q in requests.values()} == {"A09", "A11"}
        assert all(q.get("contract_MarketAgreement.Type") == ("A01" if q["documentType"] == "A09" else None)
                   for q in requests.values())
    with pytest.raises(ValueError):
        requests_for("holdout")
    t = clock("march")
    germany = pd.Series(200., index=t)
    sweden = pd.Series(0., index=t)
    frame = pd.DataFrame({"A09": 205., "A11": 190.}, index=t)
    frame.iloc[-1, 1] = np.nan
    weekly = compare(germany, sweden, frame)["evaluation"]
    assert weekly["reported_zero_when_other_side_nonzero"] == {"DE": 0, "SE": 672}
    assert weekly["DE_minus_A09"]["mae_mw"] == 5.
    assert weekly["A09_minus_A11"]["mae_mw"] == 15.
    assert weekly["A09_minus_A11"]["quarters"] == 671
    with pytest.raises(ValueError, match="Unmatched"):
        compare(germany, sweden, frame.iloc[::-1])


def test_archived_national_support_and_conflicting_reports():
    root = Path(__file__).resolve().parents[1] / "docs" / "benchmarks"
    previous = json.loads((root / "source-inventory-jao-2026.json").read_bytes())
    report = json.loads((root / "source-inventory-national-2026.json").read_bytes())
    ext = report["extension"]
    assert previous["records"] == report["unchanged_records"] == 8497
    assert previous["records_sha256"] == ext["preceding_records_sha256"]
    for key in ("gfs_receipts_sha256", "planning_files_sha256"):
        assert previous[key] == report[key]
    assert report["records"] == 11556 and ext["additional"]["records"] == 3059
    assert report["forecast_eligible_records"] == 0
    assert report["entsoe"]["documents"] == 569 and report["entsoe"]["unique_delivery_scopes"] == 545
    assert ext["original_trade_sha256"] == ext["reproduced_trade_sha256"]
    windows = ext["windows"]
    assert set(windows) == set(periods())
    support = [item for d in windows.values() for item in d["series_support"].values()]
    assert [sum(item.get(k, 0) for item in support) for k in ("complete", "partial", "empty")] == [2866, 177, 2]
    counts = {"march": 199, "july": 0, "august": 0, "october": 621, "november": 930}
    for window, data in windows.items():
        trade, national = data["commercial"], data["national"]
        assert trade["paired"] == 68 and len(trade["one_reporter"]) == 14 and trade["importer_series"] == 76
        assert trade["pairs_by_native_minutes"] == {"15/15": 47, "15/60": 13, "60/60": 8}
        assert set(trade["reciprocal_disagreements"]) == ({"DE--SE"} if counts[window] else set())
        weeks = list(trade["de_lu_se4"].values())
        assert sum(w["disagreeing_quarters"] for w in weeks) == counts[window]
        assert sum(w["reported_zero_when_other_side_nonzero"]["SE"] for w in weeks) == counts[window]
        assert all(w["A09_minus_A11"]["quarters"] == 672 and not w["missing_meter_utc"] for w in weeks)
        gaps = national["load_gaps_before_substitution"]
        assert sum(r["evaluation_missing"] for r in gaps.values()) + national["observed_evaluation_load_quarters"] == 22848
        unresolved = {k: v["unresolved_evaluation"] for k, v in gaps.items() if v["unresolved_evaluation_utc"]}
        assert unresolved == {"october": {"BG": 24, "DK": 16, "IE": 24, "ME": 44},
                              "november": {"DK": 672}}.get(window, {})
