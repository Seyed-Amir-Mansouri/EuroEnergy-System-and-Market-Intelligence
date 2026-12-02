import json

import pandas as pd
import pytest
import requests

from euroenergy.entsoe_schedule import EIC, NEIGHBOURS, _download_direction, _read_direction, run_swiss_dayahead_audit


def _xml(origin, destination, points, *, curve="A01", resolution="PT15M"):
    return f"""<Publication_MarketDocument xmlns="urn:test">
    <type>A09</type><TimeSeries><out_Domain.mRID>{EIC[origin]}</out_Domain.mRID>
    <in_Domain.mRID>{EIC[destination]}</in_Domain.mRID>
    <contract_MarketAgreement.type>A01</contract_MarketAgreement.type>
    <quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>{curve}</curveType>
    <Period><timeInterval><start>2026-03-29T00:00Z</start><end>2026-03-29T02:00Z</end></timeInterval>
    <resolution>{resolution}</resolution>{points}</Period></TimeSeries></Publication_MarketDocument>""".encode()


def _point(position, quantity):
    value = f"<quantity>{quantity}</quantity>" if quantity is not None else ""
    return f"<Point><position>{position}</position>{value}</Point>"


def test_native_hourly_blocks_and_explicit_missing_values_are_preserved():
    raw = _xml("CH", "AT", _point(1, 50), resolution="PT60M")
    fixed = _read_direction(raw, "CH", "AT")
    assert fixed.iloc[:4].eq(50).all()
    assert fixed.iloc[4:].isna().all()

    raw = _xml("CH", "AT", _point(1, 50) + _point(3, None), curve="A03", resolution="PT30M")
    variable = _read_direction(raw, "CH", "AT")
    assert variable.iloc[:4].eq(50).all()
    assert variable.iloc[4:].isna().all()
    with pytest.raises(ValueError, match="bidding-zone codes"):
        _read_direction(raw, "AT", "CH")


def test_offline_day_ahead_audit_uses_both_directions_at_all_four_borders(tmp_path):
    timestamp = pd.date_range("2026-03-29T00:00Z", periods=2, freq="15min")
    (tmp_path / "summary.json").write_text(json.dumps({
        "start": timestamp[0].isoformat(), "end_exclusive": "2026-03-29T00:30Z",
    }), encoding="utf-8")
    pd.DataFrame({
        "area": "CH", "utc_start": timestamp, "demand_mw": 95,
        "unserved_mw": 5, "diagnostic_interval": False,
    }).to_csv(tmp_path / "zonal_clearing.csv", index=False)
    pd.DataFrame({
        "border": list(NEIGHBOURS) * 2, "origin": ["AT", "CH", "CH", "CH"] * 2,
        "destination": ["CH", "DE-LU", "FR", "IT"] * 2,
        "utc_start": timestamp.repeat(4), "fixed_trade": True,
        "simulated_exchange_mw": [20, 0, 30, 0] * 2,
    }).to_csv(tmp_path / "border_exchanges.csv", index=False)
    pd.DataFrame({"area": "CH", "utc_start": timestamp, "available_mw": 100}).to_csv(
        tmp_path / "generation_dispatch.csv", index=False,
    )
    cache = tmp_path / "20260329T0000Z_20260329T0030Z"
    cache.mkdir()
    for neighbour in NEIGHBOURS.values():
        exports = 20 if neighbour == "FR" else 0
        imports = 20 if neighbour == "AT" else 0
        (cache / f"CH-to-{neighbour}.xml").write_bytes(_xml("CH", neighbour, _point(1, exports) + _point(2, exports)))
        points = _point(1, imports) + _point(2, imports) if neighbour != "AT" else _point(1, imports)
        (cache / f"{neighbour}-to-CH.xml").write_bytes(_xml(neighbour, "CH", points))

    result = run_swiss_dayahead_audit(tmp_path, tmp_path, offline=True)

    assert len(result["xml_sha256"]) == 8
    assert result["complete_entsoe_dayahead_intervals"] == 1
    assert result["shortfalls_removed"] == 1
    assert result["archived_shortfall_mwh"] == pytest.approx(1.25)
    assert result["entsoe_dayahead_shortfall_mwh"] == 0


def test_connection_error_does_not_report_the_entsoe_token(monkeypatch, tmp_path):
    monkeypatch.setenv("ENTSOE_API_KEY", "abc-private-token")

    def fail(_url, **kwargs):
        assert kwargs["params"]["contract_MarketAgreement.Type"] == "A01"
        raise requests.ConnectionError(kwargs["params"]["securityToken"])

    monkeypatch.setattr(requests, "get", fail)
    with pytest.raises(ValueError, match="ENTSO-E connection failed") as error:
        _download_direction(tmp_path / "x.xml", "CH", "AT", pd.Timestamp("2026-03-29T00:00Z"), pd.Timestamp("2026-03-30T00:00Z"))
    assert "abc-private-token" not in str(error.value)
    assert not (tmp_path / "x.xml").exists()


def test_download_validates_before_caching(monkeypatch, tmp_path):
    monkeypatch.setenv("ENTSOE_API_KEY", "test-token")
    response = requests.Response()
    response.status_code = 200
    response._content = _xml("CH", "AT", _point(1, 50))
    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: response)
    start, end = pd.Timestamp("2026-03-29T00:00Z"), pd.Timestamp("2026-03-29T02:00Z")
    cache = tmp_path / "CH-to-AT.xml"

    values, digest = _download_direction(cache, "CH", "AT", start, end)

    assert values.iloc[0] == 50
    assert len(digest) == 64
    assert cache.read_bytes() == response.content
    with pytest.raises(ValueError, match="bidding-zone codes"):
        _download_direction(cache, "AT", "CH", start, end)
    assert cache.read_bytes() == response.content
