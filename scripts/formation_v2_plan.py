"""Check the G02 development registration and optionally compare a fresh two-control replay."""

import argparse
from collections import Counter
from datetime import timedelta
import json
from math import isfinite
from pathlib import Path

from euroenergy.price_drivers import PRICE
from euroenergy.routing_inventory import verified
from euroenergy.validation_archive import write
from scripts.formation_development import file_digest
from scripts.formation_inputs import BASE, WEEKS
from scripts.formation_plan import digest
from scripts.formation_reproduction import CHOICE, FROZEN, nomination, verify_trees
from scripts.register_validation import design
from scripts.validation_controls import development_window
from scripts.verify_foundation import BENCH, require


PLAN = Path("data/validation/formation-development-v2.json")
SHA = "b3e493f6234895b96e98cd410c4833302c9407d7b7fbedde0e432e2316e754ff"
OUTPUT = BASE / "g02-v2"
ORIGINAL = BASE / "g02"
WEEK = timedelta(days=7)


def configurations(plan):
    """Pin contrasts, including diagnostic cases, to the full protocol."""
    options = plan["alternatives"]
    cases = plan["experiments"]
    counts = Counter(v["module"] for v in options.values())
    require(counts and max(counts.values()) <= design()["selection"]["max_alternatives_per_module"],
            "Unbounded module")
    require(all(v["method"].strip() and v["reason"].strip() and
                v["purpose"] in {"selection", "diagnostic", "conditional", "reference"}
                for v in options.values()), "Missing alternative rationale or status")
    require(set(plan["eligible"]) <= set(cases) and len(plan["eligible"]) == len(set(plan["eligible"])),
            "Invalid candidate list")
    result = {}
    for case, names in cases.items():
        require(names and set(names) <= set(options) and
                len({options[k]["module"] for k in names}) == len(names), "Invalid experiment")
        if case in plan["eligible"]:
            purposes = {options[k]["purpose"] for k in names}
            require("diagnostic" not in purposes and purposes != {"reference"}, "Ineligible experiment")
        result[case] = digest({"protocol": digest(plan), "mechanisms": names})
    require(len(set(result.values())) == len(cases) and
            {k for names in cases.values() for k in names} == set(options), "Duplicate or omitted experiment")
    return result


def clocks(plan, baseline, dependencies, frozen):
    spec = design()
    require(plan["weeks"] == list(WEEKS[1:]) and plan["separate_check"] == WEEKS[0] and
            all(set(table) == set(WEEKS) for table in (baseline, dependencies, frozen, plan["start_dates_utc"])),
            "Different historical weeks")
    windows = {}
    for key in WEEKS:
        row, audit = baseline[key], dependencies[key]
        prior, end = development_window(row["calibration_start"], row["end_exclusive"], spec)
        start, _ = development_window(row["start"], row["end_exclusive"], spec)
        require(start-prior == end-start == WEEK and start.weekday() == 0 and
                start.isoformat() == plan["start_dates_utc"][key]+"T00:00:00+00:00" == audit["start_utc"],
                "Different prior or delivery clock")
        require(row["manifest_sha256"] == audit["source_manifest_sha256"] and
                row["comparison_sha256"] == audit["comparison_sha256"] == frozen[key]["comparison_sha256"],
                "Historical input or comparison mismatch")
        windows[key] = {k: row[k] for k in ("calibration_start", "start", "end_exclusive",
                                           "manifest_sha256", "comparison_sha256")}
    return windows


