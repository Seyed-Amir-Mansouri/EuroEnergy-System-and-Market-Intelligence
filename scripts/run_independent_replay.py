"""Run one predeclared historical experiment, or compare the three audited solves offline."""

import argparse
from pathlib import Path
import time

from euroenergy.european_comparison import compare_europe
from euroenergy.independent_panel import INVENTORY, PLAN
from euroenergy.replay import run_replay
from euroenergy.replay_coverage import replay_coverage
from euroenergy.scorecard import run_scorecard
from euroenergy.validation_plan import read_plan


def settings(root, window, case):
    geography = root / "local/independent-2026"
    g, a = geography / window, root / "raw/nordic-independent" / window
    options = dict(independent_inputs=True, bus_country_assignments=geography / "country-assignments.csv")
    if case == "national-eur":
        return options
    markets = [(g / "SE.json", a / "se", g / "SE-grid")]
    options.update(settlement_markets=markets, swedish_transfer=True, swedish_hydro=True,
                   italian_market=(g / "IT.json", g / "IT-grid"))
    if case == "joint":
        markets.append((g / "DK.json", a / "dk", g / "DK-grid"))
        options.update(zone_registry=g / "NO.json", zonal_archive=a / "no", zone_crosswalk=g / "NO-grid",
                       danish_folder=a / "energinet")
    elif case == "sweden-italy":
        options.update(italian_load="market")
    else:
        raise ValueError(f"Unknown independent case {case}")
    return options


def run(root, output, window, case, *, score_only=False):
    plan = read_plan(PLAN)
    w = plan["windows"][window]
    if w["role"] != "independent":
        raise ValueError("This runner only accepts frozen independent periods")
    directory = output / window
    if case == "compare":
        control = plan["reference"]
        return compare_europe(directory / control, [directory / c for c in plan["cases"] if c != control],
                              INVENTORY, directory / "comparison.json", data=root, plan_path=PLAN)
    options = settings(root, window, case)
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
    return replay_coverage(folder, folder / "coverage.json", price_catalog=INVENTORY)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, default=Path("outputs/data-foundation/independent-2026"))
    parser.add_argument("--window", choices=("july", "november"), required=True)
    parser.add_argument("--case", choices=("national-eur", "joint", "sweden-italy", "compare"), required=True)
    parser.add_argument("--score-only", action="store_true", help="Resume at scoring after a completed solve")
    args = parser.parse_args()
    run(args.root, args.output, args.window, args.case, score_only=args.score_only)
    print(f"{args.window} {args.case} verified")
