"""Audit effective-dated geographic and electrical bidding-zone assignments."""

import hashlib
import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from euroenergy.bidding_zones import bidding_zone_eic, check_zone_delivery_window
from euroenergy.day_ahead import AVAILABLE, _utc
from euroenergy.grid import Grid, MARKET_AREA, load_grid
from euroenergy.sources import _sha256


START = "valid_from_utc"
END = "valid_to_utc"
FIELDS = ["area", "countries", START, END, AVAILABLE, "file", "sha256", "source_ref"]
SELECTOR = ["feature_property", "feature_value"]
ELECTRICAL_FIELDS = ["bus_id", "area", START, END, AVAILABLE, "grid_buses_sha256", "file", "sha256", "source_ref"]
COUNTRY_OVERRIDE = "country_override"
CRS84 = "urn:ogc:def:crs:OGC:1.3:CRS84"


def _read_manifest(path, content):
    rows = pd.read_csv(BytesIO(content), dtype="string")
    if not set(FIELDS).issubset(rows) or rows.empty:
        raise ValueError(f"{path.name} requires nonempty rows with {', '.join(FIELDS)}")
    rows = rows.reindex(columns=[*FIELDS, *SELECTOR]).astype("string").apply(lambda column: column.str.strip())
    rows[SELECTOR] = rows[SELECTOR].replace("", pd.NA)
    if rows[FIELDS].fillna("").eq("").any().any():
        raise ValueError("Every boundary row requires validity, availability, countries, source and checksum")
    if (not rows.countries.str.fullmatch(r"[A-Z]{2}(?:\|[A-Z]{2})*").all()
            or not rows.sha256.str.fullmatch(r"[A-Fa-f0-9]{64}").all()
            or rows[SELECTOR].fillna("").eq("").sum(axis=1).eq(1).any()):
        raise ValueError("Use ISO country codes, a SHA-256 checksum and a complete optional feature selector")
    for column in (START, END, AVAILABLE):
        rows[column] = _utc(rows[column], column)
    if not rows[START].lt(rows[END]).all():
        raise ValueError("Each boundary needs a nonempty half-open validity window")
    rows["area_eic"] = rows.area.map(bidding_zone_eic)
    ordered = rows.sort_values(["area_eic", START], ignore_index=True)
    previous_end = ordered.groupby("area_eic")[END].shift()
    if ordered[START].lt(previous_end).any():
        raise ValueError("Boundary validity windows overlap for the same bidding zone")
    for row in ordered.itertuples(index=False):
        check_zone_delivery_window(row.area_eic, row.valid_from_utc, row.valid_to_utc)
    return ordered


def _load_polygon(path, raw, feature_property, feature_value):
    from shapely import is_valid_reason, union_all
    from shapely.geometry import shape

    data = json.loads(raw)
    if data.get("type") != "FeatureCollection":
        raise ValueError(f"{path.name} must be a GeoJSON FeatureCollection")
    crs = data.get("crs")
    if crs is not None and crs.get("properties", {}).get("name") != CRS84:
        raise ValueError(f"{path.name} must use WGS 84 longitude and latitude")
    polygons = []
    for feature in data.get("features", []):
        if pd.notna(feature_property) and str((feature.get("properties") or {}).get(feature_property)) != feature_value:
            continue
        geometry = feature.get("geometry") or {}
        if geometry.get("type") not in {"Polygon", "MultiPolygon"}:
            raise ValueError(f"{path.name} needs Polygon or MultiPolygon features")
        polygon = shape(geometry)
        if polygon.is_empty or not polygon.is_valid:
            raise ValueError(f"{path.name} has an unusable polygon ({is_valid_reason(polygon)})")
        west, south, east, north = polygon.bounds
        if not (-180 <= west <= east <= 180 and -90 <= south <= north <= 90):
            raise ValueError(f"{path.name} contains coordinates outside longitude and latitude bounds")
        polygons.append(polygon)
    if not polygons:
        raise ValueError(f"No polygon matches the boundary selector in {path.name}")
    return union_all(polygons)


