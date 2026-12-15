"""Verify the published data foundation evidence offline, without opening forecast or licensed source data."""

import argparse
from collections import Counter
from datetime import datetime, timedelta
import hashlib
import json
from math import isclose
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT/"docs"/"benchmarks"
OUTPUT = "foundation-evidence-2026.json"
FAMILIES = {
    "prices": ["day_ahead_price"], "demand": ["actual_load", "day_ahead_load_forecast"],
    "generation": ["actual_generation_by_unit", "actual_generation_by_type", "registered_generation_capacity"],
    "renewables": ["renewable_capacity_factor"],
    "weather": ["gfs_shortwave_w_per_m2", "gfs_temperature_c", "gfs_wind_speed_cubed"],
    "outages": ["outage_available_capacity"], "storage": ["storage_charge", "storage_discharge", "storage_energy"],
    "fuel": ["gas_day_index", "fuel_price"], "carbon": ["eua_primary_auction_price", "carbon_price"],
    "capacity": ["day_ahead_offered_capacity"], "schedules": ["day_ahead_schedule"],
    "meters": ["metered_physical_flow"],
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def close(x, y, tolerance=1e-6):
    return isclose(x, y, abs_tol=tolerance, rel_tol=0)


def document(root, name, hashes):
    raw = (root/(name+".json")).read_bytes().replace(b"\r\n", b"\n")
    hashes[name] = hashlib.sha256(raw).hexdigest()
    return json.loads(raw)


def provenance(current, previous):
    counts = current["records_by_field"]
    add = current["extension"]["documents"]
    require(current["forecast_eligible_records"] == 0 and not current["extension"]["dispatch_eligible"]
            and current["schema"] == previous["schema"] == add["schema"] == "euroenergy.source/1"
            and current["records"] == sum(counts.values()) == previous["records"]+add["records"]
            and previous["records"] == current["unchanged_records"]
            and current["extension"]["preceding_records_sha256"] == previous["records_sha256"]
            and Counter(previous["records_by_field"])+Counter(add["records_by_field"]) == Counter(counts),
            "Inconsistent source inventory or eligibility")
    selected = {family: {key: counts.get(key, 0) for key in fields} for family, fields in FAMILIES.items()}
    require(all(n > 0 for group in selected.values() for n in group.values()), "Missing source family")
    return dict(schema=current["schema"], records=current["records"], records_sha256=current["records_sha256"],
                forecast_eligible_records=0, selected_field_counts=selected)


def registers(extension, market, dates):
    windows = extension["windows"]
    require(set(windows) == set(dates["windows"])
            and extension["replay_benchmark_sha256"] == market["benchmark_sha256"]["planning-independent-replays-2026"]
            and extension["planning_windows_sha256"] == dates["registry_sha256"], "Different registry dates")
    counts = Counter()
    excluded = []
    for name, row in windows.items():
        opening = datetime.fromisoformat(dates["windows"][name]["start"]).date()
        require(row["opening_date"] == opening.isoformat()
                and row["calibration_date"] == (opening-timedelta(days=7)).isoformat()
                and row["end_exclusive"] == (opening+timedelta(days=7)).isoformat(), "Wrong registry chronology")
        if row["italian_scale_failures"]:
            require(row["excluded_countries"] == ["IT"], "Inconsistent Italian capacity screening")
            excluded.extend(row["italian_scale_failures"])
        for zone, entry in market["areas"].items():
            if entry["split_market"] is None:
                continue
            actual = entry["split_market"]["independent_weeks"][name]
            quarantine = zone[:2] in row["excluded_countries"]
            require(actual["excluded_scale"] == quarantine and (actual["screened_register"] is None) == quarantine,
                    "Unscreened capacity or missing register")
        panel = row["screened_opening_comparison"]
        require(panel["march"]["target"] == panel["preceding_week"]["target"], "Different facility populations")
        counts["opening_records"] += panel["march"]["target"]
        for vintage in ("march", "preceding_week"):
            record = panel[vintage]
            require(record["target"] == record["identical"]+record["revised"]+record["missing"],
                    "Inconsistent facility match counts")
            counts[vintage+"_matches"] += record["identical"]
    return dict(counts, excluded_italian_snapshot_dates=sorted(excluded))


def locations(cohorts, data, areas):
    require(cohorts == data["cohorts"] and not data["forecast_eligible"] and not data["dispatch_eligible"]
            and data["confirmed_injection_buses"] == 0, "Inconsistent connection evidence")
    for record in cohorts.values():
        for key in ("records", "mw"):
            total = record["population"][key]
            require(total > 0 and 0 <= record["mapped"][key] <= total
                    and close(sum(r[key] for r in record["bus_evidence"].values()), total)
                    and close(record["mapped"][key]+record["bus_evidence"]["unresolved"][key], total),
                    "Inconsistent asset or capacity coverage")
    for key, field in (("population", "asset_records"), ("mapped", "candidate_assignments")):
        require(sum(c[key]["records"] for c in cohorts.values()) == data[field], "Mismatched asset count")
    demand = data["demand"]
    require(set(demand) == {f"NO{n}" for n in range(1, 6)}, "Missing Norwegian demand zone")
    for zone, row in demand.items():
        require(areas[zone]["split_market"]["norway_demand_proxy"] == row
                and 0 <= row["applied_proxy_mwh"] <= row["served_mwh"]
                and close(row["applied_proxy_mwh"]+row["fallback_mwh"], row["served_mwh"]),
                "Unbalanced Norwegian demand allocation")
    return dict(assets=data["asset_records"], candidates=data["candidate_assignments"],
                candidate_buses=data["distinct_candidate_buses"], confirmed_injection_buses=0,
                cohorts={k: {field: r[field] for field in ("population", "mapped", "mw_basis", "bus_evidence")}
                         for k, r in cohorts.items()},
                norwegian_demand={k: sum(row[k] for row in demand.values())
                                  for k in ("sites", "applied_proxy_mwh", "fallback_mwh", "served_mwh")})


def geography(market, dates, planning):
    areas = market["areas"]
    counts = Counter(v["march_price_status"] for v in areas.values() if v["price_catalogued"])
    require(counts == market["price_catalog_counts"] and sum(counts.values()) == 50, "Different price coverage")
    assignment = planning["continuous"]["assignment"]
    lookup = assignment["bidding_zone_to_node"]
    require(len(lookup) == len(set(lookup.values())) == 18
            and dates["planning_identity_sha256"] == assignment["canonical_sha256"]
            and market["planning_windows_sha256"] == dates["registry_sha256"]
            and dates["original_columns_equal"] and not dates["forecast_eligible"], "Different planning identity")
    for zone, target in lookup.items():
        region = planning["nodes"][target]
        split = areas[zone]["split_market"]
        require(split["planning_reference"] == target and region["zone_reference"] == zone
                and split["planning_status"] == "inferred_reference"
                and set(split["independent_weeks"]) == set(dates["windows"])
                and len(split["connected_phases"]) == 6 and split["connected_phases"] == region["connected_phases"]
                and close(split["reference_scenario_unserved_mwh"], region["unserved_mwh"]),
                f"Different planning reference for {zone}")
    return dict(march_price_status=dict(counts), outside_catalog=sorted(k for k, v in areas.items()
                if not v["price_catalogued"]), inferred_planning_links=lookup, phases=assignment["planning_phase_starts"])


def history(market, dispatch, dates, grid, drivers, old):
    weeks = set(dates["windows"])
    require(len(weeks) == 5 and set(market["windows"]) == weeks | {"march"}
            and set(dispatch["market_weeks"]) == weeks and not market["forecast_eligible"]
            and not dispatch["forecast_eligible"], "Unmatched historical comparison")
    seen = set()
    for name, row in market["windows"].items():
        start, stop = (datetime.fromisoformat(row[k]) for k in ("start", "end_exclusive"))
        stamps = {start+timedelta(minutes=15*i) for i in range(672)}
        source = dispatch["sources"][name]
        require(stop-start == timedelta(days=7) and start.utcoffset() == timedelta(0)
                and row["quarters"] == 672 and seen.isdisjoint(stamps)
                and all(row[k] == source[k] for k in ("start", "end_exclusive", "comparison_sha256")),
                "Different or overlapping study windows")
        seen.update(stamps)
        if name != "march":
            audit = dates["windows"][name]
            require(row["comparison_sha256"] == audit["original_comparison_sha256"]
                    and all(row[k] == audit[k] for k in ("start", "end_exclusive", "quarters")), "Changed joint study")
    require(dates["quarters"] == 3360 and all(count == sum(w["tables"][key]["rows"] for w in dates["windows"].values())
            for key, count in dates["rows"].items()), "Incomplete dated replay")
    for stage, names in (("development", ["march"]), ("independent", sorted(weeks))):
        for sample, field in (("all", "quarters"), ("common_without_diagnostics", "common_quarters")):
            metrics = market[stage][sample]
            n = sum(market["windows"][name][field] for name in names)
            for key, width in (("price_eur_per_mwh", 38), ("spread_eur_per_mwh", 17), ("free_commercial_exchange", 27)):
                require(metrics[key]["count"] == width*n, "Invalid market denominator")
            for key, score in dispatch[stage][sample].items():
                require(score["count"] == metrics[key]["count"] and all(
                    close(score[case]["mae_mw"], metrics[key][case]) for case in ("national", "joint")),
                    "Mismatched source and market errors")
    require(market["windows"]["march"]["start"] == "2026-03-23T00:00:00+00:00"
            and market["windows"]["march"]["comparison_sha256"] == drivers["march_comparison_sha256"]
            and not drivers["forecast_eligible"] and drivers["quarters"] == 672 and drivers["areas"] == 47
            and set(drivers["cases"]) == set(old["cases"]) and len(old["cases"]) == 14
            and drivers["certified_market_intervals"] == len(old["cases"])*672
            and old["verified_price_cells"] == 33*672*len(old["cases"])
            and max(r["max_balance_error_mw"] for r in drivers["cases"].values()) < 1e-5
            and close(drivers["cases"]["baseline"]["unserved_mwh"], market["development"]["unserved_mwh"]["joint"]),
            "Different March price driver studies")
    require(set(dispatch["physical_weeks"]) == set(grid["independent_windows"]) == {"july", "november"},
            "Unmatched meter periods")
    meters = {}
    for country, record in dispatch["physical_meters"]["all"].items():
        minutes = record["native_minutes"]
        require(minutes == (60 if country == "DK" else 15), "Incorrect meter clock")
        for cut, row in record["by_cut"].items():
            for case, label in (("national-eur", "national"), ("joint", "joint")):
                reports = [w["meters"][country]["scores_mw"][cut]["runs"][case]["all"]
                           for w in grid["independent_windows"].values()]
                require(sum(r["count"] for r in reports) == row["count"] == 2*672*15//minutes
                        and close(sum(r["count"]*r["mae"] for r in reports)/row["count"], row[label]["mae_mw"]),
                        "Inconsistent pooled meter scores")
            meters[cut] = dict(native_minutes=minutes, readings=row["count"], mae_change_mw=row["mae_change_mw"])
    require(len(meters) == 13, "Missing metered link or terminal")
    return dict(march_quarters=672, independent_quarters=dates["quarters"], unchanged_rows=dates["rows"],
                joint_price_driver_solves=drivers["certified_market_intervals"], metered_cuts_and_terminals=meters,
                independent={k: v for k, v in market["independent"]["all"].items() if not k.startswith("by_")},
                totals={k: v for k, v in market["independent"].items() if k not in ("all", "common_without_diagnostics")})


def forecast(preflight, observed):
    first = datetime.fromisoformat(preflight["pre_holdout_model_selection"]["holdout_start_utc"])
    stop = datetime.fromisoformat(preflight["end_exclusive_utc"])
    require(preflight["area"] == observed["area"] == "DE-LU" and preflight["ready"] is False
            and preflight["evaluation_price_intervals"] is None and preflight["expected_intervals"] == 12476
            and first.isoformat() == "2026-04-12T22:00:00+00:00" and stop-first == timedelta(days=28)
            and preflight["minimum_lead_minutes"] == 60 and preflight["issues"],
            "Forecast preflight has changed. Review separately before evaluating any prices")
    require(observed["usage"] == "prospective_observation_only" and observed["native_minutes"] == 15
            and observed["matched_quarters"] == observed["expected_quarters"] == 192
            and datetime.fromisoformat(observed["as_of_utc"]) > stop
            and all(observed[k] is False for k in ("actual_auction_closure_verified", "original_publication_verified",
                                                  "complete_revision_history")), "Prospective evidence misclassified")
    return dict(preflight_passed=False, holdout="sealed", holdout_quarters=(stop-first)//timedelta(minutes=15),
                holdout_start_utc=first.isoformat(), end_exclusive_utc=stop.isoformat(), scored_quarters=0,
                required_mae_at_most_eur_per_mwh=25, require_strict_wins_over_persistence_hours=[24, 168],
                missing_closure_delivery_range_inclusive=["2026-01-01", "2026-05-10"],
                missing_price_history_delivery_range_inclusive=["2025-12-25", "2026-05-10"],
                prospective_matched_quarters=observed["matched_quarters"], prospective_as_of=observed["as_of_utc"])


def scenarios(planning, baseline, revised, comparison, hours, hashes):
    control, total = planning["continuous"], hours["all_days"]
    require(comparison["complete_horizon"] and hours["complete_horizon"] and baseline["matching_prior_physical_audit"]
            and revised["planning_assignment"] == control["assignment"]
            and len(total["regions"]) == control["areas"] == revised["areas"] == 120
            and sum(v["quarters"] for v in planning["by_phase"].values()) == 844224
            and comparison["control_sha256"] == control["scenario_sha256"] == baseline["configuration_sha256"]
            and comparison["split_sha256"] == revised["configuration_sha256"]
            and control["index_sha256"] == revised["index_sha256"] == baseline["index_sha256"]
            and baseline["archive_sha256"] == control["archive_sha256"], "Unmatched scenario files or geography")
    for record in (control, baseline, revised, comparison, total):
        require(record["start"] == "2026-12-03T23:00:00+00:00" and record["quarters"] == 844224
                and record["end_exclusive"] == "2050-12-31T23:00:00+00:00", "Different simulation period")
    for label, audit in (("control", baseline), ("split", revised)):
        require(hours[label+"_files"] == {"scenario_windows.zip": audit["archive_sha256"],
                                         "window_index.csv": audit["index_sha256"]}
                and audit["committed_windows"] == 8794 and audit["storage_units"] == 141
                and max(value for name, value in audit.items() if name.startswith("max_")) < 1e-5
                and not any(audit["market_artificial_mwh"].values())
                and comparison[label]["artificial_supply_mwh"] == comparison[label]["artificial_absorption_mwh"] == 0
                and comparison[label]["unserved_mwh"] == total[label]["unserved_mwh"]
                and close(total[label]["unserved_mwh"], audit["market_unserved_mwh"], .00051),
                f"Inconsistent physical audit for {label}")
    checks = hours["prefix_checks"]
    require([check["days"] for check in checks] == [180, 731, 2557, 3653, 4397, 5479, 7305, 8794]
            and len(hours["annual"]) == 25 and sum(a["quarters"] for a in hours["annual"]) == 844224
            and close(total["unserved_change_mwh"], revised["market_unserved_mwh"]-control["unserved_mwh"], .00051)
            and close(total["quarter_price_difference_eur_per_mwh"], comparison["mean_absolute_price_change_eur_per_mwh"]),
            "Unmatched full-horizon comparison")
    for check in checks:
        n = check["days"]
        name = f"closed-loop-first-{n}-days" if n != 8794 else "closed-loop-all-8794-days"
        require(check["benchmark_sha256"] == hashes[name] and check["area_durations_identical"]
                and check["maximum_mwh_error"] <= .00051 and check["maximum_price_difference_error"] <= .00000051,
                "Unverified storage comparison")
    return dict(quarters=total["quarters"], planning_areas=control["areas"], control=total["control"],
                split=total["split"], unserved_change_mwh=total["unserved_change_mwh"], artificial_balance_mwh=0,
                mean_absolute_price_change_eur_per_mwh=total["quarter_price_difference_eur_per_mwh"],
                interpretation="conditional_simulations", price_and_adequacy_calibration_verified=False)


def assess(root=BENCH):
    hashes = {}

    def read(name):
        return document(root, name, hashes)

    market = read("european-evidence-2026")
    dispatch = read("european-dispatch-2026")
    grid = read("independent-replay-2026")
    require(dispatch["market_evidence_sha256"] == hashes["european-evidence-2026"]
            and dispatch["meter_evidence_sha256"] == hashes["independent-replay-2026"], "Different evidence versions")
    sources = {}
    for key, expected in market["benchmark_sha256"].items():
        require(key.isascii() and key.replace("-", "").isalnum(), "Invalid benchmark name")
        sources[key] = read(key)
        require(hashes[key] == expected, f"Different linked evidence for {key}")
    dates = sources["planning-independent-replays-2026"]
    planning = sources["planning-bridge-2026-2050"]
    original = read("replay-compatibility-2026")
    for n in (180, 731, 2557, 3653, 4397, 5479, 7305):
        read(f"closed-loop-first-{n}-days")
    return dict(
        schema_version=1, scope="verification_of_versioned_reports", pilot_release_verified=False,
        provenance=provenance(sources["source-inventory-annual-capacity-2026"],
                              sources["source-inventory-independent-configuration-2026"]),
        geography=geography(market, dates, planning),
        dated_registers=registers(sources["source-inventory-independent-configuration-2026"]["extension"], market, dates),
        assignments=locations(market["five_country_candidate_coverage"],
                              sources["march-2026-transformer-groups"], market["areas"]),
        historical_reconstruction=history(market, dispatch, dates, grid, read("march-2026-joint-price-drivers"),
                                          original["price_drivers"]),
        forecast=forecast(read("de-lu-input-readiness-2026-12-14"), read("de-lu-prospective-as-of-2026-12-15T121230Z")),
        scenarios=scenarios(planning, original["continuous_archive"], read("closed-loop-audit-2050"),
                            read("closed-loop-all-8794-days"), read("closed-loop-hours-8794"), hashes),
        benchmark_sha256=hashes)


def verify(root=BENCH):
    result = assess(root)
    require(result == json.loads((root/OUTPUT).read_bytes()), "Published evidence differs from the checked reports")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Build a new evidence summary in a fresh file")
    args = parser.parse_args()
    if args.output:
        summary = assess()
        with args.output.open("x", encoding="utf-8", newline="\n") as out:
            json.dump(summary, out, sort_keys=True, indent=2, allow_nan=False)
            out.write("\n")
    else:
        summary = verify()
    print(len(summary["benchmark_sha256"]), "reports agree. Forecast holdout sealed. Pilot release unverified.")
