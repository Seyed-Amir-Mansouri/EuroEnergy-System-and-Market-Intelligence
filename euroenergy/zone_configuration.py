"""Resolve dated A95 facility and generating-unit identities independently of market outcomes."""

import argparse
from collections import Counter, defaultdict
from datetime import date
import json
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.entsoe_evidence import _utc
from euroenergy.planning_identity import FINGERPRINT, REGISTRY, read_identity
from euroenergy.source_contract import digest, source, summarize
from euroenergy.sources import _sha256
from euroenergy.swiss_unit_inventory import _field
from euroenergy.swiss_unit_sources import TERMS
from euroenergy.zone_configuration_sources import API_URL, DATES, ROOT, ZONES, queries


RECEIPT = "c5f36f2a1c129da263dc8c468a54a9ca8aebfd7220692f08bc12f6471cb9e6c0"
RETRY = "9b69274fef19ddc811e429a9ca5721d65d2117a229f9742b6273b5a90dfbb3a6"
START, END = DATES[1:]
CONTROLS = {"NO": "10YNO-0--------C", "SE": "10YSE-1--------K", "FR": "10YFR-RTE------C",
            "DK": "10Y1001A1001A796", "IT": "10YIT-GRTN-----B"}


def _identifier(node, path):
    key = _field(node, path)
    if node.find("{*}"+path).get("codingScheme") != "A01" or len(key) != 16 or key != key.strip():
        raise ValueError(f"Expected a 16-character EIC in {path}")
    return key


def _quantity(node, key, unit):
    items = node.findall("{*}"+key)
    if not items:
        return None
    value = float(_field(node, key))
    if not np.isfinite(value) or value < 0 or items[0].get("unit") != unit:
        raise ValueError(f"Invalid quantity in {key}")
    return value


def decode(node, zone):
    effective = _field(node, "implementation_DateAndOrTime.date")
    code = _identifier(node, "biddingZone_Domain.mRID")
    if (date.fromisoformat(effective).isoformat() != effective or code != BIDDING_ZONE_EIC[zone]
            or _field(node, "businessType") != "B11"):
        raise ValueError("Invalid date, zone or business type")
    if _identifier(node, "ControlArea_Domain/{*}mRID") != CONTROLS[zone[:2]]:
        raise ValueError("Unexpected control area for this bidding zone")
    types = node.findall("{*}MktPSRType")
    if len(types) != 1:
        raise ValueError("Ambiguous resource technology")
    plant = types[0]
    resource = _identifier(node, "RegisteredResource/{*}mRID")
    units, signatures, repeated = {}, {}, 0
    for unit in plant.findall("{*}GeneratingUnit_PowerSystemResources"):
        uid = _identifier(unit, "mRID")
        signature = ElementTree.canonicalize(ElementTree.tostring(unit, encoding="unicode"), strip_text=True)
        if uid in units:
            if signatures[uid] != signature:
                raise ValueError("Conflicting unit in one resource version")
            repeated += 1
            continue
        signatures[uid] = signature
        units[uid] = {"unit_eic": uid, "name": _field(unit, "name"),
                      "location": unit.findtext("{*}generatingUnit_Location.name"),
                      "technology": _field(unit, "generatingUnit_PSRType.psrType"),
                      "capacity_mw": _quantity(unit, "nominalP", "MAW")}
    return {"resource_eic": resource, "zone": zone, "zone_eic": code,
            "control_area_eic": _identifier(node, "ControlArea_Domain/{*}mRID"),
            "provider_eic": _identifier(node, "Provider_MarketParticipant/{*}mRID"),
            "effective_date": effective, "resource_name": _field(node, "RegisteredResource/{*}name"),
            "location": _field(node, "RegisteredResource/{*}location.name"),
            "technology": _field(plant, "psrType"),
            "voltage_kv": _quantity(plant, "production_PowerSystemResources.highVoltageLimit", "KVT"),
            "capacity_mw": _quantity(plant, "nominalIP_PowerSystemResources.nominalP", "MAW"),
            "duplicate_unit_rows": repeated, "units": dict(sorted(units.items()))}