def _read_electrical_assignments(path, content):
    rows = pd.read_csv(BytesIO(content), dtype="string")
    if not set(ELECTRICAL_FIELDS).issubset(rows) or rows.empty:
        raise ValueError(f"{path.name} requires nonempty rows with {', '.join(ELECTRICAL_FIELDS)}")
    fields = ELECTRICAL_FIELDS + ([COUNTRY_OVERRIDE] if COUNTRY_OVERRIDE in rows else [])
    rows = rows[fields].apply(lambda column: column.str.strip())
    if (rows[ELECTRICAL_FIELDS].fillna("").eq("").any().any()
            or not all(rows[name].str.fullmatch(r"[a-fA-F0-9]{64}").all()
                       for name in ("sha256", "grid_buses_sha256"))):
        raise ValueError("Electrical assignments require exact bus IDs, source evidence and SHA-256 checksums")
    if COUNTRY_OVERRIDE in rows:
        countries = rows[COUNTRY_OVERRIDE].replace("", pd.NA)
        if not countries.dropna().str.fullmatch(r"[A-Z]{2}").all():
            raise ValueError("Electrical country corrections require two uppercase country-code letters")
        rows[COUNTRY_OVERRIDE] = countries
    for column in (START, END, AVAILABLE):
        rows[column] = _utc(rows[column], column)
    if not rows[START].lt(rows[END]).all():
        raise ValueError("Each electrical assignment needs a nonempty half-open validity window")
    rows["area_eic"] = rows.area.map(bidding_zone_eic)
    ordered = rows.sort_values(["bus_id", START], ignore_index=True)
    if ordered[START].lt(ordered.groupby("bus_id")[END].shift()).any():
        raise ValueError("Electrical assignment windows overlap for the same bus")
    for row in ordered.itertuples(index=False):
        check_zone_delivery_window(row.area_eic, row.valid_from_utc, row.valid_to_utc)
    return ordered


def _electrical_source(row, file, buses, grid_digest, digests):
    if row.grid_buses_sha256.lower() != grid_digest:
        raise ValueError(f"{row.bus_id}: electrical assignment requires the named grid snapshot")
    if row.bus_id not in buses.index or not buses.at[row.bus_id, "is_ac"]:
        raise ValueError(f"{row.bus_id}: electrical assignment requires an existing AC bus")
    source = (file.parent / row.file).resolve()
    if source not in digests:
        digests[source] = _sha256(source)
    if digests[source] != row.sha256.lower():
        raise ValueError(f"{source.name} electrical assignment checksum mismatch")
    return {
        "bus_id": row.bus_id, "area": row.area, "area_eic": row.area_eic,
        START: row.valid_from_utc.isoformat(), END: row.valid_to_utc.isoformat(),
        AVAILABLE: row.available_at_utc.isoformat(), "path": str(source),
        "sha256": row.sha256.lower(), "source_ref": row.source_ref,
    }


def load_grid_with_country_assignments(grid_dir, assignments, start, end):
    """Apply declared operator country corrections to an entire historical replay window."""
    assignments = Path(assignments).resolve()
    content = assignments.read_bytes()
    rows = _read_electrical_assignments(assignments, content)
    if COUNTRY_OVERRIDE not in rows:
        raise ValueError("Electrical country corrections require the country_override column")
    selected = rows.loc[rows[COUNTRY_OVERRIDE].notna() & rows[START].lt(end) & rows[END].gt(start)]
    if selected.empty:
        raise ValueError("No electrical country corrections apply to this replay")
    if (selected[START].gt(start) | selected[END].lt(end) | selected[AVAILABLE].gt(start)).any():
        raise ValueError("Electrical country corrections must be available by the start and valid for the entire replay")
    buses_path = Path(grid_dir) / "buses.csv"
    grid_digest = _sha256(buses_path)
    grid = load_grid(grid_dir)
    if _sha256(buses_path) != grid_digest:
        raise ValueError("The grid bus file changed while loading the country corrections")
    buses = grid.buses.copy()
    countries = set(buses.country.dropna())
    evidence, digests = [], {}
    for row in selected.itertuples(index=False):
        source = _electrical_source(row, assignments, buses, grid_digest, digests)
        country = row.country_override
        if country not in countries:
            raise ValueError(f"{row.bus_id}: electrical country correction requires a country in the grid snapshot")
        evidence.append({**source, "original_country": buses.at[row.bus_id, "country"], COUNTRY_OVERRIDE: country})
        buses.loc[row.bus_id, ["country", "area"]] = (country, MARKET_AREA.get(country, country))
    return Grid(buses, grid.branches, grid.excluded), {
        "manifest_sha256": hashlib.sha256(content).hexdigest(),
        "grid_buses_sha256": grid_digest,
        "assignments": evidence,
    }


