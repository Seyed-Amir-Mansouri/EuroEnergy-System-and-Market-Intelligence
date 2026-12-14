"""Join the NVE hydro inventory to NO1–NO5, planning nodes and candidate grid sites."""

import hashlib
from io import BytesIO
from itertools import permutations
import json
from zipfile import ZipFile

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.sources import PRICE_ZONES, _sha256
from euroenergy.tyndp_reference import YEARS, _corridors, _nodes

ZONES = PRICE_ZONES["NO"]
PEERS = {"SE1": "SE01", "SE2": "SE02", "SE3": "SE03", "DE-LU": "DE00", "DK1": "DKW1",
         "GB": "UK00", "NL": "NL00", "FI": "FI00"}
STATION_API = "https://kart.nve.no/enterprise/rest/services/Vannkraft1/MapServer/0"
WORKBOOK = "https://www.nve.no/media/19113/nettside_2025.zip"
MODEL_HASH = "b1966dd7b7dd22b26a402ee42636b4ede123ead98e9dedff3fc9327e1115fbd5"
MAURANGER = "relation/7805329-300"
STATION_DOCUMENT = ("https://www.statnett.no/contentassets/0b93953a778f438e946bb4c5e0513a03/"
                    "melding---420-kv-blafalli-mauranger-samnanger-.pdf")
DOCUMENT_HASH = "2c1e321392c61af11179cd6e5ee4bf262eb2b308765063cf8274414b26e4693c"
OSM_ELEMENTS = "c6f5c9dd0b5f636ba8cac960b84c08d2d9f0963e1b2aa4fb36e884f885f70829"
STATION_FEATURES = "37b9d6f2a536eabe09be3fad0dcae544c775acb317147b9c43eda9acc40b11b8"
PLANNING_ARCHIVES = {
    "Nodes.zip": "7559f40fe67c69597cacd05267fc1c9c74f3f351d912ef08e141081723ab61cc",
    "Line-data.zip": "44914c34ca51e7ff59a5922d2959c0d8ae91f5d0f701fe14850bd50f7118f873",
}


