"""Screen German high-voltage generation for candidate transmission sites."""

import csv
import hashlib
import json
import re
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
import pandas as pd
from scipy.spatial.distance import cdist

from euroenergy.bidding_zones import bidding_zone_eic
from euroenergy.day_ahead import AVAILABLE, _utc
from euroenergy.grid import load_grid
from euroenergy.sources import GRID_FILES, _sha256, read_verified_snapshot, snapshot_source


UNIT_ID = r"SEE[0-9]{12}"
LOCATION_ID = r"SEL[0-9]{12}"
CONNECTION_ID = r"SAN[0-9]{12}"
EXTRA_HIGH_VOLTAGE_CODE = 348
CONNECTION_FIELDS = {
    "NetzanschlusspunktMaStRNummer": "connection_point_id",
    "LokationMaStRNummer": "technical_location_id",
    "NetzanschlusspunktBezeichnung": "connection_point_name",
    "LokationName": "technical_location_name",
    "NetzbetreiberMaStRNummer": "network_operator_id",
    "NetzbetreiberName": "network_operator_name",
    "Regelzone": "control_area",
    "IsGeplant": "planned",
}
RESOURCE_EIC = r"[0-9]{2}W[A-Z0-9-]{13}"
EARTH_RADIUS_KM = 6371.009
REGISTRY_FIELDS = {
    "EinheitMastrNummer": "mastr_id", "Anzeigename": "unit_name", "Land": "country_name",
    "Kraftwerksstatus": "registry_status", "Nettonennleistung_MW": "net_capacity_mw",
    "Spannungsebene": "reported_voltage_class", "Anschlussnetzbetreiber": "reported_network_operator",
}


def _read_bnetza(raw):
    try:
        decoded = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        decoded = raw.decode("cp1252")
    reader = csv.reader(StringIO(decoded), delimiter=";")
    header = next((row for row in reader if row and row[0] == "EinheitMastrNummer"), [])
    if not set(REGISTRY_FIELDS).issubset(header):
        raise ValueError("The BNetzA power plant list is missing its original column headers")
    table = pd.DataFrame((row for row in reader if len(row) == len(header)), columns=header, dtype="string")
    rows = (table.loc[table.EinheitMastrNummer.str.fullmatch(UNIT_ID, na=False), list(REGISTRY_FIELDS)]
            .rename(columns=REGISTRY_FIELDS).drop_duplicates())
    if rows.empty or rows.mastr_id.duplicated().any():
        raise ValueError("Expected distinct individually registered MaStR unit IDs")
    power = pd.to_numeric(rows.net_capacity_mw.str.replace(",", ".", regex=False), errors="coerce")
    rows["net_capacity_mw"] = power.where(np.isfinite(power) & power.ge(0))
    return rows


def _read_smard(raw):
    payload = json.loads(raw)
    if not isinstance(payload.get("plants"), list) or not payload["plants"]:
        raise ValueError("The SMARD metadata must contain a plant list")
    records = []
    for plant in payload["plants"]:
        coords = plant.get("coordinates")
        lat, lon = coords if isinstance(coords, list) and len(coords) == 2 else (None, None)
        for unit in plant["blocks"]:
            records.append((unit.get("id"), unit.get("blockCode"), plant.get("code"), lon, lat))
    fields = ["mastr_id", "smard_unit_eic", "smard_plant_eic", "longitude", "latitude"]
    rows = pd.DataFrame(records, columns=fields)
    rows["mastr_id"] = rows.mastr_id.astype("string").str.strip()
    rows = rows.loc[rows.mastr_id.str.fullmatch(UNIT_ID, na=False)].drop_duplicates()
    rows[["longitude", "latitude"]] = rows[["longitude", "latitude"]].apply(pd.to_numeric, errors="coerce")
    repeated = rows.mastr_id.duplicated(keep=False)
    unique = rows.loc[~repeated].copy()
    unit_eic = unique.smard_unit_eic.astype("string").str.strip().str.upper()
    valid_eic = unit_eic.str.fullmatch(RESOURCE_EIC, na=False)
    unique["unique_unit_eic"] = unit_eic.where(valid_eic & ~unit_eic.duplicated(keep=False))
    return unique, set(rows.loc[repeated, "mastr_id"])


