"""Audit production and unit identity at the boundaries of frozen independent replay weeks."""

import argparse
from collections import Counter
from functools import lru_cache
import json
from pathlib import Path

import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.independent_configuration_sources import ROOT, boundaries, captures, requests
from euroenergy.italian_locations import MARCH, march_records
from euroenergy.italian_scale import FOLDER as CAPACITY, eligible, reference, scale_check
from euroenergy.planning_identity import REGISTRY, read_identity
from euroenergy.planning_window_audit import check_assignment
from euroenergy.planning_windows import INDEX, INDEX_SHA
from euroenergy.routing_inventory import verified, verified_parent
from euroenergy.source_contract import digest, source, summarize
from euroenergy.zone_configuration import (TERMS, capacity_issues, check_distinct, planning_codes,
                                           resolve, snapshot, stable_period, values)
from euroenergy.zone_configuration_sites import SITES, compare
from euroenergy.zone_configuration_sources import ZONES


DOCUMENTS = Path("data/independent-generation-registers-2026.json")
REPORTS = Path("docs/benchmarks")
DOCUMENTS_SHA = "6ed3d653988aa50ad24b00bcda40bd6f31ab66c72fc2d169f6cdce00b6aa3177"
PARENT = "a1410293c9d5ad259a4030c5e132e86a3d924aaf50e94701a9028ca2df241c34"
MARKETS = "9ea2ef49460846f54b04bc231123eecd2b95e29326ab7aff874569f38e7f073d"


def days():
    return sorted({day for period in boundaries().values() for day in period})


def collect(root, attempts):
    pending, documents, receipts, failed = captures(root, attempts)
    if pending or set(documents) != set(requests()):
        raise ValueError(f"Missing {len(pending)} register documents")
    dates, areas = days(), planning_codes()
    panels, history = ({d: {} for d in dates} for _ in range(2))
    records, hashes = [], {}
    for zone in ZONES:
        for day in dates:
            name = f"{zone}-A95-{day}.xml"
            folder, entry, receipt = documents[name]
            code = BIDDING_ZONE_EIC[zone]
            start = pd.Timestamp(day, tz="UTC")
            check_zone_delivery_window(code, start, start+pd.Timedelta(days=1))
            versions, selected, counts = snapshot((folder/name).read_bytes(), zone, day, entry)
            panels[day][zone], history[day][zone] = selected, versions
            item = source("registered_generation_capacity", "A95/B11", "historical_mapping", [zone],
                          entry["sha256"], TERMS, receipt_sha256=receipt, series_id=day, implementation_date=day,
                          zone_eic=code, planning_area=areas[zone], document=entry["document"],
                          requested_utc=entry["requested_utc"], retrieved_utc=entry["received_utc"],
                          created_utc=entry["created_utc"], availability_basis="retrospective_capture",
                          independent_registry_sha256=INDEX_SHA, native_minutes=None, counts=counts)
            records.append(item)
    for panel in panels.values():
        check_distinct(panel)
    if (len({item["document"] for item in records}) != len(records)
            or len({item["source_sha256"] for item in records}) != len(records)):
        raise ValueError("Repeated register response across zones or dates")
    terna = reference(CAPACITY)
    quarantined = [day for day in dates if scale_check(panels[day], {}, terna["gross_mw"])["quarantine"]]
    for row in records:
        zone, = row["areas"]
        day = row["implementation_date"]
        bad = zone.startswith("IT-") and day in quarantined
        row.update(capacity_status="quarantined_scale" if bad else "requires_unit_reconciliation",
                   dispatch_eligible=False)
        hashes[f"{zone}-A95-{day}.xml"] = digest(row)
    index = dict(schema_version=1, forecast_eligible=False, purpose="historical_mapping",
                 italian_scale_reference_sha256=digest(terna), italian_quarantined_dates=quarantined,
                 planning_windows_sha256=INDEX_SHA, receipts=receipts, records=hashes)
    return panels, history, records, index, failed


def write(path, obj):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(obj, out, sort_keys=True, indent=2, allow_nan=False)
        out.write("\n")