def resolve(versions, day):
    """Select by implementation date, never by document order or date of retrieval."""
    cutoff = date.fromisoformat(day)
    grouped = defaultdict(dict)
    for row in versions:
        key, start = row["resource_eic"], date.fromisoformat(row["effective_date"])
        if start in grouped[key]:
            raise ValueError("Duplicate resource and effective date")
        grouped[key][start] = row
    selected = {}
    for key, history in sorted(grouped.items()):
        valid = [stamp for stamp in history if stamp <= cutoff]
        if valid:
            selected[key] = history[max(valid)]
    return selected


def capacity_issues(record):
    """Keep raw identities, but require positive and reconciled ratings before allocating any MW."""
    units = list(record["units"].values())
    parent = record["capacity_mw"]
    issues = []
    if not parent:
        issues.append("missing_or_zero_parent")
    if not units:
        issues.append("no_listed_units")
    if any(not unit["capacity_mw"] for unit in units):
        issues.append("missing_or_zero_unit")
    if any(unit["technology"] != record["technology"] for unit in units):
        issues.append("different_technology")
    if (units and parent is not None and all(u["capacity_mw"] is not None for u in units)
            and abs(sum(u["capacity_mw"] for u in units)-parent) > 1e-6):
        issues.append("parent_unit_mismatch")
    return issues


def values(records):
    """Count facilities and individual machines separately, even for one-machine plants."""
    machines = [unit for row in records for unit in row["units"].values()]
    missing = [row for row in records if not row["units"]]
    flags = Counter(issue for row in records for issue in capacity_issues(row))
    consistent = [r for r in records if not capacity_issues(r)]
    def total(rows):
        return round(sum(r["capacity_mw"] or 0. for r in rows), 6)

    return {"facilities": len(records), "known_facility_mw": total(records),
            "duplicate_unit_rows": sum(r["duplicate_unit_rows"] for r in records),
            "units": len(machines), "raw_unit_mw_unchecked": total(machines),
            "reconciled_facilities": len(consistent), "reconciled_units": sum(len(r["units"]) for r in consistent),
            "reconciled_mw": total(consistent), "excluded_facilities": len(records)-len(consistent),
            "exclusion_reasons": dict(sorted(flags.items())),
            "without_units": len(missing), "without_units_mw": total(missing),
            "parent_capacity_differences": flags["parent_unit_mismatch"],
            "missing_facility_mw": sum(row["capacity_mw"] is None for row in records),
            "missing_unit_mw": sum(row["capacity_mw"] is None for row in machines),
            "missing_or_zero_voltage": sum(not row["voltage_kv"] for row in records)}


def snapshot(raw, zone, day, receipt):
    root = ElementTree.fromstring(raw)
    series = root.findall("{*}TimeSeries")
    if (_field(root, "type") != "A95" or _field(root, "process.processType") != "A39"
            or _field(root, "mRID") != receipt["document"] or _field(root, "createdDateTime") != receipt["created_utc"]
            or not series or len(series) != receipt["series"] or len({_field(s, "mRID") for s in series}) != len(series)):
        raise ValueError("Unexpected configuration document or series identity")
    versions = [decode(s, zone) for s in series]
    by_date = resolve(versions, day)
    selected = list(by_date.values())
    counts = values(selected)
    counts.update(series=len(versions), future_versions=sum(r["effective_date"] > day for r in versions),
                  future_only=len({r["resource_eic"] for r in versions}-set(by_date)),
                  earlier_versions=sum(r["effective_date"] <= day for r in versions)-len(by_date),
                  control_areas=sorted({r["control_area_eic"] for r in selected}), selected_sha256=digest(by_date))
    return versions, by_date, counts


def stable_period(first, last, versions, *, start=START, end=END):
    """Restrict the weekly panel to unchanged records, including the end-date check."""
    if (date.fromisoformat(end)-date.fromisoformat(start)).days != 7:
        raise ValueError("Expected one week between dated registers")
    projected = resolve(versions, end)
    changes = {r["resource_eic"] for r in versions if start <= r["effective_date"] <= end}
    disagreement = {k for k in set(projected) | set(last) if projected.get(k) != last.get(k)}
    stable = {k: v for k, v in first.items() if k not in changes | disagreement and v == last.get(k)}
    return stable, {"changed_in_interval": sorted(changes),
                    "end_projection_disagreements": sorted(disagreement),
                    "absent_at_start": sorted(set(last)-set(first)), "absent_at_end": sorted(set(first)-set(last))}


