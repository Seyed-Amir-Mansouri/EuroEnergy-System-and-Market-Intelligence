import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from euroenergy.norwegian_assets import PEERS, ZONES, _candidate_links, _graph_mapping, nearest_sites
from euroenergy.norwegian_demand import GROUPS, _interior, _meter_rows, _population_weights
from euroenergy.norwegian_spatial import (
    FILES, STUDY, _capacity_shares, _change, _hydro_totals, _load_profiles, load_spatial, redistribute,
)
from euroenergy.sources import GRID_FILES, _sha256


def test_source_download_verifies_vintage_and_reuses_cached_files(tmp_path, monkeypatch):
    from euroenergy import norwegian_archive as archive

    content = b"example"
    expected = hashlib.sha256(content).hexdigest()
    url = "https://example.org/stations"
    path = tmp_path / "source.pdf"
    calls = []

    def fetch(source):
        calls.append(source)
        return content, {"sha256": expected, "url": source}

    monkeypatch.setattr(archive, "_fetch", fetch)
    with pytest.raises(ValueError, match="vintage"):
        archive._static(path, url, "another")
    assert not path.exists()
    archive._static(path, url, expected)
    archive._static(path, url, expected)
    assert calls == [url, url]
    assert json.loads((tmp_path / "source.pdf.receipt.json").read_bytes())["sha256"] == expected
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="archive"):
        archive._static(path, url, expected)
    assert path.read_bytes() == b"changed"


def test_station_download_requires_stable_inventory(tmp_path, monkeypatch):
    from euroenergy import norwegian_archive as archive

    feature = {"attributes": {"objectid": 5}}
    responses = iter([{"objectIds": [5]}, {"features": [feature], "spatialReference": {"wkid": 4326}},
                      {"objectIds": [6]}])
    monkeypatch.setattr(archive, "_fetch", lambda *args: (json.dumps(next(responses)).encode(), {"status": 200}))
    with pytest.raises(ValueError, match="snapshot"):
        archive._stations(tmp_path)
    assert not list(tmp_path.iterdir())


def test_planning_graph_requires_unique_agreement():
    spec = json.loads(Path("data/norway-market-march-2026.json").read_bytes())
    mapping = dict(zip(ZONES, ["NOS1", "NOS2", "NOM1", "NON1", "NOS3"], strict=True))
    names = mapping | PEERS
    pairs = [(names[b], names[a]) for a, b in spec["borders"] + spec["fixed_external"]]
    nodes = set(mapping.values())
    assert _graph_mapping(spec, nodes, pairs) == mapping
    with pytest.raises(ValueError, match="exactly one"):
        _graph_mapping(spec, nodes, pairs[:-1])
    with pytest.raises(ValueError, match="exactly one"):
        _graph_mapping(dict(spec, borders=[], fixed_external=[]), nodes, [])


def _sites():
    return pd.DataFrame({"x": [6.0, 6.1, 6.2], "y": 61.0, "area": ["NO5", "NO5", "NO2"],
                         "voltage": 300}, index=["a", "b", "c"])


def test_candidates_reject_ties_wrong_areas_late_and_ambiguous_stations():
    sites = _sites()
    tie, distance = nearest_sites(sites, [[6.05, 61.0]])
    assert tie[0] is None and 2.6 < distance[0] < 2.8
    with pytest.raises(ValueError, match="longitude"):
        nearest_sites(sites, [[61.0, 6.05]])
    units = pd.DataFrame({"plant_id": range(1, 8), "zone": "NO5", "capacity_mw": [10] * 6 + [0]})
    points = pd.DataFrame({"plant_id": [1, 2, 3, 3, 4, 5, 7], "station_object_id": range(7),
                           "commissioning_year": [1990] * 4 + [2025, 1950, 2000], "registry_status": "D",
                           "x": [6.0, 6.2, 6.0, 6.0, 6.0, 5.0, 6.0], "y": 61.0})
    links = _candidate_links(units, points, sites, 5).set_index("plant_id")
    assert links.bus_id.dropna().to_dict() == {1: "a"}
    assert links.at[2, "nearest_zone"] == "NO2"
    assert links.loc[[3, 4, 6], "station_link"].eq("unresolved").all()
    assert links.at[5, "nearest_km"] > 5
    with pytest.raises(ValueError, match="distance"):
        _candidate_links(units, points, sites, np.inf)


