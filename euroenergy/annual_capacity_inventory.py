"""Bind 2026 annual capacity evidence to verified A95 snapshots and split-market geography."""

import argparse
from datetime import datetime
from functools import lru_cache
import json
from pathlib import Path

from euroenergy.annual_capacity import END, PRODUCT, START, TERMS, captures, extract, query_domain
from euroenergy.annual_capacity_comparison import dated_comparison, linkage, totals, zone_comparison
from euroenergy.annual_capacity_sources import COUNTRIES, ROOT
from euroenergy.independent_configuration import write
from euroenergy.italian_locations import MARCH, march_records
from euroenergy.national_inventory import append_inventory
from euroenergy.routing_inventory import verified, verified_parent
from euroenergy.source_contract import digest, summarize
from euroenergy.zone_configuration import check_distinct
from euroenergy.zone_configuration_sources import DATES, ZONES


INDEX = Path("data/annual-capacity-2026.json")
INDEX_SHA = "06fdb6cae0a9c1b6edb4fa29026e18a2dfe47a3d0bb842beaff785661d830dba"
PARENT = "50f67ea5ca448fdc9578a27a658b83bb65619727bb40f156dcf52d0cadfdfd87"
BENCHMARK = Path("docs/benchmarks/source-inventory-independent-configuration-2026.json")


@lru_cache(maxsize=1)
def approved():
    return verified(INDEX, INDEX_SHA)


def validate(row):
    area, = row["areas"]
    code = row["dataset"].split("/")[0]
    table = row["counts"]
    issued, received, requested = [datetime.fromisoformat(row[k]) for k in ("created_utc", "retrieved_utc", "requested_utc")]
    if (area not in (*ZONES, *COUNTRIES) or code not in PRODUCT or PRODUCT[code][0] != row["field"]
            or row["dataset"] != code+"/A33" or row["series_id"] != "2026" or row["native_period"] != "P1Y"
            or row["usage"] != "historical_mapping" or row["dispatch_eligible"] is not False
            or row["native_minutes"] is not None or row["start_utc"] != START or row["end_exclusive_utc"] != END
            or row["requested_domain"] != query_domain(area) or row["terms"] != TERMS
            or row["area_type"] != ("bidding_zone" if area in ZONES else "control_area")
            or row["availability_basis"] != "retrospective_capture" or not row["document"] or int(row["document_revision"]) < 1
            or any(t.tzinfo is None for t in (issued, requested, received)) or received < requested
            or (issued-received).total_seconds() > 5
            or table["retained"]+table["conflicts"] != table["distinct"]
            or not 0 < table["distinct"] <= table["series"]-table["prior_year"]-table["duplicate_rows"]
            or approved()["records"].get(f"{area}-{code}-2026.xml") != digest(row)):
        raise ValueError("Invalid annual capacity metadata or record")


def collect(root, attempts):
    records, parsed, failures, receipts, pending = [], {}, {}, {}, {}
    for mode, count in (("controls", 1), ("zones", attempts)):
        docs, errors, receipts[mode], open_requests = captures(root, mode, count)
        pending.update(open_requests)
        failures.update(errors)
        datasets, additional = extract(docs)
        parsed.update(datasets)
        records.extend(additional)
    for zone in ZONES:
        parsed.setdefault(zone, {})
    if pending or len({row["document"] for row in records}) != len(records):
        raise ValueError(f"Unresolved requests or duplicate annual documents {sorted(pending)}")
    fingerprints = {f"{r['areas'][0]}-{r['dataset'][:3]}-2026.xml": digest(r) for r in records}
    if len(fingerprints) != len(records):
        raise ValueError("Repeated annual capacity scope")
    index = dict(schema_version=1, forecast_eligible=False, dispatch_eligible=False, receipts=receipts,
                 records=fingerprints, failure_history_sha256=digest(failures))
    return parsed, records, failures, index


