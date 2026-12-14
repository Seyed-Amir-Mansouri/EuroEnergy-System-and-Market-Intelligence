import json
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.settlement import _parse_volumes, acquire_settlement, read_settlement
from euroenergy.grid import Grid
from euroenergy.settlement_replay import _fractions, _regional_borders, _allocate_offers, great_belt_observations
from euroenergy.zonal_comparison import _national_exchanges
from euroenergy.svk_meter import RESOURCE, _records, acquire_svk_meters, meter_series


WINDOW = pd.date_range("2026-03-29T00:45Z", periods=2, freq="15min")


def _stamp(time, zone="SE1"):
    return {"timestampUTC": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "timestamp": time.tz_convert("Europe/Stockholm").strftime("%Y-%m-%dT%H:%M:%S"), "mba": zone}


def _production(zone):
    return [dict(_stamp(time, zone), hydro=20, wind=5, solar=0, nuclear=None, thermal=1, windOffshore=None,
                 energyStorage=0, other=0, total=26) for time in WINDOW]


def _consumption(zone):
    return [dict(_stamp(time, zone), metered=-20, profiled=-5, flex=None, total=-25) for time in WINDOW]


def _response(data):
    return SimpleNamespace(status_code=200, json=lambda: data, headers={}, content=json.dumps(data).encode())


def test_settlement_archive_verifies_area_code_components_and_units(tmp_path, monkeypatch):
    codes = {k: v for k, v in BIDDING_ZONE_EIC.items() if k in {"SE1", "SE2", "SE3", "SE4"}}
    def response(self, url, params, **kwargs):
        if url.endswith("/MBAOptions"):
            return _response([{"countryCode": "SE", "mbas": [{"name": z, "code": c} for z, c in codes.items()]}])
        zone = next(z for z, c in codes.items() if c == params["mba"])
        return _response(_production(zone) if url.endswith("/Volumes") else _consumption(zone))
    monkeypatch.setattr("requests.Session.get", response)
    spec = json.loads((Path(__file__).parents[1] / "data/sweden-market-march-2026.json").read_bytes())
    spec.update(valid_from_utc=WINDOW[0].isoformat(), valid_to_utc="2026-03-29T01:15Z")
    registry, folder = tmp_path / "registry.json", tmp_path / "source"
    registry.write_text(json.dumps(spec))
    acquire_settlement(registry, folder)
    areas, provenance = read_settlement(registry, folder, WINDOW)
    assert set(areas) == set(codes)
    assert areas["SE3"].load.tolist() == [100, 100]
    assert areas["SE3"].hydro.tolist() == [80, 80]
    assert "nuclear" in provenance["unreported_components"]["EXP16-SE3"]
    assert "nuclear" not in areas["SE3"]
    (folder / "EXP16-SE3.json").write_text("[]")
    with pytest.raises(ValueError, match="checksum"):
        read_settlement(registry, folder, WINDOW)


@pytest.mark.parametrize("changes", [
    {"hydro": -1}, {"wind": None}, {"total": 25}, {"mba": "SE2"},
    {"timestampUTC": "2026-03-29T01:00:00Z"}, {"timestamp": "2026-03-29T02:45:00"},
])
def test_bad_delivery_volumes_are_rejected(changes):
    rows = _production("SE1")
    rows[0].update(changes)
    with pytest.raises(ValueError):
        _parse_volumes(rows, "SE1", "EXP16", WINDOW, "Europe/Stockholm")


def test_only_exact_single_null_production_residuals_can_be_inferred():
    rows = _production("SE1")
    rows[0].update(wind=None, total=21)
    audit = {}
    values, absent = _parse_volumes(rows, "SE1", "EXP16", WINDOW, "Europe/Stockholm", residual_audit=audit)
    assert values.wind.tolist() == [0, 20]
    assert "nuclear" in absent and set(audit) == {"wind"}
    assert audit["wind"]["quarters"] == 1 and audit["wind"]["first_utc"] == WINDOW[0].isoformat()
    with pytest.raises(ValueError, match="Missing"):
        _parse_volumes(rows, "SE1", "EXP16", WINDOW, "Europe/Stockholm")
    for edit in (dict(total=21.0000001), dict(solar=None), dict(wind=float("nan"))):
        edited = [{**rows[0], **edit}, rows[1]]
        with pytest.raises(ValueError, match="Unresolved"):
            _parse_volumes(edited, "SE1", "EXP16", WINDOW, "Europe/Stockholm", residual_audit={})


def test_dispatchable_weights_use_calibration_only_and_zero_output_has_fallback():
    times = pd.date_range("2026-03-23", periods=4, freq="15min", tz="UTC")
    frame = pd.DataFrame({"a": [3, 3, 0, 0], "b": [1, 1, 0, 2]}, index=times)
    static = _fractions(frame, times[2:], False)
    varying = _fractions(frame, times[2:], True)
    assert static.a.tolist() == [0.75, 0.75]
    assert varying.a.tolist() == [0.75, 0.0]
    assert varying.sum(axis=1).eq(1).all()