def test_unresolved_hydro_stays_in_capacity_denominator():
    sites = _sites().assign(hydro_proxy_mw=[25., 0., 0.])
    units = pd.DataFrame({"plant_id": [1, 2, 3], "zone": ["NO5", "NO5", "NO2"], "capacity_mw": [25, 75, 40],
                          "bus_id": ["a", None, None], "model_voltage_kv": [300, None, None],
                          "bus_basis": ["geographic_candidate", "unresolved", "unresolved"],
                          "bus_operator_confirmed": False})
    assert _capacity_shares(units, sites).tolist() == [0.25, 0, 0]
    with pytest.raises(ValueError, match="bidding zone"):
        _capacity_shares(units.assign(bus_id=["c", None, None]), sites)
    with pytest.raises(ValueError, match="confirmed"):
        _capacity_shares(units.assign(bus_operator_confirmed=True), sites)
    with pytest.raises(ValueError, match="disagree"):
        _capacity_shares(units.assign(capacity_mw=[26, 74, 40]), sites)


def test_unique_polygon_interiors_only():
    shapely = pytest.importorskip("shapely", minversion="2")
    shapes = {"a": shapely.box(0, 0, 2, 2), "b": shapely.box(1, 0, 3, 2)}
    pts = shapely.points([[0.5, 1], [1.5, 1], [2.5, 1], [0, 1], [4, 1]])
    assert _interior(pts, shapes).tolist() == ["a", None, "b", None, None]


def test_population_uses_local_zone_and_retains_unassigned_shares():
    cells = pd.DataFrame({"code": ["0010"] * 3, "zone": ["NO5", "NO2", None],
                          "population": [4, 5, 1], "x": [6., 6.02, 6.2], "y": 61.})
    weights = _population_weights(cells, _sites())
    assert weights.loc["0010"].to_dict() == {"a": 0.4, "c": 0.5}


def test_elhub_local_spring_clock_groups_gaps_and_unknowns():
    clock = pd.date_range("2026-03-01", "2026-04-01", freq="h", tz="Europe/Oslo")
    rows = pd.DataFrame([(a.isoformat(), b.isoformat(), code, group) for a, b in zip(clock[:-1], clock[1:])
                         for code in ("0", "301") for group in GROUPS],
                        columns=["START_TIME", "END_TIME", "MUNICIPALITY_NUMBER", "CONSUMPTION_GROUP"])
    rows = rows.assign(VOLUME_KWH=3.0, METERINGPOINT_COUNT=1)
    valid = _meter_rows(rows, ["0301"])
    assert valid.utc.nunique() == 743 and set(valid.code) == {"0000", "0301"}
    for bad in [rows.iloc[1:], pd.concat([rows, rows.iloc[:1]]), rows.assign(VOLUME_KWH=-1),
                rows.assign(CONSUMPTION_GROUP="Business"), rows.assign(START_TIME="2026-03-29T02:00:00+01:00")]:
        with pytest.raises(ValueError, match="Elhub"):
            _meter_rows(bad, ["0301"])


def test_profiles_require_each_hour_and_correct_units_and_sites(tmp_path):
    timeline = STUDY[:8]
    sites = _sites()
    full = pd.DataFrame(1., index=timeline[::4], columns=sites.index)
    full.to_csv(tmp_path / FILES[3], index_label="utc_start")
    path = tmp_path / FILES[4]
    (full / 2).to_csv(path, index_label="utc_start")
    assert _load_profiles(tmp_path, sites, timeline)["nonindustrial"].sum().sum() == 3
    for bad in (full.iloc[:1], full.assign(a=np.inf), full.assign(a=-1), full * 2, full.rename(columns={"a": "x"})):
        bad.to_csv(path, index_label="utc_start")
        with pytest.raises(ValueError, match="profiles|exceeds"):
            _load_profiles(tmp_path, sites, timeline)


