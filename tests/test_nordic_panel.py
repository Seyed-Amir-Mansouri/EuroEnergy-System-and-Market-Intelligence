import json
from types import SimpleNamespace

import pandas as pd
import pytest
import requests

from euroenergy.independent_panel import _document
from euroenergy.independent_prices import _capture, _requests
from euroenergy.nordic_panel import ARCHIVE, _retrieve, audit
from euroenergy.nordic_plan import NORDIC_SHA256, read_nordic_plan


REQUEST = next(row for row in _requests(read_nordic_plan()) if row[:2] == ("october", "NO1"))


def _response():
    zone = REQUEST[-1]["in_Domain"]
    raw = f"""<Publication_MarketDocument>
        <type>A44</type><mRID>doc</mRID><revisionNumber>1</revisionNumber>
        <createdDateTime>2026-10-27T00:00Z</createdDateTime>
        <TimeSeries>
        <auction.type>A01</auction.type><businessType>A62</businessType>
        <contract_MarketAgreement.type>A01</contract_MarketAgreement.type>
        <in_Domain.mRID>{zone}</in_Domain.mRID><out_Domain.mRID>{zone}</out_Domain.mRID>
        <currency_Unit.name>EUR</currency_Unit.name><price_Measure_Unit.name>MWH</price_Measure_Unit.name>
        <curveType>A03</curveType>
        <Period>
        <timeInterval><start>2026-10-12T00:00Z</start><end>2026-10-26T00:00Z</end></timeInterval>
        <resolution>PT15M</resolution>
        <Point><position>1</position><price.amount>12</price.amount></Point>
        <Point><position>1249</position><price.amount>15</price.amount></Point>
        <Point><position>1253</position><price.amount>21</price.amount></Point>
        </Period></TimeSeries></Publication_MarketDocument>"""
    return SimpleNamespace(content=raw.encode(), status_code=200)


def test_failed_capture_is_retained_and_only_one_new_attempt_per_pass(tmp_path, monkeypatch):
    outcomes = iter([SimpleNamespace(content=b"", status_code=599), _response()])
    monkeypatch.setattr(requests, "get", lambda *a, **k: next(outcomes))
    failure = _retrieve(tmp_path, REQUEST, "example-token", 2)
    assert len(failure) == 1 and failure[0]["issue"] == "HTTP 599"
    success = _retrieve(tmp_path, REQUEST, "example-token", 2)
    assert success[:1] == failure and "sha256" in success[1]
    assert _retrieve(tmp_path, REQUEST, None, 2) == success
    assert "example-token" not in str(success)
    folder = tmp_path / ARCHIVE / "capture-02"
    record = json.loads((folder / "october-NO1.json").read_bytes())
    assert record["plan_sha256"] == NORDIC_SHA256
    with pytest.raises(ValueError, match="frozen request"):
        _capture(folder, *REQUEST, None)


def test_repeated_hour_preserved_and_point_reader_rejects_old_plan(tmp_path, monkeypatch):
    monkeypatch.setattr(requests, "get", lambda *a, **k: _response())
    record = _capture(tmp_path, *REQUEST, "example-token", plan_sha256=NORDIC_SHA256)
    # Pin a synthetic clock independently of the test machine.
    record["retrieved_utc"] = "2026-10-27T00:01Z"
    (tmp_path / "october-NO1.json").write_text(json.dumps(record))
    clock = pd.date_range("2026-10-12T00:00Z", periods=1344, freq="15min")
    args = (tmp_path, *REQUEST, record["sha256"], clock)
    with pytest.raises(ValueError, match="changed"):
        _document(*args)
    values, meta = _document(*args, plan_sha256=NORDIC_SHA256)
    local = values.tz_convert("Europe/Oslo")
    assert local[(local.index.day == 25) & (local.index.hour == 2)].tolist() == [15]*4 + [21]*4
    assert len(values) == meta["period_quarters"] == 1344


def test_audit_has_no_implicit_network_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("ENTSOE_API_KEY", "example-token")
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("unexpected network request"))
    with pytest.raises(ValueError, match="ENTSOE_API_KEY"):
        audit(tmp_path)
    assert not list(tmp_path.iterdir())


def test_archived_catalog_and_case_selection(tmp_path):
    from euroenergy.independent_panel import PLAN, load_panel, select_panel
    from euroenergy.nordic_panel import INVENTORY, inventory, load_nordic_panel
    from euroenergy.validation_plan import read_plan
    from scripts.run_independent_replay import settings

    plan = read_nordic_plan()
    catalog = inventory()
    assert set(catalog) == set(plan["windows"])
    for window, span in plan["windows"].items():
        clock = pd.date_range(span["calibration_start"], span["end_exclusive"], freq="15min", inclusive="left")
        assert select_panel(clock, clock[672]) == (window, load_nordic_panel)
        with pytest.raises(ValueError, match="August or October"):
            select_panel(clock[:-1], clock[672])
        assert set(catalog[window]["prices"]["documents"]) == set(plan["observed_zones"])
        for kind, count in (("prices", 38), ("italian-capacity", 16)):
            entries = catalog[window][kind]["documents"]
            assert len(entries) == count
            for entry in entries.values():
                assert entry["quarters"] == 1344 and "issue" not in entry
                assert entry["attempts"][-1]["receipt_sha256"] == entry["metadata"]["receipt_sha256"]
        options = settings(tmp_path, window, "joint")
        assert options["zone_registry"] == tmp_path / "local/nordic-independent-2026" / window / "NO.json"
        with pytest.raises(ValueError, match="Unspecified"):
            settings(tmp_path, window, "sweden-italy")
    for window in ("july", "november"):
        span = read_plan(PLAN)["windows"][window]
        clock = pd.date_range(span["calibration_start"], span["end_exclusive"], freq="15min", inclusive="left")
        assert select_panel(clock, clock[672]) == (window, load_panel)
    copy = tmp_path / "inventory.json"
    copy.write_bytes(INVENTORY.read_bytes().replace(b"1344", b"1343", 1))
    with pytest.raises(ValueError, match="inventory"):
        inventory(copy)
