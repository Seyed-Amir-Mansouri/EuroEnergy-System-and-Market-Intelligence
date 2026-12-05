import hashlib

import pandas as pd
import pytest

from euroenergy.entsoe_price_snapshots import import_price_snapshots
from euroenergy.forecast_benchmark import ACTUAL


START = "2026-03-28T23:00:00Z"
END = "2026-03-29T22:00:00Z"
CAPTURE = "2026-03-29T08:02:06Z"


def snapshot(sequence, curve, points):
    values = "".join(
        f"<Point><position>{position}</position><price.amount>{price}</price.amount></Point>"
        for position, price in points
    )
    return f"""
    <TimeSeries>
      <auction.type>A01</auction.type><businessType>A62</businessType>
      <in_Domain.mRID>10Y1001A1001A82H</in_Domain.mRID><out_Domain.mRID>10Y1001A1001A82H</out_Domain.mRID>
      <contract_MarketAgreement.type>A01</contract_MarketAgreement.type>
      <currency_Unit.name>EUR</currency_Unit.name><price_Measure_Unit.name>MWH</price_Measure_Unit.name>
      <classificationSequence_AttributeInstanceComponent.position>{sequence}</classificationSequence_AttributeInstanceComponent.position>
      <curveType>{curve}</curveType>
      <Period><timeInterval><start>{START}</start><end>{END}</end></timeInterval>
      <resolution>PT15M</resolution>{values}</Period>
    </TimeSeries>
    """


def archive(tmp_path, *, capture=CAPTURE, curve="A03"):
    raw = f"""
    <Publication_MarketDocument xmlns="urn:iec62325.351:tc57wg16:451-3:publicationdocument:7:3">
      <type>A44</type><createdDateTime>2026-03-29T08:02:04Z</createdDateTime>
      {snapshot(2, "A03", [(1, 200)])}
      {snapshot(1, curve, [(1, -3.50), (25, 0), (92, 120)])}
    </Publication_MarketDocument>
    """.strip().encode()
    xml = tmp_path / "capture.xml"
    xml.write_bytes(raw)
    manifest = tmp_path / "captures.csv"
    pd.DataFrame([{"file": xml.name, "delivery_start_utc": START, "delivery_end_utc": END,
                   "available_at_utc": capture, "sha256": hashlib.sha256(raw).hexdigest(),
                   "source_ref": "provider/daily-capture"}]).to_csv(manifest, index=False)
    return manifest, xml


def test_a44_uses_verified_capture_and_expands_native_variable_blocks(tmp_path):
    manifest, _ = archive(tmp_path)
    output = tmp_path / "prices.csv"
    summary = import_price_snapshots(manifest, output, START, END, area="DE-LU", sequence=1)
    prices = pd.read_csv(output)
    assert summary["intervals"] == 92
    assert prices[ACTUAL].tolist() == [-3.5] * 24 + [0.0] * 67 + [120.0]
    assert pd.to_datetime(prices.available_at_utc, utc=True).eq(pd.Timestamp(CAPTURE)).all()
    assert prices.source_sequence.eq(1).all()


def test_price_import_rejects_out_of_window_manifest_before_opening_xml(tmp_path):
    manifest, xml = archive(tmp_path)
    xml.unlink()
    with pytest.raises(ValueError, match="outside the permitted delivery window"):
        import_price_snapshots(manifest, tmp_path / "prices.csv", START, "2026-03-29T21:45:00Z",
                               area="DE-LU", sequence=1)


@pytest.mark.parametrize(("capture", "curve", "expected"), [
    ("2026-03-29T08:02:03Z", "A03", "later than the declared capture"),
    (CAPTURE, "A01", "missing fixed-block prices"),
])
def test_unverifiable_price_capture_is_rejected(tmp_path, capture, curve, expected):
    manifest, _ = archive(tmp_path, capture=capture, curve=curve)
    with pytest.raises(ValueError, match=expected):
        import_price_snapshots(manifest, tmp_path / "prices.csv", START, END, area="DE-LU", sequence=1)
