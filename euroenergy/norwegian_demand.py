"""Spatial weights from SSB population grids and Elhub hourly municipality consumption."""

import json
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.grid_zones import _load_polygon
from euroenergy.norwegian_assets import ZONES, nearest_sites
from euroenergy.sources import _sha256

BASE = "https://nedlasting.geonorge.no/geonorge/"
MUNICIPAL = "Basisdata_0000_Norge_4258_Kommuner2026_GeoJSON.zip"
POPULATION = "Befolkning_0000_Norge_4258_BefolkningsstatistikkRutenett1km2025_GML.zip"
GEOGRAPHY = {
    MUNICIPAL: (BASE + "Basisdata/Kommuner2026/GeoJSON/" + MUNICIPAL,
                "9e5f311fa17f5c2d7df4f5b97f7f2d930486af0818649565f02684c933480d0e"),
    POPULATION: (BASE + "Befolkning/BefolkningsstatistikkRutenett1km2025/GML/" + POPULATION,
                 "a6094dc68f2a9601a31fabee32903e2b7a46e6066237a9150d6348cb5942dc4f"),
}
PRODUCT = "consumption_per_group_municipality_hour"
METER_HASH = "a41cad10c8f297e60d9b06b1fd6bb4c043f9097c35ad601289bfd26e6a69a0cf"
GROUPS = ["Business", "Industry", "Private"]


def _verified_geo(folder, name):
    url, digest = GEOGRAPHY[name]
    receipt = json.loads((folder / (name + ".receipt.json")).read_bytes())
    if (receipt["url"] != url or receipt["effective_url"] != url or receipt["status"] != 200
            or receipt["sha256"] != digest or _sha256(folder / name) != digest
            or pd.Timestamp(receipt["retrieved_utc"]).tzinfo is None):
        raise ValueError(f"Unverified Norwegian geography archive {name}")
    return receipt


def _municipalities(path, start, end):
    from shapely import make_valid
    from shapely.geometry import shape

    with ZipFile(path) as archive:
        member, = archive.namelist()
        source = json.loads(archive.read(member))
    if source["crs"]["properties"]["name"] != "EPSG:4258":
        raise ValueError("Expected Kartverket ETRS89 geographic coordinates")
    municipalities, repairs = {}, {}
    for feature in source["features"]:
        fields = feature["properties"]
        if fields["objtype"] != "Kommune":
            continue
        key = fields["kommunenummer"]
        begins = pd.Timestamp(fields["gyldigFra"], tz="Europe/Oslo")
        last = fields["gyldigTil"]
        if (key in municipalities or begins > start or (last and pd.Timestamp(last, tz="Europe/Oslo") < end)
                or pd.Timestamp(fields["datauttaksdato"]) > start):
            raise ValueError(f"Municipality {key} has overlapping or out-of-period evidence")
        geometry = shape(feature["geometry"])
        if geometry.is_empty or geometry.geom_type not in ("Polygon", "MultiPolygon"):
            raise ValueError(f"Missing municipality polygon for {key}")
        if not geometry.is_valid:
            repaired = make_valid(geometry)
            if repaired.is_empty or not repaired.is_valid or repaired.geom_type not in ("Polygon", "MultiPolygon"):
                raise ValueError(f"Invalid municipality polygon for {key}")
            change = abs(repaired.area / geometry.area - 1)
            if change > 1e-9:
                raise ValueError(f"Geometry repair materially changes area for {key}")
            repairs[key] = {"relative_area_change": change}
            geometry = repaired
        municipalities[key] = geometry
    if len(municipalities) != 357:
        raise ValueError("Incomplete 2026 mainland municipality inventory")
    return municipalities, repairs


