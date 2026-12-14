import hashlib
import json

import pandas as pd
import pytest
import requests

from euroenergy.entsoe_schedule import EIC, NEIGHBOURS, _download_direction, _read_direction, run_swiss_dayahead_audit
from euroenergy.hvdc_metered import compare_hvdc_metered
from euroenergy.hvdc_replay import _read_dayahead_setpoints
from euroenergy.montenegro_schedule import run_montenegro_schedule_audit


def _xml(origin, destination, points, *, curve="A01", resolution="PT15M", contract="A01"):
    return f"""<Publication_MarketDocument xmlns="urn:test">
    <type>A09</type><TimeSeries><out_Domain.mRID>{EIC[origin]}</out_Domain.mRID>
    <in_Domain.mRID>{EIC[destination]}</in_Domain.mRID>
    <contract_MarketAgreement.type>{contract}</contract_MarketAgreement.type>
    <quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>{curve}</curveType>
    <Period><timeInterval><start>2026-03-29T00:00Z</start><end>2026-03-29T02:00Z</end></timeInterval>
    <resolution>{resolution}</resolution>{points}</Period></TimeSeries></Publication_MarketDocument>""".encode()


def _point(position, quantity):
    value = f"<quantity>{quantity}</quantity>" if quantity is not None else ""
    return f"<Point><position>{position}</position>{value}</Point>"


