import hashlib
import json
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pandas as pd
import pytest

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.grid import Grid
from euroenergy.history import OFFER_CASES, ReplayInputs
from euroenergy.zonal_comparison import _external_exchanges, _internal_exchanges, _price_metrics, _prices
from euroenergy.zonal_inputs import _actuals, acquire_zonal_archive, read_registry, read_zonal_archive
from euroenergy.zonal_flow import _meter_and_schedule
from euroenergy.zonal_replay import _infer_terminals, _offers, _reservoir_bids, split_market


START = "2026-03-16T00:00Z"
END = "2026-03-16T01:00Z"
TIMELINE = pd.date_range(START, END, freq="15min", inclusive="left")


def _block(zone, psr=None, *, values=(10,), start=START, end=END, curve="A03", pumping=False):
    direction = "out" if pumping or not psr else "in"
    domain = f"{direction}BiddingZone_Domain.mRID"
    technology = f"<MktPSRType><psrType>{psr}</psrType></MktPSRType>" if psr else ""
    points = "".join(f"<Point><position>{i}</position><quantity>{v}</quantity></Point>"
                     for i, v in enumerate(values, 1))
    return f"""<TimeSeries><businessType>{'A01' if psr else 'A04'}</businessType>
        <{domain}>{BIDDING_ZONE_EIC[zone]}</{domain}>{technology}
        <quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>{curve}</curveType>
        <Period><timeInterval><start>{start}</start><end>{end}</end></timeInterval>
        <resolution>PT15M</resolution>{points}</Period></TimeSeries>"""


def _doc(kind, *blocks):
    return (f"<Document><type>{kind}</type><process.processType>A16</process.processType>"
            + "".join(blocks) + "</Document>").encode()


def test_pumping_is_separate_load_and_dispatchable_peak_precedes_study():
    split = "2026-03-16T00:30Z"
    xml = _doc("A75", _block("NO2", "B10", end=split, values=(7,)),
               _block("NO2", "B10", start=split, values=(4,), pumping=True),
               _block("NO2", "B12", values=(80, 120, 700)))
    actuals = _actuals(xml, "NO2", "A75", TIMELINE)
    assert actuals.B10.tolist() == [7, 7, 0, 0]
    assert actuals.pumping.tolist() == [0, 0, 4, 4]
    _, capacity, load, pumps = _offers({"NO2": actuals.assign(load=12)}, {"country": "NO"},
                                      TIMELINE[:2], TIMELINE[2:], OFFER_CASES["reference"])
    assert pumps == {"NO2": 2.0}
    assert load.NO2.tolist() == [16.0, 16.0]
    assert capacity["NO2/B12"].tolist() == pytest.approx([132, 132])


@pytest.mark.parametrize("block", [
    _block("NO1", curve="A01"), _block("NO1", values=(-5,)), _block("NO1", values=("NaN",)),
    _block("NO1").replace("position>1", "position>2"), _block("NO1").replace("MAW", "MWH"),
    _block("NO1").replace("PT15M", "PT60M"), _block("NO2"), _block("NO1", end="2026-03-16T00:45Z"),
    _block("NO1") * 2, _block("NO1", end="2026-03-16T01:15Z"),
])
def test_load_rejects_bad_blocks_units_identity_and_incomplete_coverage(block):
    with pytest.raises(ValueError):
        _actuals(_doc("A65", block), "NO1", "A65", TIMELINE)


def test_pumping_cannot_fill_unrelated_gaps():
    xml = _doc("A75", _block("NO2", "B10", end="2026-03-16T00:15Z"),
               _block("NO2", "B10", start="2026-03-16T00:30Z", pumping=True))
    with pytest.raises(ValueError, match="pumped storage"):
        _actuals(xml, "NO2", "A75", TIMELINE)


def test_unknown_terminals_follow_only_an_unambiguous_domestic_component():
    branches = pd.DataFrame({"bus0": ["a", "b", "c"], "bus1": ["b", "c", "abroad"]})
    zones = pd.Series({"a": "NO3", "b": pd.NA, "c": pd.NA}, dtype="string")
    _, inferred = _infer_terminals(branches, zones)
    assert inferred == {"b": "NO3", "c": "NO3"}
    zones["c"] = "NO4"
    with pytest.raises(ValueError, match="unique domestic"):
        _infer_terminals(branches, zones)


def test_converter_preserves_distinct_market_ends_of_domestic_hvdc():
    branches = pd.DataFrame({
        "bus0": ["a", "y", "x", "z"], "bus1": ["x", "b", "y", "x"],
        "kind": ["converters", "converters", "links", "links"],
    })
    zones = pd.Series({"a": "SE3", "b": "SE4", "x": None, "y": None, "z": None}, dtype="string")
    assigned, inferred = _infer_terminals(branches, zones)
    assert inferred == {"x": "SE3", "y": "SE4", "z": "SE3"}
    assert assigned.at["x"] != assigned.at["y"]
    assert pd.isna(zones.at["x"])
    branches.loc[4] = ["x", "b", "converters"]
    with pytest.raises(ValueError, match="Conflicting"):
        _infer_terminals(branches, zones)


