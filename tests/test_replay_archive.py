import json
from pathlib import Path

import pandas as pd
import pytest

from euroenergy.british_audit import BASELINE
from euroenergy.british_settlement import demand_series, generation_versions
from euroenergy.history import _gb_history
from euroenergy.replay_archive import _british, _check_file, _energy_charts, verify_replay_sources
from euroenergy.replay_coverage import _source_quality
from euroenergy.source_contract import digest
from euroenergy.sources import Download, _sha256, market_folder


START, END = "2026-03-29T00:00Z", "2026-03-29T02:00Z"
TIMES = pd.date_range(START, END, freq="15min", inclusive="left")


def _archive(tmp_path, monkeypatch):
    folder = market_folder(tmp_path, START, END)
    price = folder / "price/DE-LU.json"
    price.parent.mkdir(parents=True)
    spec = Download(price, "https://example.test/price", {"start": START, "end": END, "bzn": "DE-LU"})
    monkeypatch.setattr("euroenergy.replay_archive.replay_downloads", lambda *args: [spec])
    price.write_text(json.dumps({
        "unit": "EUR / MWh", "license_info": "Private and internal use only", "price": [1., None, 2.],
        "unix_seconds": [int(t.timestamp()) for t in TIMES[[0, 2, 6]]],
    }))
    record = dict(path=str(price), url=spec.url, parameters=spec.parameters, status="available",
                  sha256=_sha256(price), local_file_time_utc="2026-04-03T00:10:00Z")
    manifest = folder / "sources.json"
    manifest.write_text(json.dumps([record]))
    return spec, record, manifest


def test_replay_receipts_detect_gaps_nulls_restrictions_and_altered_files(tmp_path, monkeypatch):
    spec, _, manifest = _archive(tmp_path, monkeypatch)
    inventory = verify_replay_sources(tmp_path, START, END)
    row, = inventory["sources"]
    assert row["native_minutes"] == 30 and row["missing_timestamp_quarters"] == 2
    assert row["missing_native_starts"] == [TIMES[4].isoformat()]
    assert row["series_with_null_values"] == {"price": 1}
    assert inventory["price_reuse_counts"] == {"private_and_internal_only": 1}
    assert inventory["manifest_sha256"] == _sha256(manifest)
    quality = _source_quality(inventory)
    assert quality["base_price_notices"] == {"DE-LU": "private_and_internal_only"}
    assert quality["missing_timestamp_quarters"] == {"price/DE-LU.json": 2}
    assert not quality["generation_and_load_null_native_values"]["load_mw"]
    spec.path.write_text("{}")
    with pytest.raises(ValueError, match="unverified"):
        verify_replay_sources(tmp_path, START, END)


@pytest.mark.parametrize("change", ["url", "parameters", "time", "missing", "extra", "duplicated", "wrong_window"])
def test_receipt_identity_is_bound_to_the_actual_request(tmp_path, monkeypatch, change):
    spec, record, manifest = _archive(tmp_path, monkeypatch)
    if change == "extra":
        spec.path.with_name("BE.json").write_text("{}")
    if change == "time":
        record["local_file_time_utc"] = "2026-03-30"
    if change == "url":
        record["url"] += "/other"
    if change == "parameters":
        record["parameters"] = {"bzn": "AT"}
    if change == "wrong_window":
        record["path"] = "2025/price/DE-LU.json"
    manifest.write_text(json.dumps([record] * {"missing": 0, "duplicated": 2}.get(change, 1)))
    with pytest.raises(ValueError):
        verify_replay_sources(tmp_path, START, END)


def test_failed_downloads_and_currency_mismatches_remain_visible(tmp_path, monkeypatch):
    spec, record, _ = _archive(tmp_path, monkeypatch)
    raw = json.loads(spec.path.read_bytes())
    raw.update(unit="UAH/MWh", license_info="CC BY 4.0")
    spec.path.write_text(json.dumps(raw))
    record.update(sha256=_sha256(spec.path))
    item = _check_file(spec, record, "price/DE-LU.json", TIMES)
    assert not item["accepted_currency"] and item["reuse"] == "CC-BY-4.0"
    with pytest.raises(ValueError, match="unit"):
        _check_file(spec, record, "cbet/DE.json", TIMES)
    record.update(status="unavailable", detail="Max retries exceeded (too many 429 error responses)")
    with pytest.raises(ValueError, match="Unexpected file"):
        _check_file(spec, record, "price/DE-LU.json", TIMES)
    failed = Download(tmp_path / "absent.json", spec.url, spec.parameters)
    assert _check_file(failed, record, "price/DE-LU.json", TIMES)["issue"] == "HTTP 429"


@pytest.mark.parametrize("seconds", [[0, 0], [1, 901], [0, 600], [0, 900, 1800]])
def test_energy_charts_rejects_misaligned_data(seconds):
    ticks = [int(TIMES[0].timestamp())+s for s in seconds]
    with pytest.raises(ValueError):
        _energy_charts({"unix_seconds": ticks, "price": [1., 2.]}, "price", TIMES)


