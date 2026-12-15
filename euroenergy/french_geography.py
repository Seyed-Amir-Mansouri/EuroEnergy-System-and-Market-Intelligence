"""Cross-check 2026 French AC bus geography against two municipal resolutions and region polygons."""

import argparse
from collections import Counter
import gzip
import json
from pathlib import Path

import pandas as pd

from euroenergy.french_archive import DEFAULT, SHAPES, verify
from euroenergy.grid import bus_weights, load_grid
from euroenergy.sources import GRID_FILES, _sha256


ROOT = Path("outputs/data-foundation/generation-assets")
REGIONS = ("11", "24", "27", "28", "32", "44", "52", "53", "75", "76", "84", "93")
GRID = Path("data/grid")
BENCH = Path("docs/benchmarks/physical-assignments-2026.json")


def _features(path):
    """Stream the compact feature collection, avoiding a full national geometry in memory."""
    head = '{"type":"FeatureCollection","features":['
    with gzip.open(path, "rt", encoding="utf-8") as file:
        if file.read(len(head)) != head:
            raise ValueError("Unexpected feature collection header")
        decoder = json.JSONDecoder()
        text, pos = "", 0
        while True:
            if len(text) - pos < 2:
                text, pos = text[pos:] + file.read(1 << 20), 0
            if text[pos:pos+2] == "]}":
                if text[pos+2:].strip() or file.read().strip():
                    raise ValueError("Trailing geographical data")
                return
            while True:
                try:
                    record, pos = decoder.raw_decode(text, pos)
                    break
                except json.JSONDecodeError as error:
                    chunk = file.read(1 << 20)
                    if not chunk:
                        raise ValueError("Incomplete geographical record") from error
                    text, pos = text[pos:] + chunk, 0
            yield record
            if len(text) == pos:
                text, pos = file.read(1 << 20), 0
            if text[pos:pos+1] == ",":
                pos += 1
            elif text[pos:pos+1] != "]":
                raise ValueError("Expected a feature delimiter")


def _memberships(path, buses, municipal):
    import shapely

    tree = shapely.STRtree(shapely.points(buses.x, buses.y))
    hits = {key: [] for key in buses.index}
    attributes = {}
    invalid = 0
    for record in _features(path):
        props, geometry = record["properties"], record["geometry"]
        code = props["code"]
        if (record["type"] != "Feature" or not code or code in attributes
                or geometry["type"] not in {"Polygon", "MultiPolygon"}):
            raise ValueError("Invalid or repeated administrative feature")
        region = props.get("region") if municipal else code
        attributes[code] = (region, props.get("departement"), props.get("commune", code))
        if region not in REGIONS:
            continue
        polygon = shapely.geometry.shape(geometry)
        if not polygon.is_valid or polygon.is_empty:
            invalid += 1
            continue
        for i in tree.query(polygon, predicate="covers"):
            hits[buses.index[i]].append(code)
    return hits, attributes, invalid


def _unique(values, attrs):
    # Paris, Lyon and Marseille include their child arrondissements in the
    # collection. Require the containing commune itself and a single parent.
    parents = {attrs[c][2] for c in values}
    if len(parents) == 1:
        parent = next(iter(parents))
        if parent in values and all(attrs[c][:2] == attrs[parent][:2] for c in values):
            return parent
    return None


def geography(folder, buses):
    frames, stats, codes = {}, {}, {}
    for key in SHAPES:
        print("Checking", key, flush=True)
        municipal = key.startswith("communes")
        hits, attrs, invalid = _memberships(folder / (key + ".geojson.gz"), buses, municipal)
        stats[key] = {"features": len(attrs), "skipped_invalid_mainland": invalid,
                      "matching_polygon_counts": dict(sorted(Counter(map(len, hits.values())).items()))}
        codes[key] = attrs
        frames[key.replace("-", "_")] = pd.Series({k: _unique(value, attrs) for k, value in hits.items()})
    if codes["communes-5m"] != codes["communes-100m"] or not set(REGIONS).issubset(codes["regions-5m"]):
        raise ValueError("Administrative identifiers or parent regions differ")
    frame = pd.DataFrame(frames, index=buses.index)
    municipalities = pd.DataFrame.from_dict(codes["communes-5m"], orient="index",
                                            columns=["region", "department", "parent"])
    local = frame.communes_5m.map(municipalities.region)
    frame["region"] = frame.regions_5m.where(frame.regions_5m.eq(local))
    stable = frame.communes_5m.eq(frame.communes_100m) & frame.region.notna()
    frame["stable_municipality"] = frame.communes_5m.where(stable)
    return frame, stats, municipalities


