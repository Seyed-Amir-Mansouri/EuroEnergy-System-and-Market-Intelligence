"""Audit one candidate missing circuit while leaving the reference grid and its bus weights intact."""

import html
import json
from pathlib import Path
import re

import numpy as np
import pandas as pd

from euroenergy.balkan_grid_sources import CHECKSUMS, urls
from euroenergy.grid import Grid, bus_weights
from euroenergy.sources import _sha256


ARCHIVE = Path("data/raw/balkan-network-2026/osm-v0.7-01")
RECEIPT = "ee3905456e38518082735474f212ed06c40e88e6f165add13d021f2503f73b1f"
NEW = "merged_way/1024246754-400+2"
EXISTING = "merged_way/252077755-400+2"
SEGMENT = "way/1330765242-400"
INLAND = "way/252078731-400"
BULGARIA = "way/1287693974-400"
JUNCTION = "virtual_way/1024249021:0-400"
GREECE = "way/141220249-400"
MATCH = {BULGARIA: BULGARIA, JUNCTION: "GR3-400", GREECE: "GR4-400"}


def verify(folder):
    receipt = folder / "source-receipt.json"
    manifest = json.loads(receipt.read_bytes())
    if _sha256(receipt) != RECEIPT or set(manifest["files"]) != set(urls()):
        raise ValueError("Unrecognized alternative network or operator sources")
    for name, row in manifest["files"].items():
        if (row["status"] != 200 or row["url"] != urls()[name] or _sha256(folder/name) != row["sha256"]
                or (folder/name).stat().st_size != row["bytes"] or "issue" in row):
            raise ValueError(f"Unverified topology source {name}")
    for name, phrases in (("project.html", ("single circuit 400kV", "2000MVA", "Maritsa East 1")),
                          ("energized.html", ("June 30th", "151 km", "Nea Santa", "Maritsa East"))):
        body = (folder/name).read_text(encoding="utf-8")
        text = " ".join(html.unescape(re.sub(r"<[^>]*>", " ", body)).split())
        if not all(p in text for p in phrases):
            raise ValueError("Unexpected operator project or commissioning text")
    return manifest


def crossings(lines, buses):
    a, b = lines.bus0.map(buses.country), lines.bus1.map(buses.country)
    mask = (a.eq("BG") & b.eq("GR")) | (a.eq("GR") & b.eq("BG"))
    return set(lines.index[mask])


def distance(new, old):
    lat1, lat2 = np.radians([new.y, old.y])
    dlon = np.radians(new.x-old.x)
    h = np.sin((lat1-lat2)/2)**2 + np.cos(lat1)*np.cos(lat2)*np.sin(dlon/2)**2
    return float(12742*np.arcsin(np.sqrt(h)))


def link(grid, buses, lines):
    if (crossings(lines, buses) != {EXISTING, NEW} or crossings(grid.branches, grid.buses) != {EXISTING}
            or NEW in grid.branches.index or len(set(MATCH.values())) != len(MATCH)):
        raise ValueError("Unexpected cross-border branch inventory")
    for name, (left, right) in {NEW: (JUNCTION, BULGARIA), SEGMENT: (GREECE, JUNCTION)}.items():
        src = lines.loc[name]
        if (src.bus0 != left or src.bus1 != right or src.under_construction != "f" or src.voltage != 400
                or src.circuits != 1 or not np.isfinite([src.s_nom, src.x, src.length]).all()
                or min(src.s_nom, src.x, src.length) <= 0):
            raise ValueError("Unsupported circuit or direction in the alternative network")
    if (set(lines.index[lines.bus0.eq(JUNCTION) | lines.bus1.eq(JUNCTION)]) != {SEGMENT, NEW}
            or set(grid.branches.index[grid.branches.bus0.eq(MATCH[JUNCTION]) |
                                      grid.branches.bus1.eq(MATCH[JUNCTION])]) != {SEGMENT}):
        raise ValueError("Different Greek junction connections")
    for name, source in ((SEGMENT, GREECE), (SEGMENT, JUNCTION), (INLAND, GREECE)):
        a, b = lines.loc[name], grid.branches.loc[name]
        if (source not in {a.bus0, a.bus1} or MATCH[source] not in {b.bus0, b.bus1} or b.kind != "lines"):
            raise ValueError("Shared Greek line endpoint changed")
    mappings = {}
    for source, target in MATCH.items():
        a, b = buses.loc[source], grid.buses.loc[target]
        country = "BG" if source == BULGARIA else "GR"
        gap = distance(a, b)
        if (a.country != country or b.country != country or b.area != country or not b.is_ac
                or a.dc != "f" or a.under_construction != "f" or a.voltage != 400 or b.voltage != 400
                or not np.isfinite(gap) or gap > 3.):
            raise ValueError("Invalid spatial, voltage or national endpoint match")
        mappings[source] = {"reference": target, "km": gap,
                            "basis": "same_OSM_identifier" if source == target else "geographic_candidate",
                            "operator_confirmed": False}
    return mappings


def extend(grid, folder=ARCHIVE):
    manifest = verify(folder)
    tables = {k: pd.read_csv(folder/k, quotechar="'", index_col=0) for k in CHECKSUMS}
    for name, table in tables.items():
        if not table.index.is_unique:
            raise ValueError(f"Duplicate identifiers in {name}")
        if name not in ("buses.csv", "lines.csv") and (table.bus0.eq(JUNCTION) | table.bus1.eq(JUNCTION)).any():
            raise ValueError("Additional connections at virtual border bus")
    lines = tables["lines.csv"]
    mappings = link(grid, tables["buses.csv"], lines)
    circuit = lines.loc[NEW]
    branches = grid.branches.copy()
    branches.loc[NEW] = {"bus0": MATCH[JUNCTION], "bus1": BULGARIA, "kind": "lines",
                         "rating_mw": circuit.s_nom, "susceptance_mw": circuit.voltage**2/circuit.x}
    extended = Grid(grid.buses.copy(), branches, grid.excluded.copy())
    if (not bus_weights(grid).equals(bus_weights(extended))
            or not grid.branches.equals(branches.iloc[:-1]) or branches.loc[NEW].isna().any()):
        raise ValueError("Candidate extension altered original branches or input allocation")
    return extended, {
        "source_receipt_sha256": RECEIPT, "source": manifest, "branch": NEW, "segment": SEGMENT,
        "endpoint_matches": mappings, "country_cut": "GR to BG", "operator_rating_verified": False,
        "network_rating_mw_proxy": float(circuit.s_nom), "reactance_ohm": float(circuit.x),
        "crossing_length_km": float(circuit.length/1000),
        "network_two_segment_length_km": float((circuit.length+lines.loc[SEGMENT].length)/1000),
        "retained_segment_reactance_ohm": 400**2/grid.branches.loc[SEGMENT].susceptance_mw,
        "alternative_segment_reactance_ohm": float(lines.loc[SEGMENT].x),
        "reference_branches": len(grid.branches), "alternative_branches": len(extended.branches),
    }