def test_hydro_dispatch_rejects_missing_or_impossible_offers(tmp_path):
    path = tmp_path / "dispatch.csv"
    timeline = STUDY[:4]
    rows = pd.DataFrame([(t, zone) for t in timeline for zone in ZONES], columns=["utc_start", "area"])
    rows = rows.assign(offer=rows.area + "/B12", country="NO", fuel="Hydro water reservoir",
                       available_mw=10, generation_mw=7)
    rows.to_csv(path, index=False)
    generated, headroom = _hydro_totals(path, timeline)
    assert generated.eq(7).all().all() and headroom.eq(3).all().all()
    for bad in [rows.iloc[1:], rows.assign(generation_mw=11), pd.concat([rows, rows.iloc[:1]])]:
        bad.to_csv(path, index=False)
        with pytest.raises(ValueError, match="dispatch"):
            _hydro_totals(path, timeline)


def test_reallocation_conserves_each_zone_and_quarter_including_caps():
    buses = _sites()
    shares = pd.Series([0.75, 0., 0.], index=buses.index)
    profile = pd.DataFrame([[30., 0., 0.], [0., 10., 1.]], columns=buses.index)
    generation = np.array([[10., 10., 5.]] * 2)
    load, headroom = generation.copy(), generation.copy()
    hydro = pd.DataFrame({"NO5": [16., 0.], "NO2": [5., 5.]})
    inputs = (profile, shares, (hydro, hydro / 2), {"by_zone": {}})
    allocation = np.array([[0.5, 0.5, 0.], [0., 0., 1.]])
    report = redistribute(inputs, buses, ["NO5", "NO2"], allocation, load, generation, headroom)
    np.testing.assert_allclose(load, [[20, 0, 5], [5, 15, 5]])
    np.testing.assert_allclose(generation, [[16, 4, 5], [10, 10, 5]])
    np.testing.assert_allclose(headroom, [[13, 7, 5], [10, 10, 5]])
    demand = report["by_zone"]["NO5"]["demand"]
    assert demand["moved_mwh"] == 3.75 and demand["quarters_capped"] == 1
    assert demand["applied_proxy_mwh"] == 7.5 and demand["excess_proxy_mwh"] == 2.5
    with pytest.raises(ValueError, match="zonal total"):
        _change(load, [True, True, False], np.ones((2, 2)))


def test_spatial_receipt_must_match_grid_and_outputs(tmp_path):
    from euroenergy.norwegian_spatial import _identity

    for name in (*FILES, *GRID_FILES):
        (tmp_path / name).write_bytes(b"fixture")
    correction = {"manifest_sha256": "manifest"}
    receipt = _identity(tmp_path, "digest", {}, correction)
    receipt["files_sha256"] = {name: _sha256(tmp_path / name) for name in FILES}
    (tmp_path / "summary.json").write_text(json.dumps(receipt))
    args = (tmp_path, None, tmp_path, "digest", {}, correction)
    with pytest.raises(ValueError, match="development replay"):
        load_spatial(*args, STUDY[:-1], "all", False, None)
    for name in [FILES[1], next(iter(GRID_FILES))]:
        (tmp_path / name).write_bytes(b"changed")
        with pytest.raises(ValueError, match="fingerprints"):
            load_spatial(*args, STUDY, "all", False, None)
        (tmp_path / name).write_bytes(b"fixture")


def test_meter_comparison_rejects_mismatched_cases_and_changed_data(tmp_path):
    from euroenergy.norwegian_comparison import _case

    folder = tmp_path / "weights"
    case = tmp_path / "weights-hydro"
    case.mkdir()
    path = case / "flows.csv"
    frame = pd.DataFrame({"net_deviation_mw": 0., "residual_mw": 0.}, index=STUDY)
    frame.to_csv(path, index_label="utc_start")
    receipt = {"study": "regional_dc_with_fixed_national_net_exchange", "origin": "NO5",
               "destination": "NO2", "exclude_isolated_terminals": False, "flows_sha256": _sha256(path),
               "norwegian_spatial": {"summary_sha256": "matching", "demand": None, "hydro": True}}
    (case / "summary.json").write_text(json.dumps(receipt))
    data, _ = _case(folder, "hydro", "matching")
    assert data.index.equals(STUDY)
    with pytest.raises(ValueError, match="Unmatched"):
        _case(folder, "hydro", "changed")
    frame.iloc[:-1].to_csv(path, index_label="utc_start")
    with pytest.raises(ValueError, match="Unmatched"):
        _case(folder, "hydro", "matching")
    receipt["flows_sha256"] = _sha256(path)
    (case / "summary.json").write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="quarter"):
        _case(folder, "hydro", "matching")
