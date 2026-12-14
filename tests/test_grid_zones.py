import hashlib
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from euroenergy.grid_zones import run_grid_zone_crosswalk


pytest.importorskip("shapely")


def _polygon(zone, west, east):
    return {
        "type": "Feature", "properties": {"zone": zone},
        "geometry": {"type": "Polygon", "coordinates": [[[west, 0], [east, 0], [east, 2], [west, 2], [west, 0]]]},
    }


def test_dated_crosswalk_preserves_cutoffs_and_unresolved_buses(tmp_path, monkeypatch):
    buses = pd.DataFrame(
        {"country": ["IT"] * 4 + ["FR", "IT", "IT"], "area": ["IT"] * 4 + ["FR", "IT", "IT"],
         "x": [0.5, 1.5, 1, 3, 0.5, None, 0.5], "y": [1] * 7,
         "is_ac": [True] * 6 + [False]},
        index=pd.Index(["west", "east", "edge", "outside", "other_country", "missing", "dc"], name="bus_id"),
    )
    (tmp_path / "buses.csv").write_text("fixture bus snapshot", encoding="utf-8")
    monkeypatch.setattr("euroenergy.grid_zones.load_grid", lambda _: SimpleNamespace(buses=buses))

    geometry = tmp_path / "shape.geojson"
    geometry.write_text(json.dumps({
        "type": "FeatureCollection",
        "features": [_polygon("old_south", 0, 2), _polygon("south", 0, 1), _polygon("calabria", 1, 2)],
    }), encoding="utf-8")
    baseline = {
        "countries": "IT", "file": geometry.name, "sha256": hashlib.sha256(geometry.read_bytes()).hexdigest(),
        "source_ref": "fixture boundary publication", "feature_property": "zone",
    }
    manifest = tmp_path / "boundaries.csv"
    rows = pd.DataFrame([
        {**baseline, "area": "IT-South", "valid_from_utc": "2020-01-01T00:00Z",
         "valid_to_utc": "2020-12-31T23:00Z", "available_at_utc": "2020-01-01T00:00Z",
         "feature_value": "old_south"},
        *[
            {**baseline, "area": area, "valid_from_utc": "2020-12-31T23:00Z", "valid_to_utc": "2022-01-01T00:00Z",
             "available_at_utc": "2021-01-02T00:00Z", "feature_value": label}
            for area, label in [("IT-South", "south"), ("IT-Calabria", "calabria")]
        ],
    ])
    rows.to_csv(manifest, index=False)
    old = tmp_path / "old"
    run_grid_zone_crosswalk(tmp_path, manifest, old, "2020-12-31T22:59Z")
    old_buses = pd.read_csv(old / "bus_bidding_zones.csv").set_index("bus_id")
    assert old_buses.loc["east", "bidding_zone"] == "IT-South"

    cutoff = run_grid_zone_crosswalk(tmp_path, manifest, tmp_path / "cutoff", "2020-12-31T23:00Z",
                                    as_of="2020-12-31T22:00Z")
    assert cutoff["by_status"]["boundary_unavailable_at_cutoff"] == 4
    assert cutoff["sources"] == []

    output = tmp_path / "new"
    report = run_grid_zone_crosswalk(tmp_path, manifest, output, "2020-12-31T23:00Z")
    assert report["mapped_to_different_area_than_replay"] == 2
    new = pd.read_csv(output / "bus_bidding_zones.csv").set_index("bus_id")
    assert new.loc["east", "bidding_zone"] == "IT-Calabria"
    assert new.loc["east", "bidding_zone_eic"] == "10Y1001C--00096J"
    assert new.loc["edge", "status"] == "ambiguous"
    assert pd.isna(new.loc["edge", "bidding_zone"])
    assert new.loc["outside", "status"] == "outside_available_boundaries"
    assert new.loc["other_country", "status"] == "no_boundary_coverage"
    assert new.loc["missing", "status"] == "invalid_coordinates"
    assert new.loc["dc", "status"] == "non_ac_bus"
    assert hashlib.sha256((output / "bus_bidding_zones.csv").read_bytes()).hexdigest() == report["output_sha256"]

    geometry.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="boundary checksum mismatch"):
        run_grid_zone_crosswalk(tmp_path, manifest, output, "2020-12-31T23:00Z")
    rows.loc[0, "valid_to_utc"] = "2021-01-02T00:00Z"
    rows.to_csv(manifest, index=False)
    with pytest.raises(ValueError, match="validity windows overlap"):
        run_grid_zone_crosswalk(tmp_path, manifest, output, "2020-12-31T23:00Z")