def _read_jrc(raw):
    with ZipFile(BytesIO(raw)) as archive:
        with archive.open("JRC_OPEN_UNITS.csv") as units:
            rows = pd.read_csv(units, usecols=["eic_g", "country", "lon", "lat"], dtype={"eic_g": "string"})
    germany = rows.loc[rows.country.eq("Germany") & rows.eic_g.str.fullmatch(RESOURCE_EIC, na=False)]
    germany = germany.drop(columns="country").drop_duplicates()
    germany[["lon", "lat"]] = germany[["lon", "lat"]].apply(pd.to_numeric, errors="coerce")
    return (germany.loc[~germany.eic_g.duplicated(keep=False)]
            .rename(columns={"eic_g": "unique_unit_eic", "lon": "jrc_longitude", "lat": "jrc_latitude"}))


def _read_mastr_connections(source, selected_units):
    receipt = json.loads(read_verified_snapshot(source))
    captured = _utc(pd.Series([receipt.get("captured_at_utc")], dtype="string"), "MaStR capture").iat[0]
    if captured > pd.Timestamp(source[AVAILABLE]):
        raise ValueError("MaStR availability precedes the capture recorded in its receipt")
    count = receipt.get("connection_points")
    pages = receipt.get("pages")
    if (receipt.get("voltage_category_id") != EXTRA_HIGH_VOLTAGE_CODE or not isinstance(count, int)
            or count <= 0 or not isinstance(pages, list) or not pages):
        raise ValueError("The MaStR receipt must enumerate the extra-high-voltage connection inventory")
    directory = Path(source["path"]).parent
    connections, identifiers, page_files = [], set(), set()
    for page in pages:
        name, digest = page["file"], page["sha256"]
        if not re.fullmatch(r"ehv-[0-9]+\.json", name) or name in page_files:
            raise ValueError("The MaStR receipt requires distinct connection page filenames")
        page_files.add(name)
        payload = json.loads(read_verified_snapshot({"path": directory / name, "sha256": digest}))
        rows = payload.get("Data")
        if (payload.get("Errors") or payload.get("Total") != count
                or not isinstance(rows, list) or len(rows) != page["rows"]):
            raise ValueError(f"{name}: MaStR connection pagination does not match the receipt")
        for row in rows:
            location = row.get("LokationMaStRNummer") or ""
            point = row.get("NetzanschlusspunktMaStRNummer") or ""
            if (not re.fullmatch(LOCATION_ID, location) or not re.fullmatch(CONNECTION_ID, point)
                    or point in identifiers or row.get("SpannungsebeneDovId") != EXTRA_HIGH_VOLTAGE_CODE
                    or not isinstance(row.get("IsGeplant"), bool)):
                raise ValueError(f"{name}: invalid or duplicate MaStR connection point {point}")
            identifiers.add(point)
            unit_list = (row.get("EinheitenMaStRNummern") or "").split(",")
            unit_ids = selected_units.intersection(unit.strip() for unit in unit_list)
            details = {column: row.get(field) for field, column in CONNECTION_FIELDS.items()}
            connections.extend({"mastr_id": unit, **details} for unit in sorted(unit_ids))
    if len(identifiers) != count:
        raise ValueError("The MaStR connection pages do not cover the full declared inventory")
    return pd.DataFrame(connections, columns=["mastr_id", *CONNECTION_FIELDS.values()])


def _located(longitude, latitude):
    return longitude.between(-180, 180).fillna(False) & latitude.between(-90, 90).fillna(False)


def _unit_vectors(coordinates):
    lon, lat = np.deg2rad(coordinates).T
    return np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)))


def _kilometers(chords):
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.clip(chords / 2, 0, 1))


def _screen_sites(grid, rows, eligible, max_km, min_separation_km):
    endpoints = set(grid.branches[["bus0", "bus1"]].to_numpy().ravel())
    buses = grid.buses.loc[
        grid.buses.country.eq("DE") & grid.buses.is_ac & grid.buses.index.isin(endpoints)
        & grid.buses.voltage.ge(220) & _located(grid.buses.x, grid.buses.y)
    ].sort_index()
    sites = (buses.assign(bus_id=buses.index.astype(str))
             .groupby(["x", "y"], sort=True).agg(candidate_bus_ids=("bus_id", "|".join), bus_count=("bus_id", "size"))
             .reset_index())
    if not len(sites):
        raise ValueError("The supplied grid has no connected German AC transmission sites at or above 220 kV")
    points = rows.loc[eligible, ["longitude", "latitude"]].to_numpy(dtype=float)
    site_vectors = _unit_vectors(sites[["x", "y"]].to_numpy(dtype=float))
    distances = cdist(_unit_vectors(points), site_vectors)
    ordered = np.argsort(distances, axis=1, kind="stable")[:, :2]
    nearest = ordered[:, 0]
    summary = sites.iloc[nearest][["candidate_bus_ids", "bus_count"]].set_axis(rows.index[eligible]).copy()
    summary["distance_km"] = _kilometers(distances[np.arange(len(points)), nearest])
    summary["next_site_distance_km"] = (
        _kilometers(distances[np.arange(len(points)), ordered[:, 1]]) if len(sites) > 1 else np.nan
    )
    close = summary.distance_km.le(max_km)
    separated = summary.next_site_distance_km.sub(summary.distance_km).ge(min_separation_km)
    summary["candidate_status"] = np.select(
        [~close, summary.next_site_distance_km.isna(), ~separated, summary.bus_count.gt(1)],
        ["outside_distance_limit", "no_second_site_for_comparison", "competing_sites", "site_has_multiple_buses"],
        default="single_bus_candidate",
    )
    return summary, len(sites)


