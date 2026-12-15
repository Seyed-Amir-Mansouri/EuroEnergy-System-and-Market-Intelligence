"""Join dated production and generation resources to Swiss sites, preserving separate evidence levels."""

import argparse
from datetime import date
import json
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy import swiss_configuration_sources as capture
from euroenergy.entsoe_evidence import _utc
from euroenergy.grid import load_grid
from euroenergy.planning_identity import FINGERPRINT, REGISTRY, read_identity
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256
from euroenergy.swiss_unit_inventory import UNITS, RECEIPT, _field


RECEIPTS = {
    "capture-01": "7d9a7f4f720f281a04463c8b0678665486dc5b975f531b83d4453d8e1ae5741d",
    "connections-01": "7f33f8ed63ce4e3c167c7b64e1333a74e919a32093aac540315af81369075750",
    "connections-02": "050ef0a51efb3190dcd21f69328ea48d660d31816a7236981d98a89f51230416",
    "review-01": "d632313724ae2bbc23d8d673c28ed626b6b82ec9383f2ca54a0b59a8512f3877",
}
BUSES = "a409bece539c38f75e1dbbf4822105759b9ab3e8f434c1aa62e10f4bfa682d64"
PLANTS = {"12W-0000000017-E": (3, "Beznau"), "12W-0000000052-D": (4, "Leibstadt"),
          "12W-0000000056-1": (2, "Gösgen")}


def _quantity(node, key, unit):
    value = float(_field(node, key))
    if not np.isfinite(value) or value <= 0. or node.find("{*}"+key).get("unit") != unit:
        raise ValueError(f"Invalid capacity or voltage in {key}")
    return value


def register(raw, day, zone):
    root = ElementTree.fromstring(raw)
    if (_field(root, "type") != "A95" or _field(root, "process.processType") != "A39"
            or not root.findall("{*}TimeSeries")):
        raise ValueError("Unexpected configuration document")
    resources, units = {}, {}
    for series in root.findall("{*}TimeSeries"):
        resource = _field(series, "RegisteredResource/{*}mRID")
        implemented = _field(series, "implementation_DateAndOrTime.date")
        if (resource in resources or date.fromisoformat(implemented) > date.fromisoformat(day)
                or _field(series, "businessType") != "B11" or _field(series, "biddingZone_Domain.mRID") != zone):
            raise ValueError("Duplicate, future or different production resource")
        types = series.findall("{*}MktPSRType")
        if len(types) != 1:
            raise ValueError("Expected one resource type")
        plant = types[0]
        record = {"zone_eic": zone, "control_area_eic": _field(series, "ControlArea_Domain/{*}mRID"),
                  "provider_eic": _field(series, "Provider_MarketParticipant/{*}mRID"),
                  "resource_eic": resource, "resource_name": _field(series, "RegisteredResource/{*}name"),
                  "location": _field(series, "RegisteredResource/{*}location.name"),
                  "implementation_date": implemented, "technology": _field(plant, "psrType"),
                  "high_voltage_kv": _quantity(plant, "production_PowerSystemResources.highVoltageLimit", "KVT"),
                  "resource_mw": _quantity(plant, "nominalIP_PowerSystemResources.nominalP", "MAW")}
        children = plant.findall("{*}GeneratingUnit_PowerSystemResources")
        total = 0.
        for child in children:
            code = _field(child, "mRID")
            if code in units or _field(child, "generatingUnit_PSRType.psrType") != record["technology"]:
                raise ValueError("Duplicate unit or inconsistent technology")
            capacity = _quantity(child, "nominalP", "MAW")
            total += capacity
            units[code] = {"asset_id": code, "name": _field(child, "name"), "capacity_mw": capacity,
                           "resource_eic": resource, "technology": record["technology"]}
        record.update(listed_units=len(children), listed_mw=total, difference_mw=record["resource_mw"]-total)
        resources[resource] = record
    return resources, units