@lru_cache(maxsize=1)
def approved():
    index = verified(DOCUMENTS, DOCUMENTS_SHA)
    if (index["planning_windows_sha256"] != INDEX_SHA or index["forecast_eligible"] is not False
            or index["purpose"] != "historical_mapping" or set(index["records"]) != set(requests())):
        raise ValueError("Unmatched dated configuration evidence")
    return index


def validate_source(row):
    zone, = row["areas"]
    name = f"{zone}-A95-{row['implementation_date']}.xml"
    if (row["independent_registry_sha256"] != INDEX_SHA or row["receipt_sha256"] not in approved()["receipts"]
            or approved()["records"].get(name) != digest(row)):
        raise ValueError("Different dated register, metadata or record")


def difference(earlier, later):
    return {key for key in set(earlier) | set(later) if earlier.get(key) != later.get(key)}


def stable_zone(first, start, end, panels, history, zone):
    """Treat both boundaries inclusively for changes, including transient versions in other extracts."""
    opening, closing = panels[start][zone], panels[end][zone]
    keep, flags = stable_period(opening, closing, history[start][zone], start=start, end=end)
    predicted = resolve(history[first][zone], start)
    disagreement = difference(predicted, opening)
    changes = {r["resource_eic"] for day in (first, end) for r in history[day][zone]
               if start <= r["effective_date"] <= end}
    flags["opening_projection_disagreements"] = sorted(disagreement)
    flags["other_boundary_changes"] = sorted(changes-set(flags["changed_in_interval"]))
    for resource in changes | disagreement:
        keep.pop(resource, None)
    return keep, flags


def flatten(records):
    return [r for area in records.values() for r in area.values()]


def totals(records):
    return {k: v for k, v in values(records).items() if k in {
        "facilities", "known_facility_mw", "units", "reconciled_facilities", "reconciled_units", "reconciled_mw"}}


def changes(before, after):
    """Trace each facility under its original EIC to avoid double-counting moved records."""
    earlier = {r["resource_eic"]: r for r in flatten(before)}
    later = {r["resource_eic"]: r for r in flatten(after)}
    unchanged = {k for k in set(earlier) & set(later) if earlier[k] == later[k]}
    revised = (set(earlier) & set(later)) - unchanged
    fields = Counter(key for k in revised for key in earlier[k] if earlier[k][key] != later[k][key])

    def subset(data, keys):
        return totals([data[k] for k in sorted(keys)])

    return dict(identical=subset(later, unchanged), changed_fields=dict(sorted(fields.items())),
                revised_from=subset(earlier, revised), revised_to=subset(later, revised),
                absent_from_new_set=subset(earlier, set(earlier)-set(later)),
                new_to_set=subset(later, set(later)-set(earlier)),
                unsupported_carryover=subset(earlier, set(earlier)-unchanged))


def opening_score(prior, target):
    """Compare directly observed register snapshots on identical scope, separately tracking missing IDs."""
    old = {r["resource_eic"]: r for r in flatten(prior)}
    new = {r["resource_eic"]: r for r in flatten(target)}
    common = set(old) & set(new)
    changed = {k for k in common if old[k] != new[k]}
    valid = [k for k in sorted(common) if not capacity_issues(old[k]) and not capacity_issues(new[k])]
    deltas = [abs(old[k]["capacity_mw"]-new[k]["capacity_mw"]) for k in valid]
    return dict(target=len(new), identical=len(common)-len(changed), revised=len(changed),
                revised_same_effective_date=sum(old[k]["effective_date"] == new[k]["effective_date"] for k in changed),
                missing=len(set(new)-set(old)), extra=len(set(old)-set(new)),
                reconciled_pairs=len(valid), changed_ratings=sum(d > 1e-6 for d in deltas),
                absolute_change_mw=round(sum(deltas), 6))


def opening_comparison(march, week, target):
    """Hold the MW comparison set constant even when reconciliation coverage changes."""
    for panel in (march, week, target):
        check_distinct(panel)
    panels = [{r["resource_eic"]: r for r in flatten(p) if not capacity_issues(r)} for p in (march, week, target)]
    keys = sorted(set(panels[0]).intersection(*panels[1:]))
    common = dict(reconciled_in_all_three=len(keys))
    for label, rows in zip(("march", "preceding_week"), panels[:2], strict=True):
        common[label+"_absolute_change_mw"] = round(sum(
            abs(rows[k]["capacity_mw"]-panels[2][k]["capacity_mw"]) for k in keys), 6)
    return dict(march=opening_score(march, target), preceding_week=opening_score(week, target),
                common_ratings=common)


