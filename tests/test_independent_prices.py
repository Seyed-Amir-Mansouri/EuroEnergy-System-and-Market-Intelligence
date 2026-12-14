import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
import requests

from euroenergy.independent_prices import _capture, _periods, _requests
from euroenergy.validation_plan import read_plan


PLAN = Path("data/independent-replay-2026.json")
QUERY = next(q for period, zone, q in _requests(read_plan(PLAN)) if period == "july" and zone == "NO1")


def _xml(zone, sequence="", start="2026-06-28T22:00Z", end="2026-07-13T22:00Z", cadence="PT15M"):
    return f"""<Publication_MarketDocument xmlns="urn:example">
        <type>A44</type><mRID>doc</mRID><revisionNumber>2</revisionNumber>
        <createdDateTime>2026-08-03T08:13:00Z</createdDateTime>
        <TimeSeries>
        {sequence}
        <auction.type>A01</auction.type><businessType>A62</businessType>
        <contract_MarketAgreement.type>A01</contract_MarketAgreement.type>
        <in_Domain.mRID>{zone}</in_Domain.mRID><out_Domain.mRID>{zone}</out_Domain.mRID>
        <currency_Unit.name>EUR</currency_Unit.name><price_Measure_Unit.name>MWH</price_Measure_Unit.name>
        <curveType>A03</curveType>
        <Period>
        <timeInterval><start>{start}</start><end>{end}</end></timeInterval>
        <resolution>{cadence}</resolution>
        <Point><price.amount>do-not-evaluate</price.amount></Point>
        </Period></TimeSeries></Publication_MarketDocument>""".encode()


def test_independent_queries_are_scoped_to_fixed_zones_and_periods():
    queries = list(_requests(read_plan(PLAN)))
    assert len(queries) == 76 == len({(period, zone) for period, zone, _ in queries})
    assert {q["periodStart"] for _, _, q in queries} == {"202606290000", "202611020000"}
    assert {q["periodEnd"] for _, _, q in queries} == {"202607130000", "202611160000"}
    assert all(q["out_Domain"] == q["in_Domain"] and q["documentType"] == "A44" for _, _, q in queries)
    seq = "classificationSequence_AttributeInstanceComponent.position"
    q = next(q for period, zone, q in queries if period == "july" and zone == "DE-LU")
    with pytest.raises(ValueError, match="sequence"):
        _periods(_xml(q["in_Domain"]), "DE-LU", q)
    data = _xml(q["in_Domain"], f"<{seq}>1</{seq}>")
    assert _periods(data, "DE-LU", q)["period_quarters"] == 1344


def test_capacity_queries_cover_both_directions_and_the_two_sacoi_legs():
    cases = list(_requests(read_plan(PLAN), "italian-capacity"))
    assert len(cases) == 32 == len(set((p, b) for p, b, _ in cases))
    for period in ("july", "november"):
        borders = {b: q for p, b, q in cases if p == period}
        assert len(borders) == 16 and sum("IT-SACODC" in b for b in borders) == 4
        assert "IT-Sardinia-to-IT-Centre-North" not in borders
        for b, q in borders.items():
            origin, destination = b.split("-to-")
            assert q["documentType"] == "A31" and q["auction.Type"] == "A01"
            assert q["out_Domain"] == borders[f"{destination}-to-{origin}"]["in_Domain"]
    _, link, q = cases[0]
    raw = _xml(q["in_Domain"]).decode().replace("A44", "A31").replace("A62", "A31")
    raw = raw.replace('<out_Domain.mRID>'+q["in_Domain"], '<out_Domain.mRID>'+q["out_Domain"])
    raw = raw.replace('<currency_Unit.name>EUR</currency_Unit.name><price_Measure_Unit.name>MWH</price_Measure_Unit.name>',
                      '<quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name>')
    assert _periods(raw.encode(), link, q)["period_quarters"] == 1344
    with pytest.raises(ValueError, match="unit"):
        _periods(raw.replace("MAW", "MWH").encode(), link, q)
    with pytest.raises(ValueError, match="zone"):
        _periods(raw.encode(), link, dict(q, out_Domain=q["in_Domain"]))