def test_gb_settlement_day_and_publication_versions():
    demand = {"result": {"records": [
        {"SETTLEMENT_DATE": "2026-03-29", "SETTLEMENT_PERIOD": i, "ND": 15} for i in range(1, 5)
    ]}}
    assert not _british(demand, "gb/demand", TIMES)["missing_timestamp_quarters"]
    demand["result"]["records"][3]["SETTLEMENT_PERIOD"] = 47
    with pytest.raises(ValueError, match="settlement"):
        _british(demand, "gb/demand", TIMES)
    generation = [dict(fuelType="CCGT", startTime=START, publishTime=t.isoformat(), generation=1.)
                  for t in TIMES[1:3]]
    info = _british(generation, "gb/generation", TIMES)
    assert info["additional_version_rows"] == 1 and info["missing_timestamp_quarters"] == 6
    with pytest.raises(ValueError, match="vintages"):
        _british(generation + [generation[0]], "gb/generation", TIMES)


def test_gb_history_selects_latest_instant_even_when_string_order_is_reversed(tmp_path):
    root = tmp_path / "gb"
    root.mkdir()
    demand = {"result": {"records": [{"SETTLEMENT_DATE": "2026-03-29", "SETTLEMENT_PERIOD": 1, "ND": 80}]}}
    fuel = dict(fuelType="CCGT", startTime=START, publishTime="2026-03-29T01:00Z", generation=60.)
    older = dict(fuel, startTime="2026-03-29T01:00:00+01:00", publishTime="2026-03-29T01:30+01:00", generation=40.)
    (root / "demand.json").write_text(json.dumps(demand))
    (root / "generation.json").write_text(json.dumps([fuel, older]))
    info = _british([fuel, older], "gb/generation", TIMES)
    assert info["additional_version_rows"] == 1
    result, minutes = _gb_history(tmp_path, TIMES)
    assert minutes == 30 and result["Fossil gas"].iloc[:2].tolist() == [60., 60.]
    assert result.iloc[2:].isna().all().all()
    with pytest.raises(ValueError, match="vintages"):
        generation_versions([fuel, dict(older, publishTime="2026-03-29T02:00:00+01:00")])
    with pytest.raises(ValueError, match="offset"):
        generation_versions([dict(fuel, publishTime="2026-03-29T01:30")])


@pytest.mark.parametrize("day,periods", [("2026-03-29", 46), ("2026-07-10", 48), ("2026-10-25", 50)])
def test_gb_local_periods_match_generation_and_demand_across_clock_changes(day, periods):
    records = [{"SETTLEMENT_DATE": day, "SETTLEMENT_PERIOD": i, "ND": 100.} for i in range(1, periods+1)]
    load = demand_series(records)
    assert len(load) == periods and load.index.is_unique
    assert load.index.equals(pd.date_range(load.index[0], periods=periods, freq="30min"))
    end = load.index[-1]
    latest = dict(dataset="FUELHH", startTime=end.isoformat(), publishTime=(end+pd.Timedelta(minutes=30)).isoformat(),
                  fuelType="PS", generation=-10., settlementDate=day, settlementPeriod=periods)
    assert generation_versions([latest]).generation.iloc[0] == -10.
    with pytest.raises(ValueError, match="settlement period"):
        generation_versions([dict(latest, settlementPeriod=periods-1)])
    with pytest.raises(ValueError, match="settlement"):
        demand_series([dict(records[-1], SETTLEMENT_PERIOD=periods+1)])
    if periods == 50:
        repeated = load.index.tz_convert("Europe/London").tz_localize(None).duplicated()
        assert repeated.sum() == 2


def test_gb_archive_check_preserves_five_panels_and_records_publication_delay():
    report = json.loads(Path("docs/benchmarks/gb-settlement-2026.json").read_bytes())
    windows = report["windows"]
    assert set(windows) == {"march", "july", "august", "october", "november"}
    assert report["forecast_eligible"] is report["original_publication_and_revisions_verified"] is False
    inputs = {}
    for window, record in windows.items():
        assert record["native_half_hours"] == 672 and record["replay_quarters"] == 1344
        assert record["repeated_local_half_hours"] == (2 if window == "october" else 0)
        assert record["replay_values"] == 13440 and record["fuelhh_selected_rows"] == 20*672
        assert record["published_after_interval_end"] == sum(d["rows"] for d in record["late_publications"])
        for issue in record["late_publications"]:
            end = pd.Timestamp(issue["delivery_start_utc"]) + pd.Timedelta(minutes=30)
            assert end < pd.Timestamp(issue["earliest_utc"]) <= pd.Timestamp(issue["latest_utc"])
        inputs[window] = {"columns": report["replay_columns"], "clock": [record["start_utc"], record["end_exclusive_utc"]],
                          "mw": record["replay_mw_sha256"]}
    assert sum(r["published_after_interval_end"] for r in windows.values()) == 260
    assert digest(inputs) == BASELINE == report["previous_inputs_sha256"] == report["reproduced_inputs_sha256"]