def report_tables(parsed):
    annual = {k: parsed[k] for k in COUNTRIES}
    tables = {name: zone_comparison(annual[name], parsed, name) for name in COUNTRIES}
    seen = set()
    for country in COUNTRIES:
        panel = annual[country]["A71"]
        identifiers = set(panel["records"]) | set(panel["conflicts"])
        if seen.intersection(identifiers):
            raise ValueError("Ambiguous annual production unit between countries")
        seen.update(identifiers)
    return annual, tables


def dated_inputs(march, previous, original, parent):
    old = json.loads(march.with_name("snapshots.json").read_bytes())
    proofs = {(r["implementation_date"], r["areas"][0]): r["counts"]["selected_sha256"]
              for r in previous if r["dataset"] == "A95/B11" and r["areas"][0] in ZONES
              and r.get("implementation_date") in DATES}
    if (set(old) != set(DATES) or any(set(panel) != set(ZONES) for panel in old.values())
            or any(proofs.get((day, z)) != digest(rows) for day, panel in old.items() for z, rows in panel.items())):
        raise ValueError("Different January or March register evidence")
    current = json.loads((original/"raw-snapshots.json").read_bytes())
    if digest(current) != parent["local_digests"]["raw-snapshots"] or set(current).intersection(old):
        raise ValueError("Unmatched later register evidence")
    data = {**old, **current}
    for panel in data.values():
        check_distinct(panel)
    return data


def build(root, original, march, output):
    pinned = approved()
    parsed, records, failures, index = collect(root, len(pinned["receipts"]["zones"]))
    if index != pinned:
        raise ValueError("Different annual capacity evidence")
    benchmark = verified(BENCHMARK, PARENT)
    previous, base = verified_parent(original, benchmark, "independent_configuration")
    parent = benchmark["extension"]
    inputs = dated_inputs(march, previous, original, parent)
    annual, tables = report_tables(parsed)
    comparison, evidence = dated_comparison(march_records(march), annual)
    by_day, links = {}, {}
    for day, panel in sorted(inputs.items()):
        links[day] = linkage(panel, annual)
        expired = parent["italian_scale_checks"].get(day, {}).get("quarantine", False)
        by_day[day] = dict(totals(list(links[day].values())), italian_capacity_quarantined=expired,
                           annual_match_basis="identity_diagnostic_only")
    control_rows = [v for panel in annual.values() for v in panel["A71"]["records"].values()]
    extension = dict(schema_version=1, forecast_eligible=False, dispatch_eligible=False, documents=summarize(records),
                     annual_index_sha256=INDEX_SHA, registry_parent_sha256=PARENT,
                     receipts=pinned["receipts"], failed_attempts=failures, countries=tables,
                     aggregate_is_separate_from_unit_listing=True,
                     prior_year_series_in_unit_controls=sum(v["excluded_prior_year"] for v in tables.values()),
                     distinct_unambiguous_production_units=len(control_rows),
                     listed_unit_mw=round(sum(r["net_mw"] for r in control_rows), 6),
                     dated_matches=by_day, stable_march=comparison, dated_links_sha256=digest(links),
                     annual_tables_sha256=digest(parsed))
    result = append_inventory(original, output, previous, base, records, extension, "annual_capacity")
    for name, value in (("annual-capacity", parsed), ("march-facilities", evidence), ("dated-facilities", links)):
        write(output/(name+".json"), value)
        if json.loads((output/(name+".json")).read_bytes()) != value:
            raise ValueError("Changed annual comparison export")
    print(result["records"], result["records_sha256"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    tasks = parser.add_subparsers(dest="action", required=True)
    indexer = tasks.add_parser("index")
    indexer.add_argument("--attempts", type=int, required=True)
    indexer.add_argument("--output", type=Path, required=True)
    verify = tasks.add_parser("verify")
    verify.add_argument("--march", type=Path, default=MARCH)
    verify.add_argument("--original", type=Path, required=True)
    verify.add_argument("--output", type=Path, required=True)
    args = vars(parser.parse_args())
    if args.pop("action") == "index":
        destination = args.pop("output")
        write(destination, collect(**args)[3])
    else:
        build(**args)