def march_snapshot(path, records):
    from euroenergy.zone_configuration import START

    panel = json.loads(path.read_bytes())[START]
    evidence = [r for r in records if r["dataset"] == "A95/B11" and r.get("implementation_date") == START
                and r["areas"][0] in ZONES]
    if (len(evidence) != len(ZONES) or set(panel) != set(ZONES) or {r["areas"][0] for r in evidence} != set(ZONES)
            or any(digest(panel[r["areas"][0]]) != r["counts"]["selected_sha256"] for r in evidence)):
        raise ValueError("Unverified March opening snapshot")
    check_distinct(panel)
    return panel


def interval(period, panels, history):
    first, start, end = period
    stable, areas = {}, {}
    for zone in ZONES:
        retained, flags = stable_zone(first, start, end, panels, history, zone)
        stable[zone] = retained
        areas[zone] = dict(opening=totals(list(panels[start][zone].values())),
                           stable=totals(list(retained.values())), exclusions={k: len(v) for k, v in flags.items()},
                           exclusions_sha256=digest(flags))
    check_distinct(stable)
    return stable, areas


def join_grid(case, name, record, market, italy, norway):
    """Match both candidate lists to the buses of this particular independent replay."""
    summary = json.loads((case/name/"joint"/"summary.json").read_bytes())
    check_assignment(summary, read_identity(REGISTRY), record, name)
    reference = market["windows"][name]
    if (digest(summary["planning_assignment"]) != reference["planning_assignment_sha256"]
            or any(record[k] != reference[k] for k in ("start", "end_exclusive"))):
        raise ValueError("Wrong planning replay or period")
    splits = [summary["zonal_reconstruction"], *summary["additional_zonal_reconstructions"]]
    result = {}
    for country, links in (("NO", norway), ("IT", italy)):
        part, = [r for r in splits if r["registry"]["country"] == country]
        buses = part["assignment_by_bus"]
        matches = [r for r in links if r["bus_id"] is not None]
        if any(buses.get(r["bus_id"]) != r["zone"] for r in matches):
            raise ValueError("Candidate bus and dated bidding zone disagree")
        result[country] = dict(candidate_facilities=len(matches), buses=len({r["bus_id"] for r in matches}),
                               bus_assignments_sha256=digest(buses), operator_confirmed_injection_buses=0)
    return result


def compare_windows(panels, history, march, opening, sites, cases, istat, scale):
    from euroenergy import italian_locations as it

    archive = verified(INDEX, INDEX_SHA)["windows"]
    market = verified(REPORTS/"planning-independent-replays-2026.json", MARKETS)
    stable, results, screened = {}, {}, {}
    for name, period in boundaries().items():
        first, start, end = period
        current, areas = interval(period, panels, history)
        stable[name] = current
        flagged = [day for day in period if scale[day]["quarantine"]]
        exclude = {"IT"} if flagged else set()
        screened[name] = eligible(current, exclude)
        for zone, data in areas.items():
            data["capacity_status"] = ("quarantined_scale" if zone[:2] in exclude
                                       else "requires_unit_reconciliation")
        countries = {}
        for country in ("NO", "SE", "DK", "IT"):
            comparisons = [{z: r for z, r in series.items() if z.startswith(country)}
                           for series in (opening, panels[first], panels[start])]
            countries[country] = opening_comparison(*comparisons)
            countries[country]["capacity_quarantined"] = country in exclude
        results[name] = dict(calibration_date=first, opening_date=start, end_exclusive=end,
                             excluded_countries=sorted(exclude), italian_scale_failures=flagged,
                             raw_comparison_by_country=countries,
                             raw_opening_comparison=opening_comparison(opening, panels[first], panels[start]),
                             screened_opening_comparison=opening_comparison(
                                 *(eligible(p, exclude) for p in (opening, panels[first], panels[start]))),
                             raw_by_zone=areas, raw_stable=values(flatten(current)), stable_sha256=digest(current),
                             screened_stable=values(flatten(screened[name])),
                             raw_march_to_opening=changes(march, panels[start]),
                             raw_march_to_stable=changes(march, current))
    geo, geography = it.prepare(istat, list(screened.values()))
    assignments = {}
    for name, current in screened.items():
        no, hydro = compare(current, sites, planning_codes())
        italy = [it.locate(row, *geography) for row in it.italian(current)]
        coverage = it.summarize(italy) if italy else None
        grid = join_grid(cases, name, archive[name], market, italy, no)
        if results[name]["italian_scale_failures"]:
            if italy:
                raise ValueError("Quarantined Italian capacity reached spatial assignment")
            grid["IT"] = None
        results[name].update(italian_locations=coverage, norwegian_hydro=hydro, candidate_bus_checks=grid)
        assignments[name] = dict(NO=no, IT=italy)
    return stable, screened, assignments, results, geo


