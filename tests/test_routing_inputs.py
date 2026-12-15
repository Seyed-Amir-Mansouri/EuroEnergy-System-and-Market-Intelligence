"""Receipt integrity, exact Norwegian load gaps and disjoint use of settlement values."""

import hashlib
import json

import pandas as pd
import pytest

from euroenergy import routing_inputs, routing_load, zonal_retry
from euroenergy.bidding_zones import BIDDING_ZONE_EIC


def test_gapped_load_is_not_extended_or_replaced():
    clock = pd.date_range("2026-09-11T05:45:00Z", periods=3, freq="15min")

    def interval(t):
        return f"""<Period><timeInterval><start>{t.isoformat()}</start>
            <end>{(t+pd.Timedelta(minutes=15)).isoformat()}</end></timeInterval>
            <resolution>PT15M</resolution><Point><position>1</position><quantity>20</quantity></Point></Period>"""

    raw = f"""<doc><type>A65</type><process.processType>A16</process.processType>
        <TimeSeries><outBiddingZone_Domain.mRID>{BIDDING_ZONE_EIC["NO2"]}</outBiddingZone_Domain.mRID>
        <businessType>A04</businessType><quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name>
        <curveType>A03</curveType>{interval(clock[0])}{interval(clock[2])}</TimeSeries></doc>""".encode()
    load = routing_load.gaps(raw, "NO2", clock)
    assert load.count() == 2 and pd.isna(load.iloc[1])
    other = pd.Series([21., 8000., 18.], index=clock)
    audit = routing_inputs.overlap(load, other)
    assert audit["matched_quarters"] == 2 and audit["settlement_only_quarters"] == 1
    assert audit["mae_mw"] == 1.5 and audit["settlement_minus_a65_mw"] == -0.5
    assert audit["a65_missing_utc"] == [[clock[1].isoformat(), clock[2].isoformat()]]
    assert pd.isna(load.iloc[1])
    with pytest.raises(ValueError, match="identity"):
        routing_load.gaps(raw, "NO4", clock)
    with pytest.raises(ValueError, match="clocks"):
        routing_inputs.overlap(load, other.iloc[::-1])


def test_retry_preserves_original_documents_and_only_repeats_transient_failures(tmp_path, monkeypatch):
    queries = {k: {"documentType": "A65", "zone": k} for k in ("NO1", "NO2")}
    start, end = "2026-06-01T00:00Z", "2026-06-15T00:00Z"
    spec = {"valid_from_utc": start, "valid_to_utc": end}
    monkeypatch.setattr(zonal_retry, "read_registry", lambda _: (spec, "registry"))
    monkeypatch.setattr(zonal_retry, "_queries", lambda _: queries.items())
    original, recovered = tmp_path / "source", tmp_path / "retry"
    original.mkdir()
    recovered.mkdir()
    issued = "2026-06-18T02:00:00Z"
    raw = f"""<doc><type>A65</type><mRID>source</mRID><revisionNumber>2</revisionNumber>
              <createdDateTime>{issued}</createdDateTime><resolution>PT15M</resolution></doc>""".encode()
    for folder in original, recovered:
        (folder / "NO1.xml").write_bytes(raw)
    (recovered / "NO2.xml").write_bytes(raw)
    times = {"requested_utc": "2026-07-12T00:00Z", "retrieved_utc": "2026-07-12T00:01Z"}
    row = {**times, "request": queries["NO1"], "http_status": 200, "sha256": hashlib.sha256(raw).hexdigest(),
           "native_resolutions": ["PT15M"], "created_utc": issued, "document_id": "source", "revision": "2"}
    failure = {**times, "request": queries["NO2"], "http_status": 599, "issue": "HTTP 599"}
    first = {"schema_version": 1, "source": zonal_retry.API_URL, "registry_sha256": "registry",
             "usage": "historical_reconstruction", "source_publication_history_verified": False,
             "start_utc": start, "end_exclusive_utc": end, "files": {"NO1": row, "NO2": failure}}

    def save(directory, report):
        (directory / zonal_retry.RECORD).write_text(json.dumps(report), encoding="utf-8")

    save(original, first)
    info, checksum, requests = zonal_retry.inspect(None, original)
    assert requests == {"NO2": queries["NO2"]}
    restored = {**row, "request": queries["NO2"], "requested_utc": "2026-07-13T00:00Z",
                "retrieved_utc": "2026-07-13T00:01Z"}
    second = {**first, "files": {"NO1": row, "NO2": restored},
              "retry": zonal_retry.lineage(info, checksum, requests)}
    save(recovered, second)
    assert zonal_retry.verify(None, original, recovered)["repeated_requests"] == ["NO2"]
    intermediate = tmp_path/"middle"
    intermediate.mkdir()
    (intermediate/"NO1.xml").write_bytes(raw)
    timeout = {"request": queries["NO2"], "requested_utc": "2026-07-12T01:00Z", "issue": "ReadTimeout"}
    save(intermediate, {**second, "files": {"NO1": row, "NO2": timeout}})
    with pytest.raises(ValueError, match="still incomplete"):
        zonal_retry.verify(None, original, intermediate)
    previous, mid_sha, retry = zonal_retry.inspect(None, intermediate)
    save(recovered, {**second, "retry": zonal_retry.lineage(previous, mid_sha, retry)})
    history = zonal_retry.verify_chain(None, original, (intermediate, recovered))
    assert history[1]["parent_receipt_sha256"] == history[0]["receipt_sha256"] == mid_sha
    assert "retrieved_utc" not in history[1]["original_failures"]["NO2"]
    timeout["failed_utc"] = "2026-07-12T00:00Z"
    save(intermediate, {**second, "files": {"NO1": row, "NO2": timeout}})
    with pytest.raises(ValueError, match="clock"):
        zonal_retry.inspect(None, intermediate)
    timeout["failed_utc"] = "2026-07-12T01:01Z"
    save(intermediate, {**second, "files": {"NO1": row, "NO2": timeout}})
    with pytest.raises(ValueError, match="history"):
        zonal_retry.verify_chain(None, original, (intermediate, recovered))
    (intermediate/"NO2.xml").write_bytes(raw)
    with pytest.raises(ValueError, match="permanent"):
        zonal_retry.inspect(None, intermediate)
    save(recovered, {**second, "retry": {}})
    with pytest.raises(ValueError, match="history"):
        zonal_retry.verify(None, original, recovered)
    second["files"]["NO1"] = {**row, "retrieved_utc": "2026-07-13T00:01Z"}
    save(recovered, second)
    with pytest.raises(ValueError, match="replaced"):
        zonal_retry.verify(None, original, recovered)
    failure.update(http_status=404, issue="HTTP 404")
    save(original, first)
    with pytest.raises(ValueError, match="permanent"):
        zonal_retry.inspect(None, original)