def grid_sites():
    hashes = {key: _sha256(GRID / key) for key in GRID_FILES}
    if hashes != json.loads(BENCH.read_bytes())["grid_sha256"]:
        raise ValueError("Unexpected grid vintage")
    grid = load_grid(GRID)
    buses = grid.buses.loc[grid.buses.country.eq("FR") & grid.buses.is_ac].copy()
    weights = bus_weights(grid)
    endpoints = set(grid.branches.bus0) | set(grid.branches.bus1)
    buses = buses.loc[buses.index.isin(endpoints)]
    buses["control_weight"] = weights.reindex(buses.index, fill_value=0)
    if not buses.index.is_unique or abs(buses.control_weight.sum() - 1) > 1e-8:
        raise ValueError("Duplicate or incomplete French model sites")
    return buses[["voltage", "x", "y", "control_weight"]], hashes


def locate(folder, output):
    sources = verify(folder)
    buses, hashes = grid_sites()
    mapping, stats, municipalities = geography(folder, buses)
    buses = buses.drop(columns=["x", "y"]).join(mapping, validate="one_to_one")
    output.mkdir(parents=True, exist_ok=False)
    path = output / "bus-areas.csv"
    buses.sort_index().to_csv(path, index_label="bus_id")
    municipalities.sort_index().to_csv(output / "municipalities.csv", index_label="code")
    report = {
        "schema_version": 1, "vintage": 2026, "grid_sha256": hashes,
        "forecast_eligible": False, "geography_licence": "ODbL", "source_ids": SHAPES,
        "receipt_sha256": _sha256(folder / "receipt.json"),
        "municipalities_sha256": _sha256(output / "municipalities.csv"),
        "inputs_sha256": {k: v["sha256"] for k, v in sources.items() if k.endswith(".gz")},
        "spatial_screen": stats, "connected_ac_buses": len(buses), "bus_areas_sha256": _sha256(path),
        "region_matched": int(buses.region.count()), "municipality_matched": int(buses.stable_municipality.count()),
        "region_counts": buses.region.value_counts().sort_index().to_dict(),
    }
    (output / "geography.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(report["spatial_screen"], report["region_matched"], report["municipality_matched"])


def checked_areas(folder, areas):
    verify(folder)
    report = json.loads((areas / "geography.json").read_bytes())
    original, hashes = grid_sites()
    if (report["schema_version"] != 1 or report["forecast_eligible"] is not False
            or report["vintage"] != 2026 or report["source_ids"] != SHAPES or report["grid_sha256"] != hashes
            or report["receipt_sha256"] != _sha256(folder / "receipt.json")
            or report["bus_areas_sha256"] != _sha256(areas / "bus-areas.csv")
            or report["municipalities_sha256"] != _sha256(areas / "municipalities.csv")):
        raise ValueError("Different geographical inputs")
    buses = pd.read_csv(areas / "bus-areas.csv", dtype="string").set_index("bus_id", verify_integrity=True)
    municipal = pd.read_csv(areas / "municipalities.csv", dtype="string").set_index("code", verify_integrity=True)
    buses = buses.astype({"voltage": float, "control_weight": float})
    area = buses.communes_5m.map(municipal.region)
    fine = buses.communes_5m.where(buses.communes_5m.eq(buses.communes_100m) & buses.region.notna())
    if (list(buses.index) != list(original.sort_index().index) or set(buses.region.dropna()) != set(REGIONS)
            or not buses.region.equals(area.where(buses.regions_5m.eq(area)))
            or not fine.equals(buses.stable_municipality)
            or not buses.voltage.eq(original.voltage.loc[buses.index]).all()
            or (buses.control_weight - original.control_weight.loc[buses.index]).abs().max() > 1e-10
            or buses.control_weight.isna().any()):
        raise ValueError("Unmatched French grid or geographic assignments")
    return buses, municipal, report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=DEFAULT)
    parser.add_argument("--output", type=Path, required=True)
    locate(**vars(parser.parse_args()))
