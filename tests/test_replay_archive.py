import json

import pandas as pd
import pytest

from euroenergy.replay_archive import _british, _check_file, _energy_charts, verify_replay_sources
from euroenergy.replay_coverage import _source_quality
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
