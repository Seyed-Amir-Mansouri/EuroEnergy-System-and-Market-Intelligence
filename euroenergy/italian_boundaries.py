"""Verify Istat evidence and locate Italian AC substations in both January boundary products."""

import csv
from io import BytesIO, StringIO
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from euroenergy.italian_location_sources import ROOT, SOURCES, TERMS
from euroenergy.italian_replay import CORSICA, MESSINA
from euroenergy.nordic_replay import REFERENCE
from euroenergy.physical_registry import BUSES, checked
from euroenergy.planning_windows import INDEX, INDEX_SHA
from euroenergy.routing_inventory import verified
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256


RECEIPT = "45d76b217bebf4dc681903adbb9b3c666e67c5d6952dd5dcb769c0760df05995"
SUMMARY = "996d83c5d29e5fddce8408a62e0a687ff9dd21ff934df93da5792bb5c842dd8d"
FOLDER = ROOT/"capture-01"
GRID = "a409bece539c38f75e1dbbf4822105759b9ab3e8f434c1aa62e10f4bfa682d64"


def evidence(folder):
    receipt = folder/"receipt.json"
    if _sha256(receipt) != RECEIPT:
        raise ValueError("Different Istat evidence")
    info = json.loads(receipt.read_bytes())
    if (info["forecast_eligible"] is not False or info["terms"] != TERMS or info["licence"] != "CC-BY-4.0"
            or set(info["files"]) != set(SOURCES)):
        raise ValueError("Wrong Istat scope or usage")
    for name, row in info["files"].items():
        if ("issue" in row or row["status"] != 200 or row["url"] != SOURCES[name]
                or _sha256(folder/name) != row["sha256"] or (folder/name).stat().st_size != row["bytes"]):
            raise ValueError(f"Different administrative source {name}")
    return info


def codebook(folder):
    import openpyxl

    book = openpyxl.load_workbook(folder/"municipalities.xlsx", read_only=True)
    try:
        table = book.active
        rows = iter(table.values)
        header = next(rows)
        if (table.title != "CODICI al 21_02_2026" or header[0] != "Codice Regione"
                or header[4] != "Codice Comune formato alfanumerico"):
            raise ValueError("Unexpected February code list")
        codes = [row[0].zfill(3)+row[4] for row in rows]
    finally:
        book.close()
    with ZipFile(folder/"sardinia.zip") as archive:
        file, = [name for name in archive.namelist() if name.endswith(".csv")]
        rows = csv.reader(StringIO(archive.read(file).decode("cp1252")), delimiter=";")
        title, header = next(rows), next(rows)
        if "gennaio 2026" not in title[0] or header[2:5] != ["Codice Comune", "Denominazione Comune", "Codice Comune precedente"]:
            raise ValueError("Unexpected Sardinian code correspondence")
        pairs = [("020"+r[4], "020"+r[2]) for r in rows]
    current, old = set(codes), dict(pairs)
    if (len(current) != len(codes) or len(current) != 7894 or any(len(c) != 9 or not c.isdigit() for c in current)
            or len(pairs) != 377 or len(old) != 377 or len(set(old.values())) != 377
            or set(old.values()) != {c for c in current if c.startswith("020")} or current.intersection(old)):
        raise ValueError("Ambiguous, missing or overlapping municipality identifiers")
    return current, old


def substations():
    summary = REFERENCE/"joint"/"summary.json"
    if _sha256(summary) != SUMMARY:
        raise ValueError("Different March joint replay")
    it, = [r for r in json.loads(summary.read_bytes())["additional_zonal_reconstructions"]
           if r["registry"]["country"] == "IT"]
    assignments = it["assignment_by_bus"]
    windows = verified(INDEX, INDEX_SHA)["windows"]
    if len(assignments) != 592 or any(
            row["countries"]["IT"]["bus_assignments_sha256"] != digest(assignments) for row in windows.values()):
        raise ValueError("Unverified Italian bus partition")
    solved = checked(REFERENCE/"joint"/"grid_redispatch.csv", BUSES, index_col="bus_id")
    if not solved.index.is_unique or solved.loc[list(assignments), "area"].to_dict() != assignments:
        raise ValueError("Unmatched Italian replay buses")
    buses = checked(Path("data/grid/buses.csv"), GRID, dtype={"bus_id": str}).set_index("bus_id", verify_integrity=True)
    selected = buses.loc[sorted(assignments)].copy()
    if (not selected.country.eq("IT").all() or not selected.dc.isin(["t", "f"]).all()
            or not selected.under_construction.eq("f").all() or not selected.symbol.eq("Substation").all()
            or not np.isfinite(selected[["x", "y", "voltage"]]).all().all()):
        raise ValueError("Unmatched Italian grid records")
    selected["zone"] = selected.index.map(assignments)
    return selected[selected.dc.eq("f") & ~selected.index.isin([MESSINA, CORSICA])]


def membership(path, buses, needed):
    """Test strict interiors in the supplied UTM projection, without snapping or geometry repair."""
    from pyproj import CRS, Transformer
    import shapefile
    import shapely
    from shapely.geometry import shape

    found, invalid, seen = {}, set(), set()
    with ZipFile(path) as archive:
        file, = [name for name in archive.namelist() if name.startswith("Com") and name.endswith(".dbf")]
        prefix = file[:-3]
        crs = CRS.from_wkt(archive.read(prefix+"prj").decode("ascii"))
        if crs.to_epsg() != 32632:
            raise ValueError("Unexpected boundary projection")
        x, y = Transformer.from_crs(4326, crs, always_xy=True).transform(buses.x.to_numpy(), buses.y.to_numpy(),
                                                                        errcheck=True)
        parts = {kind: BytesIO(archive.read(prefix+kind)) for kind in ("dbf", "shx", "shp")}
    with shapefile.Reader(encoding="utf-8", **parts) as reader:
        for i, record in enumerate(reader.iterRecords()):
            key = f"{record.COD_REG:03d}"+record.PRO_COM_T
            if key in seen or int(record.PRO_COM_T) != record.PRO_COM:
                raise ValueError("Ambiguous boundary code")
            seen.add(key)
            if key not in needed:
                continue
            polygon = shape(reader.shape(i).__geo_interface__)
            if polygon.is_empty or not polygon.is_valid or polygon.geom_type not in {"Polygon", "MultiPolygon"}:
                invalid.add(key)
                continue
            shapely.prepare(polygon)
            found[key] = sorted(buses.index[shapely.contains_xy(polygon, x, y)])
    if len(seen) != 7896:
        raise ValueError("Unexpected January municipality count")
    return found, sorted(invalid)