def _cells(path):
    ids, points, people = set(), [], []
    with ZipFile(path) as archive:
        member, = archive.namelist()
        with archive.open(member) as stream:
            for _, item in ET.iterparse(stream):
                if not item.tag.endswith("}featureMember"):
                    continue
                obj = item[0]
                if obj.tag.endswith("}BefolkningPåRuter1km"):
                    key = obj.findtext("{*}ssbid1000M")
                    number = int(obj.findtext("{*}popTot"))
                    shape = obj.find(".//{*}Surface")
                    if (not key or key in ids or number < 1 or obj.findtext("{*}statistikkÅr") != "2025"
                            or obj.findtext(".//{*}versjonId") != "20250101"
                            or shape.get("srsName") != "urn:ogc:def:crs:EPSG::4258"):
                        raise ValueError("Invalid or repeated SSB population cell")
                    ring = np.fromstring(shape.findtext(".//{*}posList"), sep=" ").reshape(-1, 2)
                    if len(ring) != 5 or not np.array_equal(ring[0], ring[-1]):
                        raise ValueError("Expected a closed SSB grid cell")
                    ids.add(key)
                    points.append(ring[:-1].mean(axis=0)[::-1])  # GML latitude, longitude
                    people.append(number)
                item.clear()
    if len(ids) != 55268 or sum(people) != 5585868:
        raise ValueError("SSB 2025 population totals changed")
    return pd.DataFrame(points, columns=["x", "y"]).assign(population=people)


def _interior(points, shapes):
    from shapely import STRtree, contains, prepare

    tree = STRtree(list(shapes.values()))
    positions, indices = tree.query(points)
    result = np.full(len(points), None, dtype=object)
    count = np.zeros(len(points), dtype=int)
    for i, (name, polygon) in enumerate(shapes.items()):
        selected = positions[indices == i]
        if len(selected):
            prepare(polygon)
            inside = selected[contains(polygon, points[selected])]
            count[inside] += 1
            result[inside] = name
    result[count != 1] = None
    return result


def _zones(raw, crosswalk):
    folder = raw / "pilot-market-geography/norway-march-2026"
    evidence = json.loads((Path(crosswalk) / "summary.json").read_bytes())["sources"]
    result = {}
    for zone in ZONES:
        source, = [r for r in evidence if r["area"] == zone]
        file = folder / f"NO_{zone[-1]}.geojson"
        if _sha256(file) != source["sha256"]:
            raise ValueError(f"Population mapping and replay use different {zone} polygons")
        result[zone] = _load_polygon(file, file.read_bytes(), None, None)
    return result


def _meter_rows(data, municipalities):
    calendar = pd.date_range("2026-03-01", "2026-04-01", inclusive="left", freq="h",
                             tz="Europe/Oslo").tz_convert("UTC")
    clock = {t.tz_convert("Europe/Oslo").isoformat(): t for t in calendar.union(calendar[-1:] + pd.Timedelta(hours=1))}
    start, end = [data[key].map(clock) for key in ("START_TIME", "END_TIME")]
    if start.isna().any() or end.isna().any():
        raise ValueError("Invalid Elhub Oslo time or offset")
    data = data.assign(code=data.MUNICIPALITY_NUMBER.astype("string").str.zfill(4), utc=start)
    if (set(data.code) != set(municipalities) | {"0000"} or set(data.CONSUMPTION_GROUP) != set(GROUPS)
            or not pd.DatetimeIndex(start.unique()).sort_values().equals(calendar)
            or not (end - start).eq(pd.Timedelta(hours=1)).all()
            or data.duplicated(["code", "utc", "CONSUMPTION_GROUP"]).any()
            or len(data) != len(calendar) * len(GROUPS) * (len(municipalities) + 1)
            or not np.isfinite(data[["VOLUME_KWH", "METERINGPOINT_COUNT"]]).all().all()
            or data.VOLUME_KWH.lt(0).any() or data.METERINGPOINT_COUNT.lt(0).any()):
        raise ValueError("Invalid Elhub geography, hours, consumption groups or values")
    return data


def _metered(folder, municipalities, timeline):
    receipt = json.loads((folder / "source-receipt.json").read_bytes())
    record, = [r for r in receipt["records"] if r["dataset"] == PRODUCT]
    filename = PRODUCT + "-all-en-2026-03-00.csv"
    url = f"https://data.elhub.no/download/{PRODUCT}/2026/{filename}"
    path = folder / filename
    if (record["file"] != filename or receipt["delivery_month"] != "2026-03"
            or pd.Timestamp(receipt["retrieved_utc"]).tzinfo is None
            or not any(r.get("url") == url and r.get("status") == 200 for r in record["attempts"])
            or record["sha256"] != METER_HASH or _sha256(path) != METER_HASH
            or path.stat().st_size != record["bytes"]):
        raise ValueError("Unverified Elhub municipal load archive")
    rows = _meter_rows(pd.read_csv(path, dtype={"MUNICIPALITY_NUMBER": "string"}), municipalities)
    rows = rows.loc[rows.utc.isin(timeline.floor("h").unique())].copy()
    rows["mwh"] = rows.VOLUME_KWH / 1000
    return rows, {"url": url, "license": receipt["license"], "sha256": record["sha256"],
                  "retrieved_utc": receipt["retrieved_utc"], "native_unit": "kWh", "native_minutes": 60}