def run_grid_zone_crosswalk(grid_dir, manifest, output, at, *, as_of=None, electrical_assignments=None):
    """Resolve buses with published electrical evidence and geographic candidates."""
    try:
        from shapely import contains_xy, intersects_xy
    except ImportError:
        raise ValueError("Install the spatial extra to run the grid-zone crosswalk") from None

    manifest, output = Path(manifest).resolve(), Path(output).resolve()
    at = _utc(pd.Series([at], dtype="string"), "Boundary delivery time").iat[0]
    cutoff = _utc(pd.Series([as_of], dtype="string"), "Boundary availability cutoff").iat[0] if as_of is not None else None
    content = manifest.read_bytes()
    rows = _read_manifest(manifest, content)
    valid = rows.loc[rows[START].le(at) & rows[END].gt(at)]
    if valid.empty and electrical_assignments is None:
        raise ValueError("No boundary version applies at the requested delivery time")
    selected = valid if cutoff is None else valid.loc[valid[AVAILABLE].le(cutoff)]
    grid_dir = Path(grid_dir)
    buses_path = (grid_dir / "buses.csv").resolve()
    grid_digest = _sha256(buses_path)
    buses = load_grid(grid_dir).buses
    if _sha256(buses_path) != grid_digest:
        raise ValueError("The grid bus file changed while loading the crosswalk inputs")
    bus_data = buses[["country", "area", "x", "y", "is_ac"]].rename(columns={"area": "replay_area"})
    located = bus_data.is_ac & bus_data.x.between(-180, 180) & bus_data.y.between(-90, 90)
    valid_countries = set(valid.countries.str.split("|", regex=False).explode())
    used_countries = set(selected.countries.str.split("|", regex=False).explode())

    sources, contacts, interiors = [], {}, {}
    source_files = {}
    for row in selected.itertuples(index=False):
        path = (manifest.parent / row.file).resolve()
        if path not in source_files:
            raw = path.read_bytes()
            source_files[path] = raw, hashlib.sha256(raw).hexdigest()
        raw, digest = source_files[path]
        if digest != row.sha256.lower():
            raise ValueError(f"{path.name} boundary checksum mismatch")
        polygon = _load_polygon(path, raw, row.feature_property, row.feature_value)
        in_country = located & bus_data.country.isin(row.countries.split("|"))
        points = bus_data.loc[in_country, ["x", "y"]]
        inside = contains_xy(polygon, points.x, points.y)
        intersects = intersects_xy(polygon, points.x, points.y)
        interiors[row.area] = set(points.index[inside])
        contacts[row.area] = set(points.index[intersects])
        sources.append({"area": row.area, "area_eic": row.area_eic, "countries": row.countries.split("|"),
                        START: row.valid_from_utc.isoformat(), END: row.valid_to_utc.isoformat(),
                        AVAILABLE: row.available_at_utc.isoformat(), "path": str(path),
                        "sha256": digest, "source_ref": row.source_ref})

    area = pd.Series(pd.NA, dtype="string", index=buses.index)
    candidate_areas = pd.Series("", dtype="string", index=buses.index)
    reason = pd.Series("no_boundary_coverage", index=buses.index)
    reason.loc[bus_data.country.isin(valid_countries - used_countries)] = "boundary_unavailable_at_cutoff"
    reason.loc[bus_data.country.isin(used_countries)] = "outside_available_boundaries"
    reason.loc[~located] = "invalid_coordinates"
    reason.loc[~bus_data.is_ac] = "non_ac_bus"
    for bus in bus_data.index[located]:
        candidates = [zone for zone, members in contacts.items() if bus in members]
        candidate_areas.at[bus] = "|".join(candidates)
        if len(candidates) > 1:
            reason.at[bus] = "ambiguous"
        elif len(candidates) == 1:
            zone = candidates[0]
            if bus in interiors[zone]:
                reason.at[bus] = "mapped"
                area.at[bus] = zone
            else:
                reason.at[bus] = "on_polygon_boundary"
    assignment_summary, geographic_columns = {}, {}
    if electrical_assignments is not None:
        geographic = area.copy()
        geographic_columns = {"geographic_bidding_zone": geographic, "geographic_status": reason.copy()}
        electrical = []
        assignment_path = Path(electrical_assignments).resolve()
        assignment_content = assignment_path.read_bytes()
        assignments = _read_electrical_assignments(assignment_path, assignment_content)
        applicable = assignments.loc[assignments[START].le(at) & assignments[END].gt(at)]
        active = applicable if cutoff is None else applicable.loc[applicable[AVAILABLE].le(cutoff)]
        if valid.empty and applicable.empty:
            raise ValueError("No boundary or electrical assignment applies at the requested delivery time")
        electrical_digests = {path: digest for path, (_, digest) in source_files.items()}
        for row in active.itertuples(index=False):
            evidence = _electrical_source(row, assignment_path, buses, grid_digest, electrical_digests)
            if pd.notna(getattr(row, COUNTRY_OVERRIDE, None)):
                evidence[COUNTRY_OVERRIDE] = row.country_override
            area.at[row.bus_id] = row.area
            reason.at[row.bus_id] = "mapped_electrically"
            electrical.append(evidence)
        source_files.update({path: (None, digest) for path, digest in electrical_digests.items() if path not in source_files})
        assignment_summary = {
            "electrical_manifest_sha256": hashlib.sha256(assignment_content).hexdigest(),
            "electrical_assignments": electrical,
            "electrical_assignments_unavailable_at_cutoff": len(applicable) - len(active),
            "electrical_polygon_disagreements": int((geographic.notna() & geographic.ne(area)).sum()),
        }
        source_files[assignment_path] = None, assignment_summary["electrical_manifest_sha256"]
    result = bus_data.assign(bidding_zone=area, bidding_zone_eic=area.map(bidding_zone_eic, na_action="ignore"),
                             candidate_zones=candidate_areas, status=reason, **geographic_columns)
    csv_path = output / "bus_bidding_zones.csv"
    summary_path = output / "summary.json"
    if {csv_path, summary_path} & {manifest, *source_files, buses_path}:
        raise ValueError("Choose an output directory separate from the crosswalk inputs")
    output.mkdir(parents=True, exist_ok=True)
    report = {
        "delivery_utc": at.isoformat(),
        "mapping_method": "electrical_assignment_then_polygon" if electrical_assignments is not None else "strict_polygon_interior",
        "as_of_utc": cutoff.isoformat() if cutoff is not None else None,
        "grid_buses_sha256": grid_digest, "manifest_sha256": hashlib.sha256(content).hexdigest(),
        "sources": sources, "bus_count": len(result),
        "mapped_to_different_area_than_replay": int((area.notna() & area.ne(bus_data.replay_area)).sum()),
        "by_status": result.status.value_counts().to_dict(),
        "by_country": {
            country: group.status.value_counts().to_dict()
            for country, group in result.groupby(result.country.fillna("unknown"))
        },
        "by_bidding_zone": area.value_counts().to_dict(),
        **assignment_summary,
    }
    with TemporaryDirectory(dir=output) as temp:
        temporary = Path(temp)
        csv = temporary / csv_path.name
        receipt = temporary / summary_path.name
        result.to_csv(csv)
        report["output_sha256"] = _sha256(csv)
        receipt.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        csv.replace(csv_path)
        receipt.replace(summary_path)
    return report
