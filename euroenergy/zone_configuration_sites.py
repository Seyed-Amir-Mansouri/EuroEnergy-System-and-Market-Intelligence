"""Audit stable Norwegian A95 hydro records against the independent NVE station inventory."""

from collections import Counter, defaultdict
import json
from pathlib import Path
import unicodedata

import pandas as pd

from euroenergy.source_contract import digest
from euroenergy.sources import _sha256


SITES = Path("outputs/data-foundation/market-geography/no-march-2026/spatial/hydro_plants.csv")
PROOF = Path("docs/benchmarks/march-2026-norwegian-spatial.json")


def normalized(name):
    return " ".join(unicodedata.normalize("NFC", name).casefold().split())


def candidates(stable, nve, planning):
    """Keep lexical links as candidates even when installed capacities agree exactly."""
    hydro = [r for zone, records in stable.items() if zone.startswith("NO") for r in records.values()
             if r["technology"] in {"B10", "B11", "B12"}]
    counts = Counter(normalized(r["resource_name"]) for r in hydro)
    by_name = defaultdict(list)
    for row in nve.itertuples():
        by_name[normalized(row.plant_name)].append(row)
    result = []
    for plant in hydro:
        name = normalized(plant["resource_name"])
        zone = plant["zone"]
        link = {"zone": zone, "resource_eic": plant["resource_eic"], "resource_name": plant["resource_name"],
                "registered_mw": plant["capacity_mw"], "registered_kv": plant["voltage_kv"],
                "units": sorted(plant["units"]), "planning_area": planning[zone], "bus_basis": "unresolved",
                "bus_operator_confirmed": False, "bus_id": None}
        result.append(link)
        if counts[name] != 1 or len(by_name.get(name, [])) != 1:
            link["identity"] = "ambiguous_name" if name in by_name else "unmatched_name"
            continue
        site, = by_name[name]
        if site.zone != zone:
            link["identity"] = "zone_conflict"
            continue
        if site.bidding_zone_eic != plant["zone_eic"] or site.planning_node != planning[zone]:
            raise ValueError("Inconsistent historical or planning geography")
        capacity = plant["capacity_mw"]
        link.update(identity="name_and_zone_candidate", nve_plant_id=int(site.plant_id), nve_mw=site.capacity_mw,
                    same_capacity=capacity is not None and abs(site.capacity_mw-capacity) <= 1e-6,
                    station_link=site.station_link)
        if pd.notna(site.bus_id):
            if (site.bus_operator_confirmed or site.bus_basis not in ("geographic_candidate", "inferred_station_voltage")
                    or pd.isna(site.model_voltage_kv) or site.station_link == "unresolved"):
                raise ValueError("Unexpected NVE proxy evidence")
            link.update(bus_id=site.bus_id, bus_basis=site.bus_basis, model_kv=site.model_voltage_kv,
                        matching_voltage=site.model_voltage_kv == plant["voltage_kv"])
    return result


def compare(stable, path, planning):
    fingerprint = json.loads(PROOF.read_bytes())["spatial_files_sha256"]["hydro_plants.csv"]
    if _sha256(path) != fingerprint:
        raise ValueError("NVE inventory differs from the March spatial benchmark")
    links = candidates(stable, pd.read_csv(path), planning)
    def totals(rows):
        return {"facilities": len(rows), "units": sum(len(r["units"]) for r in rows),
                "known_facility_mw": round(sum(r["registered_mw"] or 0. for r in rows), 6)}

    summary = {"nve_plants_sha256": fingerprint, "candidates_sha256": digest(links), "hydro": totals(links),
               "operator_confirmed_injection_buses": 0}
    for key in ("identity", "bus_basis"):
        summary[key] = {k: totals([r for r in links if r[key] == k]) for k in sorted({r[key] for r in links})}
    for key in ("same_capacity", "matching_voltage"):
        summary[key] = totals([r for r in links if r.get(key)])
    summary["same_capacity_and_voltage"] = totals([r for r in links if r.get("same_capacity") and r.get("matching_voltage")])
    summary["bus_with_same_capacity"] = totals([r for r in links if r.get("same_capacity") and r["bus_id"]])
    return links, summary