def check_distinct(areas):
    for kind in ("resource", "unit"):
        codes = [k for rows in areas.values() for k in rows] if kind == "resource" else [
            unit for rows in areas.values() for row in rows.values() for unit in row["units"]]
        duplicates = [k for k, count in Counter(codes).items() if count > 1]
        if duplicates:
            raise ValueError(f"Ambiguous {kind} assignments {duplicates[:3]}")


def validate(row):
    """Date-level snapshots have no native trading interval or original publication timestamp."""
    zone, = row["areas"]
    day = row["implementation_date"]
    counts = row["counts"]
    if "independent_registry_sha256" in row:
        from euroenergy.independent_configuration import validate_source

        validate_source(row)
    elif day not in DATES or row["receipt_sha256"] not in (RECEIPT, RETRY):
        raise ValueError("Unverified register date or receipt")
    if (zone not in ZONES or row["series_id"] != day
            or row["dataset"] != "A95/B11" or row["terms"] != TERMS or row["usage"] != "historical_mapping"
            or row["availability_basis"] != "retrospective_capture" or row["native_minutes"] is not None
            or row["zone_eic"] != BIDDING_ZONE_EIC[zone] or not row["document"]
            or row["planning_area"] != planning_codes()[zone]
            or _utc(row["requested_utc"]) > _utc(row["retrieved_utc"])
            or _utc(row["created_utc"]).floor("s") > _utc(row["retrieved_utc"])+pd.Timedelta(seconds=5)
            or _utc(row["retrieved_utc"]).date() < date.fromisoformat(day)
            or "delivery_start_utc" in row or "delivery_end_exclusive_utc" in row
            or counts["series"] != counts["facilities"]+counts["future_versions"]+counts["earlier_versions"]
            or any(not isinstance(counts[k], int) or counts[k] < 0 for k in
                   ("facilities", "units", "future_versions", "earlier_versions", "future_only", "without_units"))
            or counts["future_only"] > counts["future_versions"] or counts["without_units"] > counts["facilities"]
            or counts["control_areas"] != [CONTROLS[zone[:2]]]
            or counts["series"] <= 0 or len(counts["selected_sha256"]) != 64
            or counts["reconciled_facilities"]+counts["excluded_facilities"] != counts["facilities"]
            or not 0 <= counts["reconciled_units"] <= counts["units"]
            or not 0 <= counts["reconciled_mw"] <= counts["known_facility_mw"]
            or any(not np.isfinite(counts[k]) or counts[k] < 0. for k in ("known_facility_mw", "raw_unit_mw_unchecked"))):
        raise ValueError("Invalid production register geography, date, timing or counts")


def planning_codes():
    mapping = read_identity(REGISTRY)["bidding_zone_to_node"]
    if set(mapping) != set(ZONES) or len(set(mapping.values())) != len(ZONES):
        raise ValueError("Unmatched planning area")
    return mapping


def _receipt(folder, expected, names):
    receipt = folder/"receipt.json"
    if _sha256(receipt) != expected:
        raise ValueError("Different capture of the production and generation register")
    data = json.loads(receipt.read_bytes())
    if (data["schema_version"] != 1 or data["forecast_eligible"] is not False or data["purpose"] != "historical_mapping"
            or set(data["files"]) != names):
        raise ValueError("Incomplete register coverage")
    return data["files"]