def _evidence(path, vintage):
    folder = path/vintage
    receipt = folder/"receipt.json"
    if _sha256(receipt) != RECEIPTS[vintage]:
        raise ValueError("Different capture or configuration request")
    data = json.loads(receipt.read_bytes())
    if vintage == "connections-02":
        if data["source"] != capture.CONNECTIONS["leibstadt.pdf"] or data["issue"] != "SSLError":
            raise ValueError("Changed retry")
        return {"leibstadt.pdf": data}
    for key, row in data["files"].items():
        if "issue" in row:
            continue
        file = folder/key
        if (row["status"] != 200 or file.stat().st_size != row["bytes"] or _sha256(file) != row["sha256"]
                or _utc(row["requested_utc"]) > _utc(row["received_utc"])):
            raise ValueError("Invalid source file, receipt or timing")
    return data["files"]


def _levels(root):
    from pypdf import PdfReader

    folder = root/"connections-01"
    files = _evidence(root, "connections-01")
    retry = _evidence(root, "connections-02")
    review = _evidence(root, "review-01")
    if (any(files[k]["source"] != url for k, url in capture.CONNECTIONS.items())
            or files["leibstadt.pdf"]["issue"] != "SSLError" or review["network-review.pdf"]["status"] != 403):
        raise ValueError("Different connection evidence")
    operator = PdfReader(folder/"beznau.pdf").pages[15].extract_text()
    regulator = PdfReader(folder/"beznau-review.pdf").pages[199].extract_text()
    site = (folder/"gosgen.html").read_text(encoding="utf-8")
    if ("220-kV-Kabel mit der 380/220-kV-Schaltanlage" not in operator
            or "Blocktransformatoren mit dem 220-kV-Netz" not in regulator
            or "380-Kilovolt-Schaltanlage in das Verbundnetz" not in site):
        raise ValueError("Changed unit export evidence")
    return {"Beznau": 220, "Gösgen": 380}, {"operator": files, "retry": retry, "review": review}


def candidate(buses, longitude, latitude, voltage):
    """Require one connected Swiss AC candidate of the indicated voltage within one kilometre."""
    x = np.radians(buses.x-longitude)
    y = np.radians(buses.y-latitude)
    h = np.sin(y/2)**2 + np.cos(np.radians(latitude))*np.cos(np.radians(buses.y))*np.sin(x/2)**2
    distance = 12742.*np.arcsin(np.sqrt(h.clip(0., 1.)))
    mask = buses.area.eq("CH") & buses.is_ac & buses.voltage.eq(voltage) & distance.le(1.)
    if mask.sum() != 1:
        return None, None
    return distance[mask].index[0], float(distance[mask].iloc[0])


def match(grid, folder, resources, units, levels):
    network = grid.buses
    buses = network.loc[network.index.isin(set(grid.branches.bus0) | set(grid.branches.bus1))]
    planning = read_identity(REGISTRY)["external_graph_assumptions"]["CH"]
    if {k for k, v in units.items() if v["technology"] == "B14"} != set(UNITS):
        raise ValueError("A73 and A95 generation populations differ")
    result = []
    for code, (parent, name) in UNITS.items():
        plant, unit = resources[parent], units[code]
        site_id, site = PLANTS[parent]
        feature = json.loads((folder/f"site-{site_id}.json").read_bytes())["feature"]
        attributes = feature["properties"]
        reactor = attributes["reactor_name"].split("##")
        label = name.removeprefix("Kernkraftwerk ")
        if (unit["resource_eic"] != parent or unit["name"] != name or label not in reactor
                or feature["featureId"] != site_id or feature["layerBodId"] != "ch.bfe.kernkraftwerke"
                or feature["geometry"]["type"] != "Point" or attributes["name"] != "Kernkraftwerk "+site
                or plant["location"] != "intra_zonal" or plant["difference_mw"] != 0
                or plant["listed_units"] != len(reactor) or plant["zone_eic"] != plant["control_area_eic"]):
            raise ValueError("Unmatched Swiss generation, resource or site")
        geometry = feature["geometry"]["coordinates"]
        high = plant["high_voltage_kv"]
        export = levels.get(site)
        base_bus, _ = candidate(buses, *geometry, high)
        bus, distance = candidate(buses, *geometry, export or high)
        if not bus or not base_bus:
            raise ValueError("Unresolved site. Review before running Swiss allocation.")
        result.append({**unit, "site_id": f"ch.bfe.kernkraftwerke/{site_id}", "site": site,
                       "zone": "CH", "zone_eic": plant["zone_eic"], "control_area_eic": plant["control_area_eic"],
                       "planning_area": planning, "planning_basis": "external_assumption",
                       "implementation_date": plant["implementation_date"], "unit_evidence": "registry_linked",
                       "sfoe_net_mw": float(attributes["net_el_output"].split("##")[reactor.index(label)]),
                       "high_voltage_kv": high, "operator_export_kv": export, "high_voltage_bus": base_bus,
                       "candidate_bus": bus, "distance_km": distance, "bus_evidence": "geographic_candidate",
                       "confirmed_injection_bus": None, "forecast_eligible": False})
    return result


