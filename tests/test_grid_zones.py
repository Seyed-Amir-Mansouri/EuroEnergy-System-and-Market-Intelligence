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
