from datetime import date, datetime, timedelta, timezone
import hashlib
from types import SimpleNamespace

import pandas as pd
import pytest

from euroenergy import prospective_prices as http
from euroenergy import validation_archive as capture
from scripts import audit_validation_archive as audit


UTC = timezone.utc
DAY = date(2026, 12, 15)


def document(params, now, amount=32, *, fixed=False):
    first, end = [datetime.strptime(params[k], "%Y%m%d%H%M").replace(tzinfo=UTC)
                  for k in ("periodStart", "periodEnd")]
    kind = params["documentType"]
    if kind == "A44":
        zone = params["in_Domain"]
        product = f"""<auction.type>A01</auction.type><businessType>A62</businessType>
        <in_Domain.mRID>{zone}</in_Domain.mRID><out_Domain.mRID>{zone}</out_Domain.mRID>
        <contract_MarketAgreement.type>A01</contract_MarketAgreement.type>
        <currency_Unit.name>EUR</currency_Unit.name><price_Measure_Unit.name>MWH</price_Measure_Unit.name>"""
        if zone == capture.BIDDING_ZONE_EIC["DE-LU"]:
            product += ("<classificationSequence_AttributeInstanceComponent.position>1"
                        "</classificationSequence_AttributeInstanceComponent.position>")
        field = "price.amount"
    else:
        product = f"""<businessType>A04</businessType><quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name>
        <outBiddingZone_Domain.mRID>{params['outBiddingZone_Domain']}</outBiddingZone_Domain.mRID>"""
        field = "quantity"
    return f"""<MarketDocument><mRID>test-document</mRID><revisionNumber>1</revisionNumber>
      <createdDateTime>{now.isoformat()}</createdDateTime><type>{kind}</type>
      <process.processType>A01</process.processType><TimeSeries>{product}
      <curveType>{"A01" if fixed else "A03"}</curveType>
      <Period><timeInterval><start>{first.isoformat()}</start><end>{end.isoformat()}</end></timeInterval>
      <resolution>PT15M</resolution><Point><position>1</position><{field}>{amount}</{field}></Point>
      </Period></TimeSeries></MarketDocument>""".encode()


@pytest.fixture
def archive(tmp_path, monkeypatch):
    stamp = datetime(2026, 12, 15, 17, 45, 10, tzinfo=UTC)
    monkeypatch.setattr(capture, "now", lambda: stamp)
    monkeypatch.setattr(audit, "now", lambda: stamp)
    monkeypatch.setattr(http, "_now", lambda: pd.Timestamp(stamp))
    monkeypatch.setenv("ENTSOE_API_KEY", "synthetic-token")
    monkeypatch.setattr(http.requests, "get", lambda url, params, **kwargs: SimpleNamespace(
        status_code=200, content=document(params, stamp)))
    capture.capture(tmp_path, "17:45")
    stamp += timedelta(minutes=10)
    capture.capture(tmp_path, "17:55")
    return tmp_path


def test_repeated_observations_do_not_create_labels_or_backdate_issuance(archive):
    result = audit.audit(archive)
    assert result["unique_native_intervals"] == {"A44": 384, "A65": 384}
    assert not any(result["observed_curve_change"].values())
    for cycle in result["cycles"].values():
        for row in cycle["rows"].values():
            assert row["receipt_utc"] == row["available_from_local_capture_utc"]
            assert row["operator_publication_utc"] is row["forecast_issue_utc"] is None
            assert not row["eligible_for_prediction"]
    assert all(b"synthetic-token" not in file.read_bytes() for file in archive.rglob("*") if file.is_file())
    with pytest.raises(FileExistsError):
        capture.capture(archive, "17:55")


@pytest.mark.parametrize("mutation", ["changed", "missing", "extra", "too_late"])
def test_any_untracked_change_or_late_cycle_fails(archive, mutation):
    path = archive/"20261215T1745Z"
    xml = path/"2026-12-15_ES_A44"/"entsoe.xml"
    if mutation == "changed":
        xml.write_bytes(xml.read_bytes()+b" ")
    elif mutation == "missing":
        xml.unlink()
    elif mutation == "extra":
        (path/"duplicate").mkdir()
    else:
        file = path/"close.json"
        file.write_bytes(file.read_bytes().replace(b"17:45:10", b"17:50:00"))
    with pytest.raises(ValueError):
        audit.audit(archive)


def test_same_version_conflict_separation_and_observed_revision(archive):
    first, second = audit.audit(archive)["cycles"].values()
    with pytest.raises(ValueError, match="separated"):
        audit.changes(first, first, 300)
    row = second["rows"]["2026-12-15_ES_A44"]
    row["curve_sha256"] = hashlib.sha256(b"changed").hexdigest()
    with pytest.raises(ValueError, match="Conflicting"):
        audit.changes(first, second, 300)
    row["document_revision"] = "2"
    assert sum(audit.changes(first, second, 300).values()) == 1
    with pytest.raises(ValueError, match="Reversed"):
        row["document_revision"] = "0"
        audit.changes(first, second, 300)


@pytest.mark.parametrize("day,expected", [("2027-03-28", 92), ("2027-10-31", 100)])
@pytest.mark.parametrize("area", ["ES", "DE-LU"])
def test_dst_and_rejection_of_wrong_or_incomplete_series(day, expected, area):
    p = capture.plan()
    zone = p["zones"][area]
    first, end = capture.day_bounds(date.fromisoformat(day), zone["clock"])
    q = dict(documentType="A44", in_Domain=zone["eic"], periodStart=first.strftime("%Y%m%d%H%M"),
             periodEnd=end.strftime("%Y%m%d%H%M"))
    key = f"{day}_{area}_A44"
    received = pd.Timestamp(first)
    raw = document(q, received)
    assert audit.decode(raw, key, p, received)["intervals"] == expected
    for bad in (document(q, received, fixed=True), raw.replace(b"EUR", b"USD"),
                raw.replace(b"PT15M", b"PT60M"), raw.replace(b"position>1<", b"position>2<"),
                raw.replace(b"type>A01</contract", b"type>A07</contract"),
                raw.replace(b"</TimeSeries>", b"</TimeSeries><TimeSeries>"+raw.split(b"<TimeSeries>")[1].split(
                    b"</TimeSeries>")[0]+b"</TimeSeries>")):
        with pytest.raises(ValueError):
            audit.decode(bad, key, p, received)
    with pytest.raises(ValueError, match="after receipt"):
        audit.decode(raw, key, p, received-timedelta(seconds=1))


def test_unregistered_dates_never_reach_network(monkeypatch, tmp_path):
    p = capture.plan()
    for day in (date(2026, 4, 20), date(2027, 1, 4)):
        with pytest.raises(ValueError):
            capture.schedule(p, day, "17:45")
    with pytest.raises(ValueError):
        capture.schedule(p, DAY, "17:44")
    monkeypatch.setattr(capture, "now", lambda: datetime(2026, 12, 15, 17, 50, tzinfo=UTC))
    with pytest.raises(ValueError, match="Outside"):
        capture.capture(tmp_path, "17:45")
    assert not list(tmp_path.iterdir())
    first, stop, queries = capture.schedule(p, date(2026, 12, 16), "09:00")
    assert len(queries) == 2 and all(r["documentType"] == "A65" for r in queries.values())