def build(root=capture.ROOT, grid_dir=Path("data/grid")):
    folder = root/"capture-01"
    files = _evidence(root, "capture-01")
    if (set(files) != {k for k, _, _ in capture.targets()} or
            any((files[k]["source"], files[k]["request"]) != (url, params) for k, url, params in capture.targets())):
        raise ValueError("Different configuration requests")
    metadata = json.loads((folder/"items.json").read_bytes())["features"][0]
    terms = json.loads((folder/"collection.json").read_bytes())
    if metadata["properties"]["datetime"] != "2019-12-20T00:00:00Z":
        raise ValueError("Unexpected federal geography vintage")
    records = []
    for day in capture.DATES:
        name = f"A95-{day}.xml"
        raw = (folder/name).read_bytes()
        doc = ElementTree.fromstring(raw)
        row = files[name]
        if (row["document"] != _field(doc, "mRID") or row["created_utc"] != _field(doc, "createdDateTime")
                or _utc(row["created_utc"]) > _utc(row["received_utc"])):
            raise ValueError("A95 document identity or timing changed")
        records.append(register(raw, day, capture.EIC["CH"]))
    resources, units = records[0]
    if (any(x != records[0] for x in records[1:]) or _sha256(grid_dir/"buses.csv") != BUSES
            or len(resources) != 32 or len(units) != 42):
        raise ValueError("Register dates, grid or population differ")
    levels, proof = _levels(root)
    links = match(load_grid(grid_dir), folder, resources, units, levels)
    missing = [v for v in resources.values() if not v["listed_units"]]
    mismatched = [v for v in resources.values() if v["listed_units"] and abs(v["difference_mw"]) > 1e-6]
    summary = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_mapping",
               "receipts": RECEIPTS, "register_and_sites": files, "connection_evidence": proof,
               "a73_receipt_sha256": RECEIPT, "resources_sha256": digest(resources), "units_sha256": digest(units),
               "planning_identity_sha256": FINGERPRINT, "grid_buses_sha256": BUSES,
               "sfoe_vintage": metadata["properties"]["datetime"], "sfoe_license_label": terms["license"],
               "sfoe_terms": [link["href"] for link in terms["links"] if link["rel"] == "license"],
               "resources": len(resources), "resource_mw": sum(v["resource_mw"] for v in resources.values()),
               "units": len(units), "unit_mw": sum(v["capacity_mw"] for v in units.values()),
               "unlisted_resources": len(missing), "unlisted_resource_mw": sum(v["resource_mw"] for v in missing),
               "unequal_parent_minus_units_mw": {v["resource_eic"]: v["difference_mw"] for v in mismatched},
               "nuclear": links, "operator_voltage_units": sum(r["operator_export_kv"] is not None for r in links),
               "operator_voltage_mw": sum(r["capacity_mw"] for r in links if r["operator_export_kv"] is not None),
               "geographic_candidates": len(links), "candidate_mw": sum(r["capacity_mw"] for r in links),
               "confirmed_bus_count": 0, "confirmed_bus_mw": 0.}
    return resources, units, summary


def run(output, root=capture.ROOT):
    resources, units, summary = build(root)
    output.mkdir(parents=True, exist_ok=False)
    for name, rows in (("resources", list(resources.values())), ("units", list(units.values())),
                       ("assignments", summary["nuclear"])):
        path = output/(name+".csv")
        pd.DataFrame(rows).to_csv(path, index=False, lineterminator="\n")
        summary.setdefault("files", {})[path.name] = _sha256(path)
    with (output/"verified.json").open("x", encoding="utf-8", newline="\n") as f:
        json.dump(summary, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=capture.ROOT)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
