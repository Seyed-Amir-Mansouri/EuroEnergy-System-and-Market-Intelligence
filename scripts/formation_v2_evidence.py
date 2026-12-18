"""Aggregate completed historical G02 comparisons without exporting quotes or raw settlement data."""

import argparse
import json
from math import isclose
from pathlib import Path

from euroenergy.routing_inventory import verified
from euroenergy.validation_archive import write
from scripts.formation_development import file_digest
from scripts.formation_inputs import WEEKS
from scripts.formation_plan import digest
from scripts.formation_selection import NATIONAL, SEASONS
from scripts.formation_v2_cases import EXCLUDED
from scripts.formation_v2_plan import OUTPUT, registered
from scripts.formation_v2_run import recover
from scripts.formation_v2_selection import analyze
from scripts.verify_foundation import BENCH, require


CONTRASTS = {
    "gas_no_carbon": ["gas"], "gas_old": ["gas"], "reservoir_low": ["reservoir", "low_tranche"],
    "reservoir_westbound": ["reservoir", "westbound"],
}


def dynamics_summary(records):
    """Report native cadence separately. Starts concern country/fuel aggregates, never individual machines."""
    result = {}
    for cadence in sorted(set().union(*(row.keys() for row in records))):
        rows = [r[cadence] for r in records if cadence in r]
        sums = {field: sum(row[field] for row in rows) for field in rows[0]}
        n = sums["paired"]
        require(n <= sums["possible"] and sums["hits"]+sums["misses"] == sums["observed_starts"] and
                sums["hits"]+sums["false_alarms"] == sums["modeled_starts"], "Inconsistent change evidence")
        sums["paired_change_mae_mw"] = sums.pop("absolute_change_error_mw")/n if n else None
        sums["paired_change_bias_mw"] = sums.pop("signed_change_error_mw")/n if n else None
        result[cadence] = sums
    return result


def belt_summary(rows):
    result = {}
    for name in ("at_lower", "interior", "at_upper"):
        data = [v[name] for v in rows if v[name]["quarters"]]
        n = sum(row["quarters"] for row in data)
        item = dict(quarters=n)
        for key in ("joint_dk2_mae", "joint_dk2_bias", "joint_mae", "joint_bias"):
            field = key.removeprefix("joint_")
            if field in ("mae", "bias"):
                field = "spread_"+field
            item[field] = sum(v[key]*v["quarters"] for v in data)/n if n else None
        result[name] = item
    require(sum(v["quarters"] for v in result.values()) == len(rows)*672, "Different Great Belt grouping")
    return result


def energy(rows):
    summary = {k: sum(row["total"][k] for row in rows) for k in rows[0]["total"]}
    for k in ("certified_minimum_mwh", "optional_minimum_mwh", "fixed_schedule_relief_mwh", "unexplained_mwh"):
        summary[k] = sum(row[k] for row in rows)
    summary["new_shortage_evidence_required"] = bool(sum(len(row["unexplained_utc"]) for row in rows))
    summary["max_abs_balance_mw"] = max(r["max_abs_balance_mw"] for r in rows)
    summary["maximum_certificate_gap_mw"] = max(r["maximum_certificate_gap_mw"] for r in rows)
    summary["reported_pumping_mwh"] = sum(
        item["separately_reported_pumping_mwh"] or 0. for row in rows for item in row["by_area"].values())
    summary["areas_with_pumping_reports"] = sorted({
        a for row in rows for a, item in row["by_area"].items() if item["separately_reported_pumping_mwh"] is not None})
    require(isclose(summary["certified_minimum_mwh"], summary["optional_minimum_mwh"]+
                    summary["fixed_schedule_relief_mwh"], abs_tol=1e-5), "Boundary accounting mismatch")
    return summary


def losses(group, role):
    row = group["models"][role]
    p, s = row["prices"], row["spreads"]
    return dict(price_mae=p["mae"], price_bias=p["bias"], spread_mae=s["mae"], spread_bias=s["bias"],
                es_mae=row["target_zone_mae"], dk2_mae=row["dk2_mae"], dk_spread_mae=row["dk1_minus_dk2"]["mae"],
                generation_mae_mw=row["generation_mw"]["mae_mw"], exchange_mae_mw=row["exchange_mw"]["mae_mw"],
                negative_hits=p["negative"]["hits"], above_160_hits=p["above_160"]["hits"])


