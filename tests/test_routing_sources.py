"""Directional records are restricted to the predeclared weeks and product roles."""

import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from euroenergy import routing_borders as regional
from euroenergy import routing_gaps, routing_plan
from euroenergy.independent_panel import select_panel
from euroenergy.entsoe_schedule import API_URL
from euroenergy.routing_plan import ARCHIVE, PLAN_DIGEST


def test_independent_inputs_do_not_include_schedules_or_meters():
    for window in ("june", "september"):
        clock, header, limits = regional.configuration(window, "limits")
        other, target, series = regional.configuration(window, "observations")
        assert clock.equals(other) and len(clock) == 672
        assert header["plan_sha256"] == target["plan_sha256"] == PLAN_DIGEST
        assert header["usage"] == "historical_reconstruction" and target["usage"] == "validation_only"
        assert not header["source_publication_history_verified"] and header["source"] == API_URL
        assert len(limits) == 6 and len(series) == 26 and not set(limits).intersection(series)
        assert sorted(q["documentType"] for q in limits.values()) == ["A26"]*2+["A31"]*4
        assert len([k for k in series if k.startswith("A11")]) == 14
        assert "A09-GR-to-AL" not in series
        for key, q in {**limits, **series}.items():
            assert q["periodStart"] == clock[0].strftime("%Y%m%d%H%M")
            assert q["periodEnd"] == (clock[-1]+regional.STEP).strftime("%Y%m%d%H%M")
            if key.startswith("A26"):
                assert q["businessType"] == "B08" and "RO" in key
    with pytest.raises(ValueError):
        regional.configuration("march", "limits")
    with pytest.raises(ValueError):
        regional.configuration("june", "market")


def test_hourly_meter_preserves_missing_times_and_rechecks_geography(tmp_path):
    clock, _, tasks = regional.configuration("june", "observations")
    key = "A11-BG-to-GR"
    q = tasks[key]
    xml = f"""<doc><type>A11</type><mRID>meter</mRID><revisionNumber>1</revisionNumber>
    <createdDateTime>2026-06-17T00:00Z</createdDateTime>
    <TimeSeries><out_Domain.mRID>{q["out_Domain"]}</out_Domain.mRID>
    <in_Domain.mRID>{q["in_Domain"]}</in_Domain.mRID><businessType>A66</businessType>
    <quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>A03</curveType>
    <Period><timeInterval><start>2026-06-08T01:00Z</start><end>2026-06-15T00:00Z</end></timeInterval>
    <resolution>PT60M</resolution><Point><position>1</position><quantity>83</quantity></Point>
    </Period></TimeSeries></doc>""".encode()
    file = tmp_path / (key+".xml")
    file.write_bytes(xml)
    entry = {"request": q, "sha256": hashlib.sha256(xml).hexdigest(), "document_id": "meter",
             "http_status": 200, "revision": "1", "native_resolutions": ["PT60M"],
             "created_utc": "2026-06-17T00:00Z", "requested_utc": "2026-07-01T00:00Z",
             "retrieved_utc": "2026-07-01T00:01Z"}
    values, result = regional.series(tmp_path, key, q, entry, clock)
    assert np.isnan(values.iloc[0]) and values.iloc[1:].eq(83.).all()
    assert result["missing_utc"] == [[clock[0].isoformat(), clock[4].isoformat()]]
    assert result["native_intervals"] == 167 and result["native_minutes"] == 60
    with pytest.raises(ValueError, match="timestamps"):
        regional.series(tmp_path, key, q, {**entry, "requested_utc": "2026-07-01T02:00Z"}, clock)
    changed = xml.replace(q["out_Domain"].encode(), q["in_Domain"].encode())
    file.write_bytes(changed)
    with pytest.raises(ValueError, match="bidding-zone"):
        regional.series(tmp_path, key, q, {**entry, "sha256": hashlib.sha256(changed).hexdigest()}, clock)


def test_failed_capture_is_not_a_zero_or_usable_bound(tmp_path):
    clock, header, tasks = regional.configuration("september", "limits")
    folder = tmp_path / ARCHIVE / "september" / "limits-01"
    folder.mkdir(parents=True)
    records = {key: {"request": q, "issue": "HTTP 503", "http_status": 503} for key, q in tasks.items()}
    path = folder / "source-receipt.json"
    path.write_text(json.dumps({**header, "files": records}), encoding="utf-8")
    values, proof = regional.verify(tmp_path, "september", "limits")
    assert not values and not proof["complete"] and len(proof["unavailable"]) == 6
    assert proof["unavailable"]["A26-BG-to-RO"]["missing_utc"] == [
        [clock[0].isoformat(), (clock[-1]+pd.Timedelta(minutes=15)).isoformat()]]
    with pytest.raises(ValueError, match="Unverified"):
        regional.limits(tmp_path, "september", proof)
    path.write_text(json.dumps({**header, "usage": "validation_only", "files": records}), encoding="utf-8")
    with pytest.raises(ValueError, match="scope"):
        regional.verify(tmp_path, "september", "limits")


def test_frozen_inventory_routes_only_these_delivery_clocks(tmp_path):
    source = routing_plan.inventory()
    for window, span in routing_plan.read_routing_plan()["windows"].items():
        clock = pd.date_range(span["calibration_start"], span["end_exclusive"], freq="15min", inclusive="left")
        assert select_panel(clock, clock[672]) == (window, routing_plan.load_routing_panel)
        with pytest.raises(ValueError):
            select_panel(clock[1:], clock[672])
        for kind, count in (("prices", 38), ("italian-capacity", 16)):
            records = source[window][kind]["documents"]
            assert len(records) == count
            for record in records.values():
                assert record["quarters"] == 1344 and record["metadata"]["resolution"] == "PT15M"
                assert record["metadata"]["receipt_sha256"] == record["attempts"][-1]["receipt_sha256"]
    file = tmp_path / "copied.json"
    file.write_bytes(routing_plan.INVENTORY.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert routing_plan.inventory(file) == source
    file.write_bytes(file.read_bytes().replace(b"2026-09-14", b"2026-09-15"))
    with pytest.raises(ValueError, match="inventory"):
        routing_plan.inventory(file)


def test_four_gap_queries_reproduce_all_and_only_missing_direction_hours():
    initial = regional.inventory()
    assert all(v["observations"]["complete"] for v in initial.values())
    assert initial["june"]["limits"]["complete"] and not initial["september"]["limits"]["complete"]
    header, requests, parents = routing_gaps.requests()
    assert header["usage"] == "coverage_check_only" and len(requests) == 4
    totals = {}
    for name, request in requests.items():
        original = parents[name]
        evidence = initial["september"]["limits"]["documents"][original]
        times = tuple(pd.to_datetime(request[k], format="%Y%m%d%H%M", utc=True) for k in ("periodStart", "periodEnd"))
        assert [x.isoformat() for x in times] in evidence["missing_utc"]
        totals[original] = totals.get(original, 0) + (times[1]-times[0])//pd.Timedelta(hours=1)
        assert all(request[key] == v for key, v in evidence["request"].items() if not key.startswith("period"))
    assert totals == {"A31-BG-to-GR": 94, "A31-GR-to-BG": 24}
