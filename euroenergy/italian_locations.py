"""Audit Italian A95 location hypotheses without moving generation in the physical model."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from euroenergy import italian_boundaries as geo
from euroenergy.physical_registry import BUSES
from euroenergy.planning_windows import INDEX_SHA
from euroenergy.routing_inventory import verified
from euroenergy.source_contract import digest
from euroenergy.zone_configuration import START, END, capacity_issues, check_distinct, planning_codes
from euroenergy.zone_configuration_sources import ZONES


MARCH = Path("outputs/data-foundation/input-lineage/verified-zone-configuration-checked-01/stable.json")
BENCHMARK = Path("docs/benchmarks/source-inventory-zone-configuration-2026.json")
BENCHMARK_SHA = "943d7777646ddc7f6c8a6755be5df6150342453238dff300c1329b13ddebb30e"


def march_records(stable):
    reference = verified(BENCHMARK, BENCHMARK_SHA)
    data = json.loads(stable.read_bytes())
    if set(data) != set(ZONES) or digest(data) != reference["extension"]["stable_sha256"]:
        raise ValueError("Different March A95 population")
    check_distinct(data)
    return data


def identify(value, current, previous):
    """Treat the region plus municipality interpretation as a hypothesis even on exact codes."""
    if not value or not value.isascii() or not value.isdecimal() or len(value) not in (7, 8, 9):
        return "missing_or_malformed", None
    code = value.zfill(9)
    if code in current:
        return ("current" if code == value else "padded"), code
    if code in previous:
        return "superseded", previous[code]
    return "unknown", None


def locate(row, planning, current, previous, buses, general, detailed):
    kind, key = identify(row["location"], current, previous)
    units = row["units"]
    exact_units = all(u["location"] == row["location"] for u in units.values())
    normalized = all(identify(u["location"], current, previous)[1] == key for u in units.values())
    issues = capacity_issues(row)
    zone, voltage = row["zone"], row["voltage_kv"]
    agreed = key in general and key in detailed and general[key] == detailed[key]
    inside = detailed.get(key, [])
    same = [b for b in inside if buses.at[b, "zone"] == zone]
    matches = [b for b in same if buses.at[b, "voltage"] == voltage]
    result = dict(resource_eic=row["resource_eic"], zone=zone, zone_eic=row["zone_eic"],
                  planning_area=planning[zone], effective_date=row["effective_date"], units=sorted(units),
                  technology=row["technology"], known_mw=row["capacity_mw"], voltage_kv=voltage,
                  reported_location=row["location"], location_basis=kind, region_municipality_hypothesis=key,
                  unit_locations={k: u["location"] for k, u in units.items()}, unit_locations_exact=exact_units,
                  unit_locations_consistent=normalized and key is not None, capacity_issues=issues,
                  generalized=general.get(key), detailed=detailed.get(key), boundaries_agree=agreed,
                  same_zone=same, same_zone_and_kv=matches, bus_id=None, bus_basis="unresolved",
                  operator_confirmed=False, dispatch_eligible=False)
    strict = kind == "current" and exact_units and not issues and agreed
    result["unique_without_voltage"] = strict and len(same) == 1
    result["unique_with_normalization"] = (key is not None and normalized and not issues and agreed
                                            and len(matches) == 1)
    if kind != "current":
        reason = kind
    elif not exact_units:
        reason = "unit_location_disagreement"
    elif issues:
        reason = "capacity_or_technology"
    elif key not in general or key not in detailed:
        reason = "no_valid_boundary"
    elif not agreed:
        reason = "boundary_disagreement"
    elif not inside:
        reason = "no_ac_substation"
    elif not same:
        reason = "other_market_zone"
    elif not matches:
        reason = "no_matching_voltage"
    elif len(matches) > 1:
        reason = "multiple_buses"
    else:
        reason = "candidate"
        result.update(bus_id=matches[0], bus_basis="geographic_candidate")
    result["result"] = reason
    return result


def population(rows):
    good = [r for r in rows if not r["capacity_issues"]]
    return dict(facilities=len(rows), units=sum(len(r["units"]) for r in rows),
                known_mw=round(sum(r["known_mw"] or 0. for r in rows), 6),
                reconciled_facilities=len(good), reconciled_units=sum(len(r["units"]) for r in good),
                reconciled_mw=round(sum(r["known_mw"] for r in good), 6))


def groups(rows, key):
    grouped = defaultdict(list)
    for r in rows:
        grouped[r[key]].append(r)
    return {k: population(v) for k, v in sorted(grouped.items())}


def summarize(rows):
    chosen = [r for r in rows if r["bus_id"]]
    used = Counter(r["bus_id"] for r in chosen)
    if any(not r["unique_with_normalization"] or r["operator_confirmed"] or r["dispatch_eligible"] for r in chosen):
        raise ValueError("Invalid Italian candidate assignment")
    return dict(registered=population(rows), results=groups(rows, "result"), codes=groups(rows, "location_basis"),
                boundary_differences=population([r for r in rows if r["generalized"] != r["detailed"]]),
                candidates=population(chosen), distinct_candidate_buses=len(used),
                buses_with_multiple_facilities=sum(n > 1 for n in used.values()),
                unresolved=population([r for r in rows if not r["bus_id"]]),
                candidates_by_zone=groups(chosen, "zone"), candidates_by_technology=groups(chosen, "technology"),
                by_zone=groups(rows, "zone"), by_technology=groups(rows, "technology"),
                unique_without_voltage=population([r for r in rows if r["unique_without_voltage"]]),
                wrong_voltage_if_ignored=population([r for r in rows if r["unique_without_voltage"] and not r["bus_id"]]),
                resolved_by_voltage=population([r for r in chosen if not r["unique_without_voltage"]]),
                unique_with_normalization=population([r for r in rows if r["unique_with_normalization"]]),
                operator_confirmed=0, dispatch_eligible=0, assignments_sha256=digest(rows))


def italian(data):
    return [r for z in ZONES if z.startswith("IT-") for _, r in sorted(data[z].items())]


def prepare(folder, populations):
    receipt = geo.evidence(folder)
    current, previous = geo.codebook(folder)
    buses = geo.substations()
    needed = {identify(r["location"], current, previous)[1] for data in populations for r in italian(data)}-{None}
    general, invalid_g = geo.membership(folder/"generalized.zip", buses, needed)
    detail, invalid_d = geo.membership(folder/"detailed.zip", buses, needed)
    if set(general) | set(invalid_g) != needed or set(detail) | set(invalid_d) != needed:
        raise ValueError("Missing January boundaries for a supported February identifier")
    metadata = dict(schema_version=1, purpose="geographic_candidates", forecast_eligible=False,
                    operator_confirmed=False, changes_grid=False, sources=receipt, istat_receipt_sha256=geo.RECEIPT,
                    codebook_date="2026-02-21", boundary_date="2026-01-01", current_codes=len(current),
                    projection="EPSG:32632", sardinian_replacements=len(previous), municipalities=len(needed),
                    italian_ac_substations=len(buses), grid_sha256=geo.GRID, joint_sha256=geo.SUMMARY,
                    dated_planning_sha256=INDEX_SHA, redispatch_sha256=BUSES, invalid_generalized=invalid_g,
                    invalid_detailed=invalid_d, generalized_sha256=digest(general), detailed_sha256=digest(detail))
    return metadata, (planning_codes(), current, previous, buses, general, detail)


def build(stable, folder, output):
    data = march_records(stable)
    metadata, geography = prepare(folder, [data])
    links = [locate(r, *geography) for r in italian(data)]
    result = dict(metadata, start=START, end_exclusive=END, benchmark_sha256=BENCHMARK_SHA,
                  stable_sha256=digest(data), coverage=summarize(links))
    output.mkdir(exist_ok=False, parents=True)
    for name, value in (("assignments", links), ("report", result)):
        with (output/(name+".json")).open("x", encoding="utf-8", newline="\n") as file:
            json.dump(value, file, indent=2, allow_nan=False, sort_keys=True)
            file.write("\n")
    print(result["coverage"]["candidates"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stable", type=Path, default=MARCH)
    parser.add_argument("--folder", type=Path, default=geo.FOLDER)
    parser.add_argument("--output", type=Path, required=True)
    build(**vars(parser.parse_args()))