def summarize(name, results, groups, weeks, primary):
    roles = ("national", "joint")
    case, role = ("reservoir", name) if name in roles else (name, "candidate")
    raw = results[case]
    scores = raw["groups"]["regression"]
    full = scores["models"][role]
    periods = {}
    for period, group in raw["groups"].items():
        if period == "regression":
            continue
        if not group:
            periods[period] = None
            continue
        periods[period] = dict(weeks=group["weeks"], **losses(group, role))
        if role == "candidate":
            periods[period].update(zone_flags=group["samples"]["all"]["flagged_zones"],
                                   spread_flags=group["samples"]["all"]["flagged_spreads"])
    weekly = {}
    for k in WEEKS:
        row = weeks[k]
        source = row["cases"][case]["all"]["models"][role]
        weekly[k] = dict(price_mae=source["prices"]["mae"], spread_mae=source["spreads"]["mae"],
                         solve_seconds=row["physical"][name]["solve_seconds"])
        if role == "candidate":
            weekly[k].update(raw["weekly_warnings"][k])
    focus = [weeks[k] for k in primary]
    view = groups[case]["regression"]["samples"]["all"]["models"][role]
    item = dict(regression=full, other_periods=periods, weekly=weekly,
                clean_price_mae=scores["samples"]["clean"]["price_mae"][role],
                by_zone={z: dict(mae=r["mae"], bias=r["bias"], count=r["count"]) for z, r in view["by_zone"].items()},
                by_spread={b: dict(mae=r["mae"], count=r["count"]) for b, r in view["by_border"].items()},
                energy=energy([r["physical"][name] for r in focus]),
                changes=dynamics_summary([r["dynamics"][name] for r in focus]))
    if name != "national":
        item["great_belt"] = belt_summary([r["belt"][name] for r in focus])
        item["tail_counts"] = {k: sum(r["events"][name][k] for r in focus)
                               for k in focus[0]["events"][name] if k != "max_available_offer_eur_per_mwh"}
    if role == "candidate":
        item.update(screen=raw["screen"], selection_scope=raw["selection_scope"],
                    zone_warnings=scores["zones_above_threshold"], spread_warnings=scores["spreads_above_threshold"])
    return item


def summarize_run(folder, report):
    plan, proof = registered()
    frozen, completed, weeks = recover(folder)
    require(frozen["configuration_sha256"] == proof["configuration_sha256"] and frozen["excluded"] == EXCLUDED
            and frozen["plan_sha256"] == proof["plan_sha256"], "Wrong freeze")
    historical = verified(BENCH/"formation-matched-v1.json", plan["evidence"]["matched"])
    certificates = verified(BENCH/"formation-shortage-v1.json", plan["evidence"]["shortage"])
    for key in WEEKS:
        for role, old in (("national", NATIONAL), ("joint", "joint")):
            previous = certificates["by_week"][key][old]
            replay = weeks[key]["physical"][role]
            for field, check in (("minimum_mwh", "certified_minimum_mwh"),
                                 ("optional_minimum_mwh", "optional_minimum_mwh"),
                                 ("maximum_relief_mwh", "fixed_schedule_relief_mwh")):
                require(isclose(previous[field], replay[check], rel_tol=0, abs_tol=1e-5),
                        f"Different physical minimum for {role} in {key}")
    groups, results = analyze(weeks, plan, proof, historical)
    results["run"] = completed
    require(digest(results) == digest(json.loads((report/"results.json").read_bytes())) and
            digest(groups) == digest(json.loads((report/"groups.json").read_bytes())), "Report did not reproduce")
    rows = results["results"]
    names = ["national", "joint", *sorted(rows)]
    cases = {name: summarize(name, rows, groups, weeks, plan["weeks"]) for name in names}
    contrasts = {}
    for key in rows:
        current = losses(rows[key]["groups"]["regression"], "candidate")
        for parent in ["joint", *CONTRASTS.get(key, [])]:
            control = (losses(rows[key]["groups"]["regression"], parent) if parent == "joint"
                       else losses(rows[parent]["groups"]["regression"], "candidate"))
            contrasts[f"{key} minus {parent}"] = {k: v-control[k] for k, v in current.items()}
    for key in ("national", "joint", "reservoir"):
        old = historical["groups"]["regression"]["models"]["candidate" if key == "reservoir" else key]
        require(all(isclose(cases[key]["energy"][k], old["physical"][k], abs_tol=1e-5)
                    for k in ("unserved_mwh", "artificial_supply_mwh", "artificial_absorption_mwh",
                              "unexplained_mwh")), "Physical controls changed")
    coverage = {}
    for period, group in rows["reservoir"]["groups"].items():
        if not group:
            coverage[period] = None
            continue
        model = group["models"]["joint"]
        coverage[period] = dict(weeks=group["weeks"], prices=model["prices"]["count"],
                                spreads=model["spreads"]["count"], native=group["coverage"],
                                per_zone_quarters={k: s["quarters"] for k, s in group["samples"].items()})
    return dict(schema_version=2, evidence="known 2026 weeks only", plan_sha256=proof["plan_sha256"],
                report_sha256=file_digest(report/"results.json"), run=completed, cases=cases,
                role_count=len(names), total_solves=672*len(names)*len(weeks),
                private_groups_sha256=results["groups_sha256"], summary_script_sha256=file_digest(Path(__file__)),
                primary=plan["weeks"], seasons=SEASONS, separate_check=plan["separate_check"],
                units=dict(prices="EUR/MWh", dispatch="MW", changes="MW per native step",
                           energy="MWh unless labeled otherwise", time="seconds"),
                signed_spread="DK1 minus DK2", bias="simulated minus observed",
                scope="Equal weekly MAEs. Event counts and adjacent native changes pooled by cadence.",
                coverage=coverage, excluded=EXCLUDED, contrasts=contrasts, decision=results["decision"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--solve", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    require(all(p.parent.resolve() == OUTPUT.resolve() for p in (args.solve, args.report, args.output))
            and not args.output.exists(), "Use a fresh v2 evidence path")
    evidence = summarize_run(args.solve, args.report)
    write(args.output, evidence)
    print(evidence["total_solves"], "verified solves", file_digest(args.output))