def test_svk_meter_has_one_signed_flow_and_preserves_gaps(tmp_path, monkeypatch):
    row = dict(start_time_utc="2026-03-29T00:45:00", start_time_sweden="2026-03-29T01:45:00",
               from_bidding_zone="SE3", to_bidding_zone="SE2", power=350, power_unit="MW")
    payload = {"success": True, "result": {"resource_id": RESOURCE, "total": 1, "records": [row]}}
    monkeypatch.setattr("requests.Session.get", lambda *a, **k: _response(payload))
    folder = tmp_path / "observations"
    acquire_svk_meters(WINDOW[0], "2026-03-29T01:15Z", folder)
    series = meter_series(folder, "SE2", "SE3", WINDOW)
    assert series.iloc[0] == -350 and pd.isna(series.iloc[1])
    assert meter_series(folder, "SE3", "SE2", WINDOW).iloc[0] == 350
    with pytest.raises(ValueError, match="No metered"):
        meter_series(folder, "SE1", "SE2", WINDOW)
    payload["result"]["total"] = 2
    with pytest.raises(ValueError, match="truncated"):
        _records(json.dumps(payload), WINDOW)


def test_great_belt_keeps_each_hour_and_terminal(tmp_path):
    name = "ProductionConsumptionSettlement-week-limit500"
    records = [dict(PriceArea=area, HourUTC="2026-03-23T00:00:00", HourDK="2026-03-23T01:00:00",
                    ExchangeGreatBelt_MWh=power) for area, power in (("DK1", -120), ("DK2", 118))]
    raw = json.dumps(dict(records=records, dataset="ProductionConsumptionSettlement", total=2)).encode()
    (tmp_path / (name + ".json")).write_bytes(raw)
    receipt = {"status": 200, "sha256": hashlib.sha256(raw).hexdigest(), "records": 2,
               "url": "https://api.energidataservice.dk/dataset/ProductionConsumptionSettlement"}
    (tmp_path / (name + ".receipt.json")).write_text(json.dumps(receipt))
    timeline = pd.date_range("2026-03-23T00:00Z", periods=4, freq="15min")
    frame, _ = great_belt_observations(tmp_path, timeline)
    assert frame.west_mw.tolist() == [120]
    assert frame.east_mw.tolist() == [118]
    with pytest.raises(ValueError, match="complete native hours"):
        great_belt_observations(tmp_path, timeline[:3])


def test_swedish_demand_and_supply_allocation_never_add_capacity():
    times = pd.date_range("2026-03-23T00:00Z", periods=4, freq="15min")
    production = {"SE1": pd.DataFrame({"nuclear": [0, 0, 70, 0], "wind": [50, 25, 40, 0]}, index=times),
                  "SE3": pd.DataFrame({"nuclear": [50, 60, 0, 0], "wind": [25, 0, 10, 0]}, index=times)}
    history = SimpleNamespace(
        demand=pd.DataFrame(index=times[2:]),
        offers=pd.DataFrame({"area": "SE", "fuel": ["Nuclear", "Wind onshore"]},
                            index=["SE/Nuclear", "SE/Wind onshore"]),
        available=pd.DataFrame({"SE/Nuclear": 100, "SE/Wind onshore": 50}, index=times[2:]),
    )
    _, supply, _ = _allocate_offers(history, "SE", production)
    assert supply.sum(axis=1).tolist() == [150, 150]
    assert supply["SE1/Nuclear"].tolist() == [0, 0]
    assert supply["SE1/Wind onshore"].tolist() == [40, 37.5]


def test_joint_market_uses_dated_neighbour_schedule_before_capacity_proxies():
    times = pd.date_range("2026-03-23T00:00Z", periods=4, freq="15min")
    buses = pd.DataFrame({"area": ["SE3", "SE4", "NO1"]}, index=["a", "b", "c"])
    branches = pd.DataFrame({"bus0": ["a", "a"], "bus1": ["b", "c"], "rating_mw": [9000, 2500]})
    spec = {"country": "SE", "zones": ["SE3", "SE4"], "borders": [["SE3", "SE4"], ["SE3", "NO1"]],
            "fixed_external": []}
    old = pd.DataFrame({"origin": ["NO1"], "destination": ["SE"]}, index=["NO1--SE"])
    history = SimpleNamespace(corridors=old, demand=pd.DataFrame(index=times[2:], columns=["NO1", "SE"]),
                              reference_exchange=pd.DataFrame(index=times[2:]))
    schedule = {("SE3", "NO1"): pd.Series([10, -15, 800, -900], index=times)}
    links, reference, _ = _regional_borders(history, Grid(buses, branches, {}), spec, schedule,
                                            "symmetric_peak", swedish_transfer=True)
    assert links.loc["NO1--SE3", "forward_limit_mw"] == 15
    assert reference["NO1--SE3"].tolist() == [-800, 900]
    assert reference["SE3--SE4"].isna().all()
    assert links.loc["SE3--SE4", "forward_limit_mw"] == 6200
    assert links.loc["SE3--SE4", "reverse_limit_mw"] == 2800


def test_comparison_nets_only_external_free_exchange_and_preserves_sign(tmp_path):
    rows = []
    for a, b, power, fixed in [("NO1", "SE3", 60, False), ("SE2", "NO3", 35, False),
                                ("SE2", "SE3", 75, False), ("GB", "SE3", 700, True)]:
        rows.extend(dict(utc_start=t, origin=a, destination=b, simulated_exchange_mw=power,
                         fixed_trade=fixed, border=a + "--" + b) for t in WINDOW)
    pd.DataFrame(rows).to_csv(tmp_path / "border_exchanges.csv", index=False)
    result = _national_exchanges(tmp_path, "SE", WINDOW)
    assert result.columns.tolist() == ["NO"]
    assert result.NO.tolist() == [-25, -25]