def build(root, original, cases, march, sites, istat, output):
    from euroenergy.national_inventory import append_inventory

    parent = verified(REPORTS/"source-inventory-additional-national-2026.json", PARENT)
    previous, base = verified_parent(original, parent, "additional_national")
    panels, history, records, index, failures = collect(root, len(approved()["receipts"]))
    if index != approved():
        raise ValueError("Different receipt or source register")
    earlier = march_records(march)
    opening = march_snapshot(march.with_name("snapshots.json"), previous)
    terna = reference(CAPACITY)
    scale = {day: scale_check(data, opening, terna["gross_mw"]) for day, data in panels.items()}
    if (digest(terna) != index["italian_scale_reference_sha256"] or
            [d for d, s in scale.items() if s["quarantine"]] != index["italian_quarantined_dates"]):
        raise ValueError("Different national scale check or quarantine scope")
    stable, screened, assignments, results, geo = compare_windows(
        panels, history, earlier, opening, sites, cases, istat, scale)
    checks = {"raw-snapshots": panels, "raw-stable": stable, "candidate-assignments": assignments,
              "reconciled": {name: {z: {k: v for k, v in rows.items() if not capacity_issues(v)}
                                    for z, rows in case.items() if z[:2] not in results[name]["excluded_countries"]}
                             for name, case in screened.items()}}
    extension = dict(schema_version=1, forecast_eligible=False, dispatch_eligible=False, source=summarize(records),
                     planning_windows_sha256=INDEX_SHA, replay_benchmark_sha256=MARKETS, istat=geo,
                     receipt_chain=index["receipts"], failed_attempts=failures, march_sha256=digest(earlier),
                     march_opening_sha256=digest(opening), italian_reference=terna, italian_scale_checks=scale,
                     excluded_future_versions={day: sum(r["counts"]["future_versions"] for r in records
                                                         if r["implementation_date"] == day) for day in days()},
                     raw_snapshots={day: totals(flatten(data)) for day, data in panels.items()},
                     windows=results, local_digests={key: digest(value) for key, value in checks.items()})
    report = append_inventory(original, output, previous, base, records, extension, "independent_configuration")
    for key, value in checks.items():
        write(output/(key+".json"), value)
        if digest(json.loads((output/(key+".json")).read_bytes())) != extension["local_digests"][key]:
            raise ValueError("Changed configuration export")
    print(report["records"], report["records_sha256"])


if __name__ == "__main__":
    from euroenergy.italian_boundaries import FOLDER

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    tasks = parser.add_subparsers(dest="action", required=True)
    index_parser = tasks.add_parser("index")
    index_parser.add_argument("--attempts", type=int, required=True)
    index_parser.add_argument("--output", type=Path, required=True)
    verify = tasks.add_parser("verify")
    verify.add_argument("--march", type=Path, default=MARCH)
    verify.add_argument("--sites", type=Path, default=SITES)
    verify.add_argument("--istat", type=Path, default=FOLDER)
    for name in ("cases", "original", "output"):
        verify.add_argument("--"+name, type=Path, required=True)
    options = vars(parser.parse_args())
    if options.pop("action") == "index":
        destination = options.pop("output")
        write(destination, collect(**options)[3])
    else:
        build(**options)
