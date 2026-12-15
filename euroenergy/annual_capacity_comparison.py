"""Cross-check control areas, bidding zones and dated production registers without filling missing units."""

from collections import Counter, defaultdict

from euroenergy.source_contract import digest
from euroenergy.zone_configuration import capacity_issues
from euroenergy.zone_configuration_sources import ZONES


def zone_comparison(control, panels, country):
    """Compare zone sums for A68 and exact identifiers for A71. Never add duplicate scopes."""
    zones = [z for z in ZONES if z.startswith(country)]
    totals = defaultdict(list)
    listings, conflicts = {}, {}
    for z in zones:
        if "A68" in panels[z]:
            if panels[z]["A68"]["conflicts"]:
                raise ValueError("Unresolved annual aggregate duplicates")
            for technology, row in panels[z]["A68"]["records"].items():
                totals[technology].append(row["net_mw"])
        if "A71" in panels[z]:
            table = panels[z]["A71"]
            if (set(listings) | set(conflicts)).intersection(set(table["records"]) | set(table["conflicts"])):
                raise ValueError("Production unit EIC repeated across bidding zones")
            listings.update(table["records"])
            conflicts.update(table["conflicts"])
    missing = {doc: [z for z in zones if doc not in panels[z]] for doc in ("A68", "A71")}
    c = control["A71"]
    covered = {k: v for k, v in c["records"].items() if v["zone"] not in missing["A71"]}
    conflict_scope = {k: v for k, v in c["conflicts"].items()
                      if all(r["zone"] not in missing["A71"] for r in v)}
    mismatch = sum(listings.get(k) != covered.get(k) for k in set(listings) | set(covered))
    aggregate = control.get("A68")
    result = dict(zones=zones, missing=missing, aggregate_control_mw=None, sum_zonal_aggregate_mw=None,
                  retained_production_units=c["counts"]["retained"], listed_mw=c["counts"]["net_mw"],
                  listed_under_100_mw=sum(r["net_mw"] < 100 for r in c["records"].values()),
                  repeated_rows=c["counts"]["duplicate_rows"], excluded_prior_year=c["counts"]["prior_year"],
                  ambiguous_production_units=c["counts"]["conflicts"], covered_production_units=len(covered),
                  individual_disagreements=mismatch, conflict_lists_agree=conflicts == conflict_scope,
                  aggregate_by_type_differences_mw=None)
    if mismatch or conflicts != conflict_scope:
        raise ValueError("Different production unit or conflict in overlapping annual scopes")
    if aggregate is not None:
        if aggregate["conflicts"]:
            raise ValueError("Conflicting control area totals")
        result["aggregate_control_mw"] = aggregate["counts"]["net_mw"]
    if not missing["A68"]:
        by_type = {k: round(sum(v), 6) for k, v in sorted(totals.items())}
        result["sum_zonal_aggregate_mw"] = round(sum(by_type.values()), 6)
        result["zonal_aggregate_by_type_mw"] = by_type
        if aggregate is not None:
            reported = aggregate["records"]
            result["types_only_in_control"] = sorted(set(reported)-set(by_type))
            result["types_only_in_zones"] = sorted(set(by_type)-set(reported))
            result["aggregate_by_type_differences_mw"] = {
                k: round(by_type[k]-reported[k]["net_mw"], 6)
                for k in sorted(set(reported) & set(by_type))}
    return result


def compare_resource(annual, dated):
    fields = (("net_mw", "capacity_mw"), ("name", "resource_name"), ("zone", "zone"), ("zone_eic", "zone_eic"),
              ("technology", "technology"), ("voltage_kv", "voltage_kv"), ("resource_eic", "resource_eic"))
    return [k for k, v in fields if annual[k] != dated[v]]


def linkage(register, controls):
    """An exact positive annual facility match is separate from individual machine evidence."""
    links, seen = {}, set()
    for zone, entries in register.items():
        annual = controls[zone[:2]]["A71"]
        for key, row in entries.items():
            if key in seen or key != row["resource_eic"] or row["zone"] != zone:
                raise ValueError("Ambiguous dated facility record")
            seen.add(key)
            rated = annual["records"].get(key)
            issues = capacity_issues(row)
            found, differences, scale = False, [], False
            if key in annual["conflicts"]:
                kind = "conflicting_annual_records"
            elif rated is None:
                kind = "no_annual_record"
            else:
                found = True
                differences = compare_resource(rated, row)
                scale = rated["net_mw"] > 0 and row["capacity_mw"] == 1000*rated["net_mw"]
                if differences:
                    kind = "different_attributes"
                elif not rated["net_mw"]:
                    kind = "zero_rating"
                else:
                    kind = "facility_only" if issues else "facility_and_units_reconciled"
            links[key] = dict(resource_eic=key, zone=zone, annual_record=found, discrepancies=differences,
                              exact_positive=kind in {"facility_only", "facility_and_units_reconciled"},
                              status=kind, annual_net_mw=rated["net_mw"] if found else None, flags=issues,
                              reported_parent_mw=row["capacity_mw"], exactly_thousandfold=scale,
                              dispatch_eligible=False, forecast_eligible=False)
    return links


def totals(entries):
    counts = Counter(item["status"] for item in entries)
    agree = [item for item in entries if item["exact_positive"]]
    facility = [item for item in agree if item["status"] == "facility_only"]
    differences = Counter(field for item in entries for field in item["discrepancies"])
    return dict(resources=len(entries), by_status=dict(sorted(counts.items())), exact_positive=len(agree),
                exact_positive_mw=round(sum(item["annual_net_mw"] for item in agree), 6),
                without_reconciled_units=len(facility),
                without_reconciled_units_mw=round(sum(item["annual_net_mw"] for item in facility), 6),
                exactly_thousandfold=sum(item["exactly_thousandfold"] for item in entries),
                discrepancies=dict(sorted(differences.items())))


def dated_comparison(register, controls):
    links = linkage(register, controls)
    rows = list(links.values())
    result = dict(totals(rows), links_sha256=digest(links))
    result["by_zone"] = {zone: totals([item for item in rows if item["zone"] == zone]) for zone in ZONES}
    return result, links
