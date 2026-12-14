"""Compile effective planning phases using the historical registry and published network inputs."""

import argparse
from collections import defaultdict
import hashlib
from itertools import permutations
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.eraa_bridge import _transfers
from euroenergy.sources import _sha256
from euroenergy.tyndp_reference import _corridors, _nodes
from euroenergy.zonal_inputs import check_registry_portfolio, read_registry


HISTORICAL = {"NO": "norway", "SE": "sweden", "DK": "denmark", "IT": "italy"}
ANCHORS = (2026, 2028, 2030, 2035, 2040, 2050)
# External endpoints are assumptions for the graph comparison alone.
EXTERNAL = {"AT": "AT00", "CH": "CH00", "DE-LU": "DE00", "FI": "FI00", "FR": "FR00", "GB": "UK00",
            "GR": "GR00", "LT": "LT00", "ME": "ME00", "NL": "NL00", "PL": "PL00", "SI": "SI00"}
EXTRA = {"DKKF", "ITCO", "ITVI"}
SOURCES = {
    "eraa-bridge/NTCs.zip": "fbd6e8c227244b4223d3e2a2a0bd3596cf0ac18b8c402491bfeec7425b7f9659",
    "eraa-bridge/ERAA_2025_NTCs.zip": "86bb28b6e92588e1308a99a0ccc43e75290885573e05ac293964561f9916acac",
    "tyndp-2026/Nodes.zip": "7559f40fe67c69597cacd05267fc1c9c74f3f351d912ef08e141081723ab61cc",
    "tyndp-2026/Line-data.zip": "44914c34ca51e7ff59a5922d2959c0d8ae91f5d0f701fe14850bd50f7118f873",
}


def _adjacent(a, b, pairs):
    return tuple(sorted((a, b))) in pairs


def infer(spec, candidates, pairs):
    """Match domestic links and foreign endpoints without using prices, dispatch or any measured flows."""
    zones = spec["zones"]
    if len(candidates) != len(zones) or len(set(candidates)) != len(zones):
        raise ValueError(f"Different planning population for {spec['country']}")
    required = spec["borders"] + spec["fixed_external"]

    def present(mapping, a, b):
        source = mapping[a]
        if b in mapping:
            if {a, b} == {"IT-Centre-North", "IT-Sardinia"}:
                return _adjacent(source, "ITCO", pairs) and _adjacent(mapping[b], "ITCO", pairs)
            return _adjacent(source, mapping[b], pairs)
        if b in EXTERNAL:
            return _adjacent(source, EXTERNAL[b], pairs)
        return any(source in edge and any(node.startswith(b[:2]) for node in edge) for edge in pairs)

    matches = []
    for order in permutations(sorted(candidates)):
        mapping = dict(zip(zones, order, strict=True))
        if all(present(mapping, a, b) for a, b in required):
            matches.append(mapping)
    if len(matches) != 1:
        raise ValueError(f"{spec['country']} has {len(matches)} candidate planning assignments")
    return matches[0]


def routes_for(specs, pairs):
    mapping = {}
    endpoints = set().union(*pairs)
    for spec in specs:
        nodes = [n for n in endpoints if n.startswith(spec["country"]) and len(n) == 4 and n not in EXTRA]
        mapping.update(infer(spec, nodes, pairs))
    if len(mapping) != len(set(mapping.values())):
        raise ValueError("Planning identities must remain distinct")
    links = {}
    for spec in specs:
        for a, b in spec["borders"] + spec["fixed_external"]:
            x, y = sorted((a, b))
            first, last = (mapping.get(z, EXTERNAL.get(z)) for z in (x, y))
            path = [first, last]
            if {x, y} == {"IT-Centre-North", "IT-Sardinia"}:
                path.insert(1, "ITCO")
            if None in path or not all(_adjacent(i, j, pairs) for i, j in zip(path, path[1:])):
                raise ValueError(f"Unmatched planning endpoints for {a}--{b}")
            links[f"{x}--{y}"] = path
    return mapping, dict(sorted(links.items()))


def _era_limits(path, year):
    combined = defaultdict(float)
    for key, values in _transfers(path, year).items():
        _, a, b = key.split(":")
        combined[a, b] += values
    return {(a, b): (-combined[b, a], combined[a, b])
            for a, b in sorted({tuple(sorted(link)) for link in combined})}