def run_german_plant_site_audit(grid_dir, manifest, output, *, as_of=None, max_km=5, min_separation_km=1):
    """Keep geographic candidates separate from evidence of electrical connections."""
    if not np.isfinite([max_km, min_separation_km]).all() or min(max_km, min_separation_km) <= 0:
        raise ValueError("Distance and separation limits must be finite and positive")
    manifest, output, grid_dir = (Path(path).resolve() for path in (manifest, output, grid_dir))
    raw_manifest = manifest.read_bytes()
    spec = json.loads(raw_manifest)
    if not isinstance(spec, dict) or not {"bnetza", "smard"}.issubset(spec):
        raise ValueError("Supply checksummed BNetzA and SMARD entries in the manifest")
    entries = {name: snapshot_source(manifest, spec[name], "Europe/Berlin")
               for name in ("bnetza", "smard", "jrc", "mastr") if name in spec}
    cutoff = _utc(pd.Series([as_of], dtype="string"), "Plant mapping cutoff").iat[0] if as_of is not None else None
    late = [name for name, item in entries.items() if cutoff is not None and pd.Timestamp(item[AVAILABLE]) > cutoff]
    if any(name in late for name in ("bnetza", "smard")):
        raise ValueError("The required plant registry or coordinates were unavailable at the requested cutoff")
    files = ("plant_site_candidates.csv", "summary.json")
    connection_file = "registered_connection_points.csv"
    inputs = {manifest, *[Path(entry["path"]) for entry in entries.values()]}
    if inputs.intersection(output / name for name in (*files, connection_file)):
        raise ValueError("The plant site audit must write to paths separate from its inputs")

    registry = _read_bnetza(read_verified_snapshot(entries["bnetza"]))
    smard, ambiguous = _read_smard(read_verified_snapshot(entries["smard"]))
    rows = registry.merge(smard, on="mastr_id", how="left", validate="one_to_one", indicator=True)
    in_country = rows.country_name.eq("Deutschland").fillna(False)
    in_service = rows.registry_status.eq("InBetrieb").fillna(False)
    is_transmission = rows.reported_voltage_class.eq("Hoechstspannung").fillna(False)
    coords = _located(rows.longitude, rows.latitude)
    parents = rows.mastr_id.isin(ambiguous)
    candidates = in_country & in_service & is_transmission & coords
    rows["bidding_zone_eic"] = pd.Series(bidding_zone_eic("DE-LU"), index=rows.index, dtype="string").where(in_country)
    rows["candidate_status"] = np.select(
        [flag.to_numpy(dtype=bool) for flag in (~in_country, ~in_service, ~is_transmission, parents,
                                               rows._merge.ne("both"), ~coords)],
        ["outside_german_scope", "not_in_service", "outside_single_transmission_voltage_class",
         "ambiguous_smard_identifier", "no_exact_smard_identifier", "missing_coordinates"], default="screened",
    )
    grid_hashes = {name: _sha256(grid_dir / name) for name in GRID_FILES}
    grid = load_grid(grid_dir)
    if grid_hashes != {name: _sha256(grid_dir / name) for name in GRID_FILES}:
        raise ValueError("The grid inputs changed while loading the topology")
    found, site_count = _screen_sites(grid, rows, candidates, max_km, min_separation_km)
    rows = rows.drop(columns="_merge").join(found.drop(columns="candidate_status"))
    rows.loc[found.index, "candidate_status"] = found.candidate_status
    scope = rows.loc[in_country & in_service & is_transmission]
    capacity_by_status = scope.groupby("candidate_status").net_capacity_mw.sum(min_count=1)
    published_capacity = scope.net_capacity_mw.dropna()
    report = {
        "manifest_sha256": hashlib.sha256(raw_manifest).hexdigest(), "sources": entries, "excluded_sources": late,
        "as_of_utc": cutoff.isoformat() if cutoff is not None else None,
        "grid_sha256": grid_hashes, "distance_limit_km": max_km, "min_separation_km": min_separation_km,
        "connected_german_transmission_sites": site_count, "individual_registry_rows": len(rows),
        "german_operating_transmission_units": len(scope),
        "german_operating_transmission_mw": float(published_capacity.sum()) if not published_capacity.empty else None,
        "german_operating_transmission_units_with_mw": len(published_capacity),
        "coverage": scope.candidate_status.value_counts().to_dict(),
        "coverage_mw": {status: float(mw) if pd.notna(mw) else None for status, mw in capacity_by_status.items()},
        "coordinate_crosscheck": None,
    }
    if "jrc" in entries and "jrc" not in late:
        jrc = _read_jrc(read_verified_snapshot(entries["jrc"]))
        rows = rows.merge(jrc, on="unique_unit_eic", how="left", validate="many_to_one")
        paired = in_country & in_service & coords & _located(rows.jrc_longitude, rows.jrc_latitude)
        left = _unit_vectors(rows.loc[paired, ["longitude", "latitude"]].to_numpy(dtype=float))
        right = _unit_vectors(rows.loc[paired, ["jrc_longitude", "jrc_latitude"]].to_numpy(dtype=float))
        separation = _kilometers(np.linalg.norm(left - right, axis=1))
        rows.loc[paired, "smard_jrc_coordinate_distance_km"] = separation
        alternative = rows.assign(longitude=rows.jrc_longitude, latitude=rows.jrc_latitude)
        jrc_sites, _ = _screen_sites(grid, alternative, paired & candidates, max_km, min_separation_km)
        both_pass = jrc_sites.candidate_status.eq("single_bus_candidate") & rows.candidate_status.reindex(
            jrc_sites.index,
        ).eq("single_bus_candidate")
        same_bus = jrc_sites.candidate_bus_ids.eq(rows.candidate_bus_ids.reindex(jrc_sites.index))
        rows.loc[jrc_sites.index, "jrc_candidate_bus_ids"] = jrc_sites.candidate_bus_ids
        rows.loc[jrc_sites.index, "jrc_candidate_status"] = jrc_sites.candidate_status
        report["coordinate_crosscheck"] = {
            "exact_unique_unit_eic_pairs": len(separation),
            "median_km": float(np.median(separation)) if len(separation) else None,
            "pairs_within_5_km": int((separation <= 5).sum()),
            "pairs_over_10_km": int((separation > 10).sum()),
            "transmission_units_tested_with_both_coordinate_sources": len(jrc_sites),
            "both_coordinates_yield_single_bus_candidate": int(both_pass.sum()),
            "same_single_bus_candidate": int((both_pass & same_bus).sum()),
        }

    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        csv_path, manifest_path = (Path(temp) / name for name in files)
        rows.to_csv(csv_path, index=False)
        report["output_sha256"] = _sha256(csv_path)
        if "mastr" in entries:
            connection_path = Path(temp) / connection_file
            connections = (
                _read_mastr_connections(entries["mastr"], set(scope.mastr_id))
                if "mastr" not in late else pd.DataFrame(columns=["mastr_id", *CONNECTION_FIELDS.values()])
            )
            points_by_unit = connections.groupby("mastr_id").connection_point_id.nunique()
            capacities = scope.set_index("mastr_id").net_capacity_mw.reindex(points_by_unit.index)
            connections.to_csv(connection_path, index=False)
            report["mastr_connection_coverage"] = {
                "source_eligible": "mastr" not in late,
                "units_with_registered_points": len(points_by_unit),
                "units_with_multiple_points": int(points_by_unit.gt(1).sum()),
                "units_with_nonplanned_points": int(connections.loc[~connections.planned.astype(bool), "mastr_id"].nunique()),
                "published_net_capacity_mw": float(capacities.sum()) if capacities.notna().any() else None,
                "output_sha256": _sha256(connection_path),
            }
        manifest_path.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        csv_path.replace(output / csv_path.name)
        if "mastr" in entries:
            connection_path.replace(output / connection_file)
        manifest_path.replace(output / manifest_path.name)
    return report