def _population_weights(cells, sites):
    valid = cells.zone.notna() & cells.code.notna()
    cells["candidate"] = pd.Series(pd.NA, index=cells.index, dtype="string")
    cells["km"] = np.nan
    for zone, block in cells.loc[valid].groupby("zone"):
        candidate, distance = nearest_sites(sites.loc[sites.area.eq(zone)], block[["x", "y"]])
        cells.loc[block.index, "candidate"] = candidate
        cells.loc[block.index, "km"] = distance
    cells["share"] = cells.population / cells.groupby("code").population.transform("sum")
    weights = cells.dropna(subset=["candidate"]).groupby(["code", "candidate"]).share.sum().unstack(fill_value=0)
    if (weights.sum(axis=1) > 1 + 1e-10).any():
        raise ValueError("Population allocation created demand")
    return weights


def demand_profiles(raw, crosswalk, sites, timeline):
    from shapely import points

    geo = raw / "kartverket/march-2026"
    evidence = {name: _verified_geo(geo, name) for name in GEOGRAPHY}
    municipalities, repairs = _municipalities(geo / MUNICIPAL, timeline[0], timeline[-1]+pd.Timedelta(minutes=15))
    cells = _cells(geo / POPULATION)
    locations = points(cells[["x", "y"]].to_numpy())
    cells["code"] = _interior(locations, municipalities)
    cells["zone"] = _interior(locations, _zones(raw, crosswalk))
    weights = _population_weights(cells, sites)
    rows, elhub = _metered(raw / "elhub/march-2026", municipalities, timeline)
    total = rows.groupby(["utc", "code"]).mwh.sum().unstack()
    weights = weights.reindex(index=total.columns, columns=sites.index, fill_value=0)
    allocated = total @ weights
    industry = rows.loc[rows.CONSUMPTION_GROUP.eq("Industry")].pivot(index="utc", columns="code", values="mwh")
    nonindustrial = (total - industry[total.columns]) @ weights
    by_municipality = pd.DataFrame({
        "metered_mwh": total.sum(), "population": cells.groupby("code").population.sum().reindex(total.columns),
        "allocated_fraction": weights.sum(axis=1), "allocated_mwh": total.sum() * weights.sum(axis=1),
        "candidate_sites": weights.gt(0).sum(axis=1),
    })
    by_municipality.index.name = "municipality_code"
    report = {
        "geography": evidence, "municipal_consumption": elhub, "municipalities": len(municipalities),
        "municipality_geometry_repairs": repairs,
        "geocoded_municipalities": int(weights.sum(axis=1).gt(0).sum()),
        "native_hours": len(total), "population_year": 2025, "resident_cells": len(cells),
        "residents": int(cells.population.sum()), "residents_outside_municipality": int(
            cells.loc[cells.code.isna(), "population"].sum()),
        "residents_without_site": int(cells.loc[cells.candidate.isna(), "population"].sum()),
        "metered_mwh": float(total.sum().sum()), "unidentified_municipality_mwh": float(total["0000"].sum()),
        "allocated_proxy_mwh": float(allocated.sum().sum()), "allocated_industry_mwh": float(
            (allocated - nonindustrial).sum().sum()),
        "unallocated_mwh": float(total.sum().sum() - allocated.sum().sum()),
        "residents_by_max_km": {str(limit): int(cells.loc[cells.km.le(limit), "population"].sum())
                                for limit in (5, 10, 25, 50)},
        "interpretation": "Spatial sensitivity only. Resident counts proxy within-municipality distribution.",
    }
    return allocated, nonindustrial, by_municipality, report