def _fixture(tmp_path, monkeypatch):
    registry = tmp_path / "market.json"
    registry.write_text(json.dumps({
        "schema_version": 1, "country": "DK", "control_area": "fixture",
        "delivery_timezone": "Europe/Copenhagen", "coupling": "SDAC", "capacity_calculation_region": "fixture",
        "market_time_unit_minutes": 15, "valid_from_utc": START, "valid_to_utc": END,
        "zones": ["DK1", "DK2"], "borders": [["DK1", "DK2"]], "fixed_external": [],
        "source_refs": ["test"],
    }))
    def request(url, params, **kwargs):
        kind = params["documentType"]
        if kind == "A09":
            value = 5 if params["out_Domain"] == BIDDING_ZONE_EIC["DK1"] else 1
            block = _block("DK1", values=(value,)).replace("outBiddingZone_Domain", "out_Domain")
            xml = ET.fromstring(block)
            xml.find("out_Domain.mRID").text = params["out_Domain"]
            ET.SubElement(xml, "in_Domain.mRID").text = params["in_Domain"]
            block = ET.tostring(xml, encoding="unicode")
        else:
            eic = params.get("in_Domain", params.get("outBiddingZone_Domain"))
            zone = "DK1" if eic == BIDDING_ZONE_EIC["DK1"] else "DK2"
            block = _block(zone, "B04" if kind == "A75" else None)
        return SimpleNamespace(status_code=200, content=_doc(kind, block))
    monkeypatch.setenv("ENTSOE_API_KEY", "fixture-credential")
    monkeypatch.setattr("euroenergy.zonal_inputs.requests.get", request)
    archive = tmp_path / "archive"
    acquire_zonal_archive(registry, archive)
    assert "fixture-credential" not in (archive / "source-receipt.json").read_text()
    return registry, archive


def test_validation_archive_is_separate_and_rejects_bad_endpoints(tmp_path, monkeypatch):
    registry, archive = _fixture(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="separate validation archive"):
        _meter_and_schedule(archive, "DK1", "DK2", TIMELINE)
    with pytest.raises(ValueError, match="registered domestic"):
        acquire_zonal_archive(registry, tmp_path / "validation", meter_pair=["DK2", "NO2"], meter_start=START)
    with pytest.raises(ValueError, match="both meter"):
        acquire_zonal_archive(registry, tmp_path / "validation", meter_pair=["DK2", "DK1"])
    with pytest.raises(ValueError, match="registered domestic"):
        acquire_zonal_archive(registry, tmp_path / "validation", meter_pair=["DK1", "DK2"], meter_start=END)


def test_receipt_rejects_corruption_or_relabelled_geography(tmp_path, monkeypatch):
    registry, archive = _fixture(tmp_path, monkeypatch)
    with pytest.raises(FileExistsError):
        acquire_zonal_archive(registry, archive)
    (archive / "A65-DK2.xml").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="Checksum"):
        read_zonal_archive(registry, archive, TIMELINE)
    spec = json.loads(registry.read_bytes())
    spec["borders"].append(["DK2", "DK1"])
    registry.write_text(json.dumps(spec))
    with pytest.raises(ValueError, match="duplicate"):
        read_registry(registry)


def test_archive_to_grid_and_market_with_signed_exchange(tmp_path, monkeypatch):
    registry, archive = _fixture(tmp_path, monkeypatch)
    buses = pd.DataFrame({"country": "DK", "area": "DK", "is_ac": True, "voltage": 400,
                          "x": [10, 12], "y": 55}, index=["west", "east"])
    buses.to_csv(tmp_path / "buses.csv")
    grid = Grid(buses, pd.DataFrame({"bus0": ["west"], "bus1": ["east"], "rating_mw": [100]}), {})
    mapping = tmp_path / "bus_bidding_zones.csv"
    pd.DataFrame({"bus_id": buses.index, "country": "DK", "bidding_zone": ["DK1", "DK2"],
                  "bidding_zone_eic": [BIDDING_ZONE_EIC[x] for x in ["DK1", "DK2"]],
                  "status": "mapped"}).to_csv(mapping, index=False)
    report = {
        "grid_buses_sha256": hashlib.sha256((tmp_path / "buses.csv").read_bytes()).hexdigest(),
        "output_sha256": hashlib.sha256(mapping.read_bytes()).hexdigest(),
        "sources": [dict(area=z, countries=["DK"], valid_from_utc=START, valid_to_utc=END, available_at_utc=START)
                    for z in ("DK1", "DK2")],
    }
    receipt = tmp_path / "summary.json"
    receipt.write_text(json.dumps(report))
    load = pd.DataFrame({"DK": 20}, index=TIMELINE[2:])
    history = ReplayInputs(
        load, load.isna(), pd.DataFrame({"area": ["DK"]}, index=["old"]),
        pd.DataFrame({"old": 15}, index=load.index),
        pd.DataFrame(columns=["origin", "destination"]), pd.DataFrame(index=load.index),
        {"DK1": None, "DK2": None}, pd.DataFrame({"country": ["DK"]}),
    )
    args = (history, grid, tmp_path, registry, archive, tmp_path, TIMELINE, OFFER_CASES["reference"], "symmetric_peak")
    result, mapped, provenance = split_market(*args)
    assert result.demand.columns.tolist() == ["DK1", "DK2"]
    assert mapped.buses.area.tolist() == ["DK1", "DK2"]
    assert grid.buses.area.tolist() == ["DK", "DK"]
    assert result.reference_exchange["DK1--DK2"].tolist() == [4, 4]
    assert result.corridors.at["DK1--DK2", "limit_mw"] == 4
    assert provenance["grid"]["geographic_buses"] == 2
    assert result.coverage.price_series.tolist() == ["DK1", "DK2"]
    report["sources"][0]["valid_to_utc"] = "2026-03-16T00:45Z"
    receipt.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="valid through"):
        split_market(*args)