def test_periods_only_no_values_and_no_gaps_or_wrong_units():
    raw = _xml(QUERY["in_Domain"])
    meta = _periods(raw, "NO1", QUERY)
    assert meta["period_quarters"] == 1344 and meta["revision"] == "2"
    assert "do-not-evaluate" not in json.dumps(meta)
    for data in (_xml("wrong"), _xml(QUERY["in_Domain"], cadence="PT60M"),
                 _xml(QUERY["in_Domain"], start="2026-06-29T00:15Z"),
                 raw.replace(b"EUR", b"NOK"), raw.replace(b"A44", b"A09"),
                 raw.replace(b"<revisionNumber>2</revisionNumber>", b"")):
        with pytest.raises(ValueError):
            _periods(data, "NO1", QUERY)


def test_offline_points_bind_original_receipt_clock_revision_and_area(tmp_path, monkeypatch):
    from euroenergy.independent_panel import _document

    raw = _xml(QUERY["in_Domain"]).replace(b"<price.amount>do-not-evaluate",
                                           b"<position>1</position><price.amount>-5.25")
    response = SimpleNamespace(content=raw, status_code=200)
    monkeypatch.setattr(requests, "get", lambda *a, **k: response)
    record = _capture(tmp_path, "july", "NO1", QUERY, "example-token")
    record["retrieved_utc"] = "2026-08-03T08:13:01Z"
    receipt = tmp_path / "july-NO1.json"
    receipt.write_text(json.dumps(record))
    timeline = pd.date_range("2026-06-29T00:00Z", periods=1344, freq="15min")
    args = (tmp_path, "july", "NO1", QUERY, record["sha256"], timeline)
    series, meta = _document(*args)
    assert series.index.equals(timeline) and series.eq(-5.25).all() and meta["revision"] == "2"
    for edit in (dict(retrieved_utc="2026-08-03T08:12:59Z"), dict(zone="NO2"),
                 dict(metadata={**record["metadata"], "revision": "3"})):
        receipt.write_text(json.dumps({**record, **edit}))
        with pytest.raises(ValueError):
            _document(*args)
    receipt.write_text(json.dumps(record))
    (tmp_path / "july-NO1.xml").write_bytes(raw.replace(b"-5.25", b"-5.26"))
    with pytest.raises(ValueError, match="changed"):
        _document(*args)


def test_archive_reuse_is_offline_and_catches_changed_bytes(tmp_path, monkeypatch):
    raw = _xml(QUERY["in_Domain"])
    response = SimpleNamespace(content=raw, status_code=200)
    monkeypatch.setattr(requests, "get", lambda *a, **k: response)
    record = _capture(tmp_path, "july", "NO1", QUERY, "example-token")
    assert record["metadata"]["period_quarters"] == 1344
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("unexpected network call"))
    assert record == _capture(tmp_path, "july", "NO1", QUERY, None)
    (tmp_path / "july-NO1.xml").write_bytes(raw+b" ")
    with pytest.raises(ValueError, match="changed"):
        _capture(tmp_path, "july", "NO1", QUERY, None)


@pytest.mark.parametrize("failure", ["timeout", "echo", "denied", "empty"])
def test_failed_capture_never_writes_credentials(tmp_path, monkeypatch, failure):
    token = "example-secret"

    def get(url, **kwargs):
        assert kwargs["allow_redirects"] is False
        if failure == "timeout":
            raise requests.ReadTimeout(f"?securityToken={token}")
        return SimpleNamespace(status_code=403 if failure == "denied" else 200,
                               content=token.encode() if failure == "echo" else b"")

    monkeypatch.setattr(requests, "get", get)
    record = _capture(tmp_path, "july", "NO1", QUERY, token)
    assert "issue" in record
    assert all(token.encode() not in path.read_bytes() for path in tmp_path.iterdir())
    if failure != "empty":
        assert not list(tmp_path.glob("*.xml"))