def registered():
    """Only read pinned registrations and published historical summaries here."""
    plan = verified(PLAN, SHA)
    spec = design()
    evidence = plan["evidence"]
    frozen = nomination()
    require(not plan["trial_access"] and not plan["production_change"] and plan["output_root"] == OUTPUT.as_posix()
            and plan["prior_nomination"] == CHOICE and evidence["nomination"] == FROZEN
            and evidence["design"] == frozen["design_sha256"] and evidence["original_plan"] == frozen["registration_sha256"]
            and evidence["baseline"] == spec["baseline_sha256"], "Historical study drift")
    baseline = verified(BENCH/"validation-baseline-v1.json", evidence["baseline"])
    audit = {k: verified(BENCH/f"formation-{k}-v1.json", evidence[k])
             for k in ("dependencies", "matched", "sources", "native", "shortage")}
    windows = clocks(plan, baseline["windows"], audit["dependencies"]["weeks"], frozen["windows"])
    group = audit["matched"]["groups"]["regression"]
    coverage = group["coverage"]
    paired = group["models"]["joint"]
    counts = plan["denominators"]
    require(group["samples"]["all"]["quarters"] == counts["regression_quarters"] == 672*len(plan["weeks"])
            and counts["zones"] == spec["coverage"]["price_zones"]
            and counts["spreads"] == spec["coverage"]["domestic_spreads"]
            and counts["commercial_corridors"] == spec["coverage"]["free_commercial_corridors"]
            and counts["prices"] == paired["prices"]["count"] == counts["regression_quarters"]*counts["zones"]
            and counts["spread_observations"] == paired["spreads"]["count"] == counts["regression_quarters"]*counts["spreads"]
            and counts["free_exchanges"] == coverage["free_exchange"]["paired"] == counts["regression_quarters"]*counts["commercial_corridors"]
            and counts["native_generation_expected"] == coverage["generation"]["expected"]
            and counts["native_generation_paired"] == coverage["generation"]["paired"], "Denominators changed")
    return plan, dict(plan_sha256=SHA, configuration_sha256=configurations(plan), windows=windows)


def check_controls(result, expected, plan, windows):
    """Wall time is variable. All pinned numerical and structural results must recur."""
    seconds = {}
    totals = Counter()
    require(set(result["weeks"]) == set(windows) == set(WEEKS), "Incomplete control panel")
    for week, runs in result["weeks"].items():
        require(set(runs) == set(plan["controls"]), "Missing or unexpected control")
        seconds[week] = {}
        for role, run in runs.items():
            elapsed = run["clearing_seconds"]
            require(type(elapsed) in (float, int) and isfinite(elapsed) and elapsed > 0, "Invalid runtime")
            seconds[week][role] = elapsed
            require(run["areas"] == plan["controls"][role] and run["quarters"] == 672 and
                    run["comparison_sha256"] == windows[week]["comparison_sha256"], "Different control inputs")
            tol = plan["tolerance"]
            for field, error in run["maximum_absolute_differences"].items():
                require(0 <= error <= tol["price_eur_per_mwh" if field == PRICE else "power_mw"],
                        f"Control tolerance exceeded for {field}")
                totals[field] = max(totals[field], error)

    def untimed(report):
        return dict(report, weeks={week: {role: {k: v for k, v in run.items() if k != "clearing_seconds"}
                                          for role, run in runs.items()} for week, runs in report["weeks"].items()})

    require(untimed(result) == untimed(expected), "Control evidence changed")
    return dict(clearing_seconds=seconds, maximum_absolute_differences=dict(totals),
                solves=672*len(windows)*len(plan["controls"]), untimed_sha256=digest(untimed(result)))


def preflight(folder):
    plan, record = registered()
    require(folder.parent.resolve() == OUTPUT.resolve(), "Use a dedicated v2 run directory")
    sources = verify_trees(nomination())
    clearing = folder/"clearing.json"
    expected = verified(ORIGINAL/"clearing-01.json", plan["evidence"]["reference_clearing"])
    result = json.loads(clearing.read_bytes())
    proof = check_controls(result, expected, plan, record["windows"])
    trees = {k: {field: tree[field] for field in ("commit", "source_sha256")} for k, tree in sources.items()}
    return dict(record, use="historical_control_reproduction_only", trial_access=False, trees=trees,
                control_sha256=file_digest(clearing), verification=proof)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--controls", type=Path, help="Directory holding the new clearing.json")
    args = parser.parse_args()
    if args.controls:
        record = preflight(args.controls)
        write(args.controls/"verified.json", record)
        print(digest(record), record["verification"]["solves"], "verified solves")
    else:
        print(json.dumps(registered()[1], indent=2))