def limit_digest(by_link):
    """Hash each ordered lower/upper profile. Ignore only zero placeholders in the union topology."""
    hashes = {}
    for (a, b), bounds in by_link.items():
        h = hashlib.sha256()
        active = False
        for direction in bounds:
            values = np.atleast_1d(np.asarray(direction, dtype="<f8"))
            if values.ndim != 1 or values.size == 0 or not np.isfinite(values).all():
                raise ValueError("Missing or non-finite directional limit")
            active |= bool(np.any(values))
            h.update(values.size.to_bytes(8, "little"))
            h.update(np.where(values == 0, 0., values).astype("<f8").tobytes())
        if active:
            hashes[a + "--" + b] = h.hexdigest()
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return digest, sorted(hashes)


def build(data):
    raw = data / "raw"
    sources = {}
    for name, digest in SOURCES.items():
        path = raw / name
        entries = json.loads((path.parent / "download-audit.json").read_bytes())
        [entry] = [row for row in entries if Path(row["file"]).name == path.name]
        if _sha256(path) != digest or entry["sha256"] != digest or entry["bytes"] != path.stat().st_size:
            raise ValueError(f"Different planning input {name}")
        sources[name] = {"url": entry["url"], "sha256": digest, "licence": "Review publisher terms",
                         "publication_history_verified": False}
    history, specs = {}, []
    for country, name in HISTORICAL.items():
        path = data / f"{name}-market-march-2026.json"
        spec, digest = read_registry(path)
        if country != spec["country"]:
            raise ValueError("Wrong historical registry country")
        specs.append(spec)
        history[country] = {k: spec[k] for k in ("control_area", "capacity_calculation_region", "coupling",
                                                "market_time_unit_minutes", "valid_from_utc", "valid_to_utc")}
        history[country].update(file=path.name, sha256=digest, bidding_zone_eic={
            z: BIDDING_ZONE_EIC[z] for z in spec["zones"]})
    check_registry_portfolio(specs, pd.Timestamp("2026-03-16T00:00Z"), pd.Timestamp("2026-03-30T00:00Z"))
    kinds = _nodes(raw / "tyndp-2026/Nodes.zip")
    nodes = set(kinds)
    # FR15 is an additional terminal of the FR15–ITCO link in the dispatch input.
    nodes.add("FR15")
    phases, common, paths, union = [], None, None, set()
    for year, stop in zip(ANCHORS, (*ANCHORS[1:], 2051), strict=True):
        if year < 2030:
            source = "eraa-bridge/NTCs.zip" if year == 2026 else "eraa-bridge/ERAA_2025_NTCs.zip"
            limits = _era_limits(raw / source, year)
            omitted = []
        else:
            source = "tyndp-2026/Line-data.zip"
            edges = _corridors(raw / source, year)
            limits, omitted = {}, []
            for row in edges.itertuples():
                if row.origin in nodes and row.destination in nodes:
                    limits[row.origin, row.destination] = (row.lower_mw, row.upper_mw)
                else:
                    omitted.append(row.origin + "--" + row.destination)
        union.update(limits)
        mapped, routes = routes_for(specs, {tuple(sorted(link)) for link in limits})
        if common is not None and (common != mapped or paths != routes):
            raise ValueError(f"Planning correspondence changes in {year}. Split the registry at this boundary.")
        common, paths = mapped, routes
        fingerprint, active = limit_digest(limits)
        phases.append({"from_utc": f"{year}-01-01T00:00Z", "until_utc": f"{stop}-01-01T00:00Z",
                       "profile": str(year), "source": source, "limit_basis": "hourly" if year < 2030 else "static",
                       "ordered_limit_sha256": fingerprint, "active_corridors": active,
                       "omitted_source_corridors": sorted(omitted)})
    for pair in union:
        for n in pair:
            kinds.setdefault(n, "additional_endpoint")
    return {"schema_version": 1, "basis": "inferred_planning_correspondence",
            "planning_nodes": dict(sorted(kinds.items())),
            "historical_reference": history, "source_archives": sources, "external_graph_assumptions": EXTERNAL,
            "bidding_zone_to_node": dict(sorted(common.items())), "reference_paths": paths,
            "ordered_corridors": sorted(a + "--" + b for a, b in union), "phases": phases}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    registry = build(args.data)
    with args.output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(registry, indent=2, allow_nan=False) + "\n")