def test_hydro_sensitivity_excludes_replay_prices():
    offers = pd.DataFrame({"area": ["NO4", "NO4"], "fuel": ["Hydro water reservoir", "Fossil gas"],
                           "price": [90., 95.]})
    prices = {"NO4": (pd.Series([-3, 10, 550, 630], index=TIMELINE), 15, "fixture")}
    assert _reservoir_bids(offers, prices, TIMELINE[:2]) == {"NO4": 3.5}
    assert offers.price.tolist() == [3.5, 95.]
    prices["NO4"][0].iloc[0] = float("nan")
    with pytest.raises(ValueError, match="complete native"):
        _reservoir_bids(offers, prices, TIMELINE[:2])


def test_price_pairing_excludes_flagged_periods_and_fails_for_gaps(tmp_path):
    rows = pd.concat([pd.DataFrame({
        "utc_start": TIMELINE, "observed_zone": zone, "model_market_area": "NO",
        "native_minutes": 15, "diagnostic_interval": [True, False, False, False],
        "observed_price_eur_per_mwh": [100, p, p, p], "simulated_price_eur_per_mwh": 20,
    }) for zone, p in (("NO1", 50), ("NO2", 10))], ignore_index=True)
    path = tmp_path / "price_comparison.csv"
    rows.to_csv(path, index=False)
    actual, simulated, flags = _prices(tmp_path, "NO", ["NO1", "NO2"], TIMELINE, False)
    scores = _price_metrics(actual, simulated, [("NO1", "NO2")], ~flags)
    assert scores["price_eur_per_mwh"]["mae"] == 20
    assert scores["spread_eur_per_mwh"]["mae"] == 40
    assert scores["spread_eur_per_mwh"]["count"] == 3
    rows.iloc[:-1].to_csv(path, index=False)
    with pytest.raises(ValueError, match="complete"):
        _prices(tmp_path, "NO", ["NO1", "NO2"], TIMELINE, False)


def test_commercial_exchange_aggregates_remote_markets_and_signed_hourly_values(tmp_path):
    pd.DataFrame({
        "utc_start": list(TIMELINE) * 3, "border": ["NO1--SE"] * 4 + ["NO4--SE"] * 4 + ["GB--NO2"] * 4,
        "origin": ["NO1"] * 4 + ["NO4"] * 4 + ["GB"] * 4, "destination": ["SE"] * 8 + ["NO2"] * 4,
        "fixed_trade": [False] * 8 + [True] * 4, "simulated_exchange_mw": [0, 40, 0, 40] + [-5] * 4 + [200] * 4,
    }).to_csv(tmp_path / "border_exchanges.csv", index=False)
    schedules = {(a, b): pd.Series(mw, index=TIMELINE) for a, b, mw in
                 [("NO4", "SE1", -2), ("NO4", "SE2", -3), ("NO1", "SE3", 20), ("NO1", "NO4", 100)]}
    result = _external_exchanges(tmp_path, ["NO1", "NO2", "NO4"], schedules, TIMELINE)
    assert list(result) == ["SE"]
    assert result["SE"]["count"] == 1
    assert result["SE"]["mae"] == 0
    native = _external_exchanges(tmp_path, ["NO1", "NO2", "NO4"], schedules, TIMELINE, period="15min")
    assert native["SE"]["count"] == 4
    assert native["SE"]["mae"] == 20


def test_internal_schedules_use_hourly_direction_and_exclude_fixed_trades(tmp_path):
    pair = ("NO1", "NO4")
    schedules = {pair: pd.Series(-20.0, index=TIMELINE)}
    data = pd.DataFrame({"utc_start": TIMELINE, "origin": "NO4", "destination": "NO1",
                         "simulated_exchange_mw": [10, 30, 0, 40], "fixed_trade": False})
    path = tmp_path / "border_exchanges.csv"
    data.to_csv(path, index=False)
    result = _internal_exchanges(tmp_path, [pair], schedules, TIMELINE)
    assert result["NO1--NO4"]["mae"] == 0
    assert result["NO1--NO4"]["count"] == 1
    data.assign(fixed_trade=True).to_csv(path, index=False)
    with pytest.raises(ValueError, match="optimised"):
        _internal_exchanges(tmp_path, [pair], schedules, TIMELINE)