def test_electrical_assignment_keeps_polygon_evidence_and_respects_cutoff(tmp_path, monkeypatch):
    buses = pd.DataFrame(
        {"country": ["NO", "NO"], "area": ["NO", "NO"], "x": [0.5, 0.6], "y": [1, 1], "is_ac": [True, True]},
        index=pd.Index(["terminal-300", "nearby-300"], name="bus_id"),
    )
    bus_snapshot = tmp_path / "buses.csv"
    bus_snapshot.write_text("fixture bus snapshot", encoding="utf-8")
    monkeypatch.setattr("euroenergy.grid_zones.load_grid", lambda _: SimpleNamespace(buses=buses))
    shape = tmp_path / "shapes.geojson"
    shape.write_text(json.dumps({"type": "FeatureCollection", "features": [_polygon("NO2", 0, 2)]}), encoding="utf-8")
    periods = {"valid_from_utc": "2026-03-23T00:00Z", "valid_to_utc": "2026-03-30T00:00Z"}
    boundaries = tmp_path / "boundaries.csv"
    pd.DataFrame([{
        **periods, "area": "NO2", "countries": "NO", "available_at_utc": "2026-03-22T00:00Z",
        "file": shape.name, "sha256": hashlib.sha256(shape.read_bytes()).hexdigest(), "source_ref": "fixture polygons",
    }]).to_csv(boundaries, index=False)
    source = tmp_path / "terminal.txt"
    source.write_text("Named 300 kV terminal in NO5", encoding="utf-8")
    electrical = tmp_path / "electrical.csv"
    row = {
        **periods, "bus_id": "terminal-300", "area": "NO5", "available_at_utc": "2026-03-23T08:00Z",
        "grid_buses_sha256": hashlib.sha256(bus_snapshot.read_bytes()).hexdigest(),
        "file": source.name, "sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "source_ref": "fixture operator",
    }
    pd.DataFrame([row]).to_csv(electrical, index=False)
    at = "2026-03-23T12:00Z"
    early_dir = tmp_path / "early"
    early = run_grid_zone_crosswalk(tmp_path, boundaries, early_dir, at, as_of="2026-03-23T07:45Z",
                                   electrical_assignments=electrical)
    assert early["electrical_assignments_unavailable_at_cutoff"] == 1
    assert pd.read_csv(early_dir / "bus_bidding_zones.csv").bidding_zone.tolist() == ["NO2", "NO2"]
    output = tmp_path / "assigned"
    report = run_grid_zone_crosswalk(tmp_path, boundaries, output, at, as_of="2026-03-23T08:00Z",
                                    electrical_assignments=electrical)
    actual = pd.read_csv(output / "bus_bidding_zones.csv").set_index("bus_id")
    assert actual.bidding_zone.to_dict() == {"terminal-300": "NO5", "nearby-300": "NO2"}
    assert actual.loc["terminal-300", "geographic_bidding_zone"] == "NO2"
    assert actual.loc["terminal-300", "status"] == "mapped_electrically"
    assert report["electrical_polygon_disagreements"] == 1
    assert report["electrical_assignments"][0]["source_ref"] == "fixture operator"

    source.write_text("changed source", encoding="utf-8")
    with pytest.raises(ValueError, match="electrical assignment checksum mismatch"):
        run_grid_zone_crosswalk(tmp_path, boundaries, output, at, electrical_assignments=electrical)
    bus_snapshot.write_text("different topology", encoding="utf-8")
    with pytest.raises(ValueError, match="requires the named grid snapshot"):
        run_grid_zone_crosswalk(tmp_path, boundaries, output, at, electrical_assignments=electrical)