def test_montenegro_audit_matches_both_reporters_and_requires_both_official_directions(tmp_path):
    calibration = pd.Timestamp("2026-03-28T23:00Z")
    start = pd.Timestamp("2026-03-29T00:00Z")
    end = pd.Timestamp("2026-03-29T02:00Z")
    market = tmp_path / "market"
    (market / "cbet").mkdir(parents=True)
    receipts = []
    for country, neighbour, native, values in (
        ("IT", "Montenegro", "15min", [0.6] * 4 + [0.59] * 4 + [-0.2] * 4),
        ("ME", "Italy", "1h", [-0.6, -0.59, 0.2]),
    ):
        starts = pd.date_range(calibration, end, freq=native, inclusive="left")
        raw = json.dumps({"unix_seconds": [stamp.timestamp() for stamp in starts],
                          "countries": [{"name": neighbour, "data": values}]}).encode()
        (market / "cbet" / f"{country}.json").write_bytes(raw)
        receipts.append({"url": "https://api.energy-charts.info/cbet", "status": "available",
                         "parameters": {"country": country.lower()}, "sha256": hashlib.sha256(raw).hexdigest()})
    manifest = json.dumps(receipts).encode()
    (market / "sources.json").write_bytes(manifest)

    replay = tmp_path / "replay"
    replay.mkdir()
    (replay / "summary.json").write_text(json.dumps({
        "calibration_start": calibration.isoformat(), "start": start.isoformat(), "end_exclusive": end.isoformat(),
        "market_input_manifest_sha256": hashlib.sha256(manifest).hexdigest(),
    }), encoding="utf-8")
    pd.DataFrame({
        "utc_start": pd.date_range(start, end, freq="15min", inclusive="left"), "border": "IT--ME",
        "fixed_trade_source": "observed", "observed_exchange_mw": [-590] * 4 + [200] * 4,
        "simulated_exchange_mw": [-590] * 4 + [200] * 4, "limit_mw": 600,
    }).to_csv(replay / "border_exchanges.csv", index=False)

    cache = tmp_path / "cache" / "20260329T0000Z_20260329T0200Z"
    cache.mkdir(parents=True)
    (cache / "IT-CSUD-to-ME.xml").write_bytes(_xml("IT-CSUD", "ME", _point(1, 40) + _point(2, 200), resolution="PT60M"))
    output = tmp_path / "audit"
    one_direction = run_montenegro_schedule_audit(replay, market, output, official_cache=cache.parent)
    assert one_direction["entsoe_agreement"]["matched_quarters"] == 0
    (cache / "ME-to-IT-CSUD.xml").write_bytes(_xml("ME", "IT-CSUD", _point(1, 630), resolution="PT60M"))
    result = run_montenegro_schedule_audit(replay, market, output, official_cache=cache.parent)
    assert result["energy_charts_sources"]["ME"]["native_minutes"] == 60
    assert result["energy_charts_reporter_agreement"]["matched_quarters"] == 12
    assert result["energy_charts_reporter_agreement"]["mae_mw"] == 0
    assert result["energy_charts_calibration"]["montenegro_export_600mw_quarters"] == 4
    assert result["energy_charts_replay_period"]["montenegro_to_italy_mwh"] == 590
    assert result["replay_schedule_agreement"]["matched_quarters"] == 8
    assert result["entsoe_agreement"]["matched_quarters"] == 4
    assert result["entsoe_agreement"]["mae_mw"] == 0
    quarters = pd.read_csv(output / "schedule_quarters.csv")
    assert quarters["entsoe_net_dayahead_mw"].dropna().tolist() == [-590] * 4

    (market / "cbet" / "IT.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="receipt does not match IT.json"):
        run_montenegro_schedule_audit(replay, market, output)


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


def test_total_schedule_requires_explicit_a05_contract():
    total = _xml("CH", "AT", _point(1, 50) + _point(2, 20), resolution="PT60M", contract="A05")
    assert _read_direction(total, "CH", "AT", contract_type="A05").tolist() == [50] * 4 + [20] * 4
    with pytest.raises(ValueError, match=r"contract \(A01\)"):
        _read_direction(total, "CH", "AT")
    unlabelled = total.replace(b"<contract_MarketAgreement.type>A05</contract_MarketAgreement.type>", b"")
    with pytest.raises(ValueError, match=r"contract \(A05\)"):
        _read_direction(unlabelled, "CH", "AT", contract_type="A05")


def test_official_hvdc_setpoints_use_both_directions_on_the_exact_delivery_window(tmp_path):
    timeline = pd.date_range("2026-03-29T00:00Z", periods=8, freq="15min")
    forward, reverse = tmp_path / "forward.xml", tmp_path / "reverse.xml"
    forward.write_bytes(_xml("DE-LU", "NO2", _point(1, 25) + _point(2, 0), resolution="PT60M"))
    reverse.write_bytes(_xml("NO2", "DE-LU", _point(1, 0) + _point(2, 40), resolution="PT60M"))

    targets, source = _read_dayahead_setpoints((forward, reverse), ("DE-LU", "NO2"), timeline)
    assert targets.tolist() == [25] * 4 + [-40] * 4
    assert source["out_domain"] == "10Y1001A1001A82H"
    assert source["in_domain"] == "10YNO-2--------T"
    assert source["forward_sha256"] == hashlib.sha256(forward.read_bytes()).hexdigest()

    with pytest.raises(ValueError, match="bidding-zone codes"):
        _read_dayahead_setpoints((reverse, forward), ("DE-LU", "NO2"), timeline)
    reverse.write_bytes(_xml("NO2", "DE-LU", _point(1, 0), resolution="PT60M"))
    with pytest.raises(ValueError, match="cover every replay quarter-hour"):
        _read_dayahead_setpoints((forward, reverse), ("DE-LU", "NO2"), timeline)


@pytest.mark.parametrize(("model_zones", "meter_zones"), [
    (("IT", "ME"), None),
    (("DE-LU", "NO"), ("DE-LU", "NO2")),
    (("DK", "NL"), ("DK1", "NL")),
])
def test_metered_hvdc_scores_model_averages_at_native_resolution(tmp_path, model_zones, meter_zones):
    grid = tmp_path / "grid"
    grid.mkdir()
    first, end = "2026-03-29T00:00Z", "2026-03-29T02:00Z"
    (grid / "summary.json").write_text(json.dumps({
        "positive_direction": list(model_zones), "border": "--".join(model_zones),
        "branch": "cable", "start": first, "end_exclusive": end,
    }))
    pd.DataFrame({
        "utc_start": pd.date_range(first, end, freq="15min", inclusive="left"),
        "schedule_mw": [-25] * 4 + [25] * 4, "fixed_flow_mw": [-25] * 4 + [25] * 4,
        "free_flow_mw": [-60, 10, -60, 10, 0, 0, 0, 0], "market_diagnostic": [False] * 7 + [True],
    }).to_csv(grid / "hvdc_grid_quarters.csv", index=False)
    forward, reverse = tmp_path / "forward.xml", tmp_path / "reverse.xml"
    left, right = meter_zones or model_zones
    for path, origin, destination, values in ((forward, left, right, [0, 25]), (reverse, right, left, [25, 0])):
        points = "".join(_point(i, value) for i, value in enumerate(values, 1))
        raw = _xml(origin, destination, points, resolution="PT60M")
        path.write_bytes(raw.replace(b"<type>A09</type>", b"<type>A11</type>").replace(
            b"<TimeSeries>", b"<TimeSeries><businessType>A66</businessType>",
        ))
    result = compare_hvdc_metered(grid, forward, reverse, tmp_path / "comparison", entsoe_zones=meter_zones)
    assert result["positive_direction"] == list(model_zones)
    assert result["measurement_source"]["out_domain"] == EIC[left]
    assert result["measurement_source"]["in_domain"] == EIC[right]
    if meter_zones is not None:
        assert result["measurement_source"]["positive_direction"] == list(meter_zones)
    assert result["native_minutes"] == [60]
    assert result["matched_intervals"] == 2
    assert result["diagnostic_free_intervals"] == 1
    assert result["scores"]["free_flow_mw"] == {"mae_mw": 12.5, "bias_mw": -12.5, "net_energy_error_mwh": -25.0}
    assert result["scores_without_market_diagnostics"]["free_flow_mw"]["mae_mw"] == 0
    assert result["scores"]["fixed_flow_mw"]["mae_mw"] == 0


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
