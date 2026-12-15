"""Run one predeclared historical experiment or compare all its audited controls offline."""

import argparse
from pathlib import Path
import time

from euroenergy.european_comparison import compare_europe
from euroenergy.independent_panel import INVENTORY, PLAN
from euroenergy.nordic_panel import INVENTORY as NORDIC_INVENTORY
from euroenergy.nordic_plan import NORDIC_PLAN, norwegian_archive, read_nordic_plan
from euroenergy.replay import run_replay
from euroenergy.replay_coverage import replay_coverage
from euroenergy.scorecard import run_scorecard
from euroenergy.validation_plan import read_plan


def _study(window):
    if window in ("winter_trade", "summer_trade"):
        from euroenergy import external_validation_plan as external

        plan = external.external_inputs()[0]
        if window not in plan["windows"]:
            raise ValueError("Incomplete external trade validation panel")
        return plan, external.PLAN, external.inventory_path(window), external.STUDY
    if window == "may":
        from euroenergy.italian_validation_plan import INVENTORY as MAY_INVENTORY, PLAN as MAY_PLAN, STUDY, may_inputs

        return may_inputs()[0], MAY_PLAN, MAY_INVENTORY, STUDY
    if window in ("june", "september"):
        from euroenergy import routing_plan

        return routing_plan.read_routing_plan(), routing_plan.PLAN, routing_plan.INVENTORY, routing_plan.GEOGRAPHY
    if window in ("august", "october"):
        return read_nordic_plan(), NORDIC_PLAN, NORDIC_INVENTORY, "nordic-independent-2026"
    if window in ("july", "november"):
        return read_plan(PLAN), PLAN, INVENTORY, "independent-2026"
    raise ValueError("Require a frozen independent window")


def settings(root, window, case):
    plan, _, _, location = _study(window)
    if case not in plan["cases"]:
        raise ValueError("Unspecified independent case for this design")
    geography = root / "local" / location
    g, a = geography / window, root / "raw/nordic-independent" / window
    options = dict(independent_inputs=True, bus_country_assignments=geography / "country-assignments.csv")
    if case == "national-eur":
        return options
    markets = [(g / "SE.json", a / "se", g / "SE-grid")]
    options.update(settlement_markets=markets, swedish_transfer=True, swedish_hydro=True,
                   italian_market=(g / "IT.json", g / "IT-grid"))
    if case == "joint":
        markets.append((g / "DK.json", a / "dk", g / "DK-grid"))
        if window in ("winter_trade", "summer_trade"):
            from euroenergy.external_validation_plan import norwegian_archive as checked_norway

            norway, _ = checked_norway(g, a, window)
        elif window == "june":
            from euroenergy.zonal_retry import verify

            norway = a / "no-retry-1"
            proof = verify(g / "NO.json", a / "no", norway)
            if (proof["receipt_sha256"] != "44bdf5b686f6ead469251ae832c241bcf2e258b30da79357067ded4534145df2"
                    or proof["repeated_requests"] != ["A65-NO4", "A75-NO2"]):
                raise ValueError("Unexpected June source lineage")
        else:
            norway = norwegian_archive(a, window)
        options.update(zone_registry=g / "NO.json", zonal_archive=norway, zone_crosswalk=g / "NO-grid",
                       danish_folder=a / "energinet")
    elif case == "sweden-italy":
        options.update(italian_load="market")
    else:
        raise ValueError(f"Unknown independent case {case}")
    return options


def run(root, output, window, case, *, score_only=False, planning_registry=None):
    if planning_registry is not None and (score_only or case != "joint"):
        raise ValueError("Planning labels require a new joint replay")
    plan, plan_path, catalog, _ = _study(window)
    w = plan["windows"][window]
    if w["role"] != "independent":
        raise ValueError("This runner only accepts frozen independent periods")
    directory = output / window
    if case == "compare":
        control = plan["reference"]
        return compare_europe(directory / control, [directory / c for c in plan["cases"] if c != control],
                              catalog, directory / "comparison.json", data=root, plan_path=plan_path)
    options = settings(root, window, case)
    if planning_registry is not None:
        options["planning_registry"] = planning_registry
    first, start, end = w["calibration_start"], w["start"], w["end_exclusive"]
    folder = directory / case
    if not score_only:
        before = time.perf_counter()
        run_replay(root, folder, first, end, start, end, **options)
        elapsed = time.perf_counter() - before
        with (folder / "replay_seconds.txt").open("x", encoding="ascii") as file:
            file.write(f"{elapsed:.6f}\n")
        print(f"{window} {case} solved in {elapsed:.1f} seconds", flush=True)
    run_scorecard(root, folder, first, end, border_spreads=True)
    return replay_coverage(folder, folder / "coverage.json", price_catalog=catalog)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, default=Path("outputs/data-foundation/independent-2026"))
    parser.add_argument("--window", choices=("july", "november", "august", "october", "june", "september", "may",
                                             "winter_trade", "summer_trade"),
                        required=True)
    parser.add_argument("--case", choices=("national-eur", "joint", "sweden-italy", "compare"), required=True)
    parser.add_argument("--score-only", action="store_true", help="Resume at scoring after a completed solve")
    parser.add_argument("--planning-registry", type=Path, help="Bind a full joint replay to dated planning evidence")
    args = parser.parse_args()
    run(args.root, args.output, args.window, args.case, score_only=args.score_only,
        planning_registry=args.planning_registry)
    print(f"{args.window} {args.case} verified")