def _fingerprint(records):
    # Ignore server names and formatting in the response envelope.
    return hashlib.sha256(json.dumps(records, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _graph_mapping(spec, nodes, corridors):
    """Infer a unique correspondence from all internal and onshore cross-border pairs."""
    if len(nodes) != len(ZONES) or set(spec["zones"]) != set(ZONES):
        raise ValueError("Planning graph needs five distinct Norwegian areas")
    physical = {frozenset((a, b)) for a, b in corridors if a in nodes or b in nodes}
    matches = []
    for order in permutations(sorted(nodes)):
        mapping = dict(zip(ZONES, order, strict=True))
        converted = {frozenset((mapping[a], mapping[b] if b in mapping else PEERS[b]))
                     for a, b in spec["borders"] + spec["fixed_external"]}
        if converted == physical:
            matches.append(mapping)
    if len(matches) != 1:
        raise ValueError("Planning and bidding-zone graphs need exactly one consistent assignment")
    return matches[0]


def planning_map(raw, spec):
    files = [raw / "tyndp-2026" / name for name in PLANNING_ARCHIVES]
    if any(_sha256(p) != PLANNING_ARCHIVES[p.name] for p in files):
        raise ValueError("Planning inputs differ from the March study reference")
    nodes = _nodes(files[0])
    onshore = {n for n, kind in nodes.items() if kind == "onshore"}
    domestic = {n for n in onshore if n.startswith("NO")}
    mappings = {}
    for year in YEARS:
        borders = _corridors(files[1], year)
        pairs = [(a, b) for a, b in zip(borders.origin, borders.destination, strict=True)
                 if a in onshore and b in onshore]
        mappings[str(year)] = _graph_mapping(spec, domestic, pairs)
    if any(entry != mappings["2030"] for entry in mappings.values()):
        raise ValueError("Norwegian planning correspondence changed across reference years")
    return mappings["2030"], {
        "basis": "Inferred from onshore TYNDP connectivity, excluding offshore nodes. No capacity transfer.",
        "by_reference_year": mappings, "remote_assumptions": PEERS, "sha256": {p.name: _sha256(p) for p in files},
    }


def _unit_sphere(xy):
    xy = np.asarray(xy, dtype=float)
    if (xy.ndim != 2 or xy.shape[1] != 2 or not np.isfinite(xy).all()
            or np.any((xy < [3, 57]) | (xy > [33, 72]))):
        raise ValueError("Expected finite mainland Norwegian longitude and latitude")
    lon, lat = np.radians(xy).T
    return np.column_stack((np.cos(lat)*np.cos(lon), np.cos(lat)*np.sin(lon), np.sin(lat)))


def nearest_sites(sites, points):
    """Report geographic candidates, never a proof of connection or voltage."""
    if sites.empty or not sites.index.is_unique:
        raise ValueError("Need distinct candidate AC sites")
    tree = cKDTree(_unit_sphere(sites[["x", "y"]]))
    distance, index = tree.query(_unit_sphere(points), k=2)
    km = 12742.0176 * np.arcsin(np.clip(distance[:, 0]/2, 0, 1))
    tied = np.isclose(distance[:, 0], distance[:, 1], atol=1e-12, rtol=0)
    candidate = sites.index.to_numpy(dtype=object)[index[:, 0]]
    candidate[tied] = None
    return candidate, km


def _registry(folder):
    receipt = json.loads((folder / "source-receipt.json").read_bytes())
    if (receipt["layer"] != STATION_API or receipt["crs"] != "EPSG:4326"
            or pd.Timestamp(receipt["retrieved_utc"]).tzinfo is None):
        raise ValueError("Unrecognised NVE station snapshot")

    def checked(record):
        path = folder / record["file"]
        if (record["http_status"] != 200 or not record["url"].startswith(STATION_API + "/query?")
                or path.parent != folder or _sha256(path) != record["sha256"]):
            raise ValueError("NVE station response failed verification")
        return json.loads(path.read_bytes())

    identifiers = sorted(checked(receipt["enumeration"])["objectIds"])
    if sorted(checked(receipt["enumeration_recheck"])["objectIds"]) != identifiers:
        raise ValueError("Station inventory changed during acquisition")
    rows, features = [], []
    for batch in receipt["batches"]:
        source = checked(batch)
        features.extend(source["features"])
        if source["spatialReference"]["wkid"] != 4326 or len(source["features"]) != batch["records"]:
            raise ValueError("Expected a complete NVE station batch in EPSG:4326")
        for feature in source["features"]:
            a = feature["attributes"]
            xy = feature.get("geometry") or {}
            rows.append(dict(plant_id=a["vannkraftverknr"], station_object_id=a["objectid"],
                             station_name=a["vannkraftverknavn"], registry_status=a["status"],
                             commissioning_year=a["idriftsattaar"], x=xy.get("x"), y=xy.get("y")))
    frame = pd.DataFrame(rows)
    if (_fingerprint(features) != STATION_FEATURES or not frame.station_object_id.is_unique
            or sorted(frame.station_object_id) != identifiers
            or receipt["records"] != len(frame)):
        raise ValueError("Station points disagree with the NVE object inventory")
    return frame, {"url": STATION_API, "receipt_sha256": _sha256(folder / "source-receipt.json"),
                   "retrieved_utc": receipt["retrieved_utc"], "objects": len(frame)}


def _inventory(root):
    path = root / "nettside_2025.zip"
    proof = json.loads((root / "source-receipt.json").read_bytes())
    if (proof["url"] != WORKBOOK or proof["http_status"] != 200 or proof["sha256"] != MODEL_HASH
            or pd.Timestamp(proof["retrieved_utc"]).tzinfo is None
            or _sha256(path) != MODEL_HASH):
        raise ValueError("Unverified end-2024 NVE crosswalk")
    with ZipFile(path) as archive:
        links = pd.read_excel(BytesIO(archive.read(
            "nettside_2025/koblingstabell_vannkraftmodell_vannkraftdatabasen_2024-12-20.xlsx")))
        model = pd.read_excel(BytesIO(archive.read("nettside_2025/Modell_excel-format/moduldata.xlsx")))
    data = links.rename(columns={
        "VannKVnr": "plant_id", "VannKVnavn": "plant_name", "modulnr": "module_id",
        "maksimal kraftverksytelse vannkraftdatabase (MW)": "signed_mw",
    })[["plant_id", "plant_name", "module_id", "signed_mw"]].copy()
    data["zone"] = "NO" + links["prisområde"].astype(str)
    if (len(data) != 1820 or data.plant_id.isna().any() or not data.plant_id.is_unique
            or not data.plant_id.gt(0).all() or not np.isfinite(data.signed_mw).all()
            or not data.zone.isin(ZONES).all() or data.module_id.dropna().duplicated().any()):
        raise ValueError("Unexpected NVE hydro inventory")
    data["module_id"] = data.module_id.astype("Int64")
    data["module_zone"] = data.module_id.map(model.set_index("modnr", verify_integrity=True).elspot)
    if (data.module_zone.notna() & data.module_zone.ne(data.zone)).any():
        raise ValueError("NVE plant and module zones disagree")
    data["capacity_mw"] = data.signed_mw.clip(lower=0)
    data["bidding_zone_eic"] = data.zone.map(BIDDING_ZONE_EIC)
    return data


def _station_proof(folder, sites, terminals):
    path = folder / "statnett-mauranger-station.pdf"
    osm = folder / "osm-mauranger-grid-relation-7805329.json"
    receipt = json.loads(path.with_suffix(".pdf.receipt.json").read_bytes())
    elements = json.loads(osm.read_bytes())["elements"]
    if (receipt["url"] != STATION_DOCUMENT or receipt["effective_url"] != STATION_DOCUMENT
            or receipt["status"] != 200 or receipt["sha256"] != DOCUMENT_HASH
            or pd.Timestamp(receipt["retrieved_utc"]).tzinfo is None or _sha256(path) != DOCUMENT_HASH
            or _fingerprint(elements) != OSM_ELEMENTS or terminals.get(MAURANGER) != "NO5"):
        raise ValueError("Unverified Mauranger connection or endpoint")
    obj, = elements
    if (obj["id"] != 7805329 or obj["tags"]["name"] != "Mauranger trafostasjon"
            or obj["tags"]["operator"] != "Statnett" or "300000" not in obj["tags"]["voltage"].split(";")
            or sites.at[MAURANGER, "area"] != "NO5" or sites.at[MAURANGER, "voltage"] != 300):
        raise ValueError("Wrong substation, voltage or market area for the Mauranger proxy")
    return {"operator_document": STATION_DOCUMENT, "section": "5.3.1", "sha256": DOCUMENT_HASH,
            "osm_relation": obj["id"], "osm_sha256": _sha256(osm), "retrieved_utc": receipt["retrieved_utc"],
            "scope": "Operator-confirmed station connection. The modelled 300 kV injection is inferred."}


def _candidate_links(data, points, sites, radius_km):
    if not np.isfinite(radius_km) or radius_km <= 0:
        raise ValueError("Expected a positive finite candidate distance")
    counts = points.groupby("plant_id").size()
    unique = points.loc[~points.plant_id.duplicated(keep=False)]
    data = data.merge(unique, on="plant_id", how="left", validate="one_to_one")
    data["point_matches"] = data.plant_id.map(counts).fillna(0).astype(int)
    data["station_object_id"] = data.station_object_id.astype("Int64")
    data["commissioning_year"] = data.commissioning_year.astype("Int64")
    data["station_link"] = "unresolved"
    data["bus_basis"] = "unresolved"
    data["bus_id"] = pd.Series(pd.NA, index=data.index, dtype="string")
    data["nearest_bus"] = pd.Series(pd.NA, index=data.index, dtype="string")
    data["nearest_km"] = np.nan
    eligible = (data.registry_status.eq("D") & data.commissioning_year.between(1800, 2024)
                & data.x.notna() & data.y.notna()).fillna(False)
    data.loc[eligible, "station_link"] = "registry_linked"
    candidate, distance = nearest_sites(sites, data.loc[eligible, ["x", "y"]])
    data.loc[eligible, "nearest_bus"] = candidate
    data.loc[eligible, "nearest_km"] = distance
    data["nearest_zone"] = data.nearest_bus.map(sites.area)
    valid = (eligible & data.nearest_km.le(radius_km) & data.nearest_zone.eq(data.zone) & data.capacity_mw.gt(0))
    data.loc[valid, "bus_id"] = data.loc[valid, "nearest_bus"]
    data.loc[valid, "bus_basis"] = "geographic_candidate"
    return data


def hydro_inventory(raw, sites, terminals, planning, radius_km):
    root = raw / "nve/nordic-hydropower-model"
    geometry = root / "plant-geometry"
    points, metadata = _registry(geometry)
    proof = _station_proof(geometry, sites, terminals)
    data = _candidate_links(_inventory(root), points, sites, radius_km)
    confirmed = data.plant_id.eq(266) & data.plant_name.eq("Mauranger") & data.zone.eq("NO5")
    if confirmed.sum() != 1 or data.loc[confirmed, "station_name"].iloc[0] != "Mauranger":
        raise ValueError("The station identity for NVE 266 is unresolved")
    data.loc[confirmed, "station_link"] = "operator_confirmed"
    data.loc[confirmed, "bus_basis"] = "inferred_station_voltage"
    data.loc[confirmed, "bus_id"] = MAURANGER
    data["model_voltage_kv"] = data.bus_id.map(sites.voltage)
    data["planning_node"] = data.zone.map(planning)
    data["registry_basis"] = "NVE end-2024 plant inventory carried forward for March 2026 sensitivity"
    data["bus_operator_confirmed"] = False

    def totals(rows):
        return {"records": len(rows), "positive_mw": float(rows.capacity_mw.sum()),
                "positive_plants": int(rows.capacity_mw.gt(0).sum())}

    return data, {
        "station_snapshot": metadata, "station_evidence": proof, "workbook_sha256": MODEL_HASH, "workbook": WORKBOOK,
        "workbook_retrieved_utc": json.loads((root / "source-receipt.json").read_bytes())["retrieved_utc"],
        "scope": "End-2024 inventory capacity. Dispatch and outages at individual plants remain unknown.",
        "inventory": totals(data), "non_generation_signed_mw": float(data.loc[data.signed_mw.lt(0), "signed_mw"].sum()),
        "module_zone_matches": int(data.module_zone.notna().sum()),
        "station_links": {k: totals(rows) for k, rows in data.groupby("station_link")},
        "bus_assignment": {k: totals(rows) for k, rows in data.groupby("bus_basis")},
        "station_points_ambiguous": int(data.point_matches.gt(1).sum()),
        "station_points_missing": int(data.point_matches.eq(0).sum()),
        "later_commissioning": int(data.commissioning_year.gt(2024).sum()),
        "nearest_bus_zone_conflicts": int((data.nearest_zone.notna() & data.nearest_zone.ne(data.zone)).sum()),
        "max_candidate_km": radius_km,
    }