def collect(folder, retry):
    files = _receipt(folder, RECEIPT, {name for _, _, name, _ in queries()})
    failures = {name: row for name, row in files.items() if "issue" in row}
    fixes = _receipt(retry, RETRY, set(failures))
    mapping = planning_codes()
    panels = {day: {} for day in DATES}
    history, records, detail, january = {}, [], {}, {}
    for zone, day, name, params in queries():
        entry = fixes.get(name, files[name])
        path = (retry if name in fixes else folder)/name
        if ("issue" in entry or entry["status"] != 200 or entry["source"] != API_URL or entry["request"] != params
                or entry["terms"] != TERMS or path.stat().st_size != entry["bytes"] or _sha256(path) != entry["sha256"]):
            raise ValueError(f"Unverified configuration evidence in {name}")
        code = BIDDING_ZONE_EIC[zone]
        check_zone_delivery_window(code, pd.Timestamp(day, tz="UTC"), pd.Timestamp(day, tz="UTC")+pd.Timedelta(days=1))
        versions, chosen, counts = snapshot(path.read_bytes(), zone, day, entry)
        panels[day][zone] = chosen
        if day == START:
            history[zone] = versions
        elif day == DATES[0]:
            january[zone] = resolve(versions, START)
        records.append(source("registered_generation_capacity", "A95/B11", "historical_mapping", [zone],
                              entry["sha256"], TERMS, receipt_sha256=RETRY if name in fixes else RECEIPT,
                              series_id=day, implementation_date=day,
                              zone_eic=code, planning_area=mapping[zone], document=entry["document"],
                              requested_utc=entry["requested_utc"], retrieved_utc=entry["received_utc"],
                              created_utc=entry["created_utc"], availability_basis="retrospective_capture",
                              native_minutes=None, counts=counts))
    for areas in panels.values():
        check_distinct(areas)
    stable = {}
    for zone in ZONES:
        opening, closing = panels[START][zone], panels[END][zone]
        matched, diff = stable_period(opening, closing, history[zone])
        diff["opening_projection_disagreements"] = sorted(
            k for k in set(january[zone]) | set(opening) if january[zone].get(k) != opening.get(k))
        for key in diff["opening_projection_disagreements"]:
            matched.pop(key, None)
        stable[zone] = matched
        detail[zone] = {"zone_eic": BIDDING_ZONE_EIC[zone], "planning_area": mapping[zone],
                        "control_area_eics": sorted({r["control_area_eic"] for r in opening.values()}),
                        "opening": values(list(opening.values())), "stable": values(list(matched.values())), **diff}
    flat = [r for area in stable.values() for r in area.values()]
    stats = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_mapping",
             "planning_sha256": FINGERPRINT, "receipt_sha256": RECEIPT, "source": API_URL, "terms": TERMS,
             "initial_failures": failures, "retry_sha256": RETRY,
             "snapshots": {day: values([r for zone in areas.values() for r in zone.values()])
                           for day, areas in panels.items()},
             "excluded_versions": {day: sum(r["counts"]["future_versions"] for r in records if r["series_id"] == day)
                                   for day in DATES},
             "stable": values(flat), "stable_sha256": digest(stable), "by_zone": detail}
    summarize(records)
    return panels, stable, records, stats


def build(folder, retry, original, output, sites):
    from euroenergy.national_inventory import append_inventory
    from euroenergy.routing_inventory import verified, verified_parent
    from euroenergy.zone_configuration_sites import compare

    benchmark = verified(Path("docs/benchmarks/source-inventory-swiss-units-2026.json"),
                         "c1ea2127eb90a24be56bda38496067aa63ccfea356e869f8649c9821af476251")
    previous, base = verified_parent(original, benchmark, "swiss_units")
    panels, stable, records, extension = collect(folder, retry)
    links, extension["norwegian_hydro"] = compare(stable, sites, planning_codes())
    ratings = {zone: {k: v for k, v in rows.items() if not capacity_issues(v)} for zone, rows in stable.items()}
    exclusions = {code: capacity_issues(row) for area in stable.values() for code, row in area.items()
                  if capacity_issues(row)}
    extension.update(reconciled_sha256=digest(ratings), exclusions_sha256=digest(exclusions))
    report = append_inventory(original, output, previous, base, records, extension, "zone_configuration")
    for name, result in (("snapshots", panels), ("stable", stable), ("norwegian-candidates", links),
                         ("reconciled", ratings), ("exclusions", exclusions)):
        with (output/(name+".json")).open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, sort_keys=True, indent=2, allow_nan=False)
            f.write("\n")
    return report


if __name__ == "__main__":
    from euroenergy.zone_configuration_sites import SITES

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sites", type=Path, default=SITES)
    parser.add_argument("--folder", type=Path, default=ROOT/"capture-01")
    parser.add_argument("--retry", type=Path, default=ROOT/"retry-01")
    parser.add_argument("--original", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    result = build(**vars(parser.parse_args()))
    print(result["records"], result["records_sha256"])
