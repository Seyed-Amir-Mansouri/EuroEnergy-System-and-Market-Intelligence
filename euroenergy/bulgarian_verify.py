"""Verify independent March reruns and export compact capacity, market and error tables."""

import argparse
import json
from pathlib import Path

from euroenergy import bulgarian_capacity as capacity
from euroenergy.bulgarian_replay import CASES
from euroenergy.greek_load_replay import PROOF
from euroenergy.sources import _sha256


def reopen(folder):
    report = json.loads((folder / "summary.json").read_bytes())
    proof = json.loads(PROOF.read_bytes())["march_comparison_sha256"]
    if (report["march_comparison_sha256"] != proof or report["forecast_eligible"] is not False
            or report["inputs"]["receipt_sha256"] != capacity.RECEIPT or set(report["cases"]) != set(CASES)
            or max(report["control_differences"].values()) > 1e-6):
        raise ValueError("Unexpected Bulgarian replay or changed reference")
    times = {}
    for case, row in report["cases"].items():
        times[case] = [row.pop("clear_seconds"), row.pop("reroute_seconds")]
        if (min(times[case]) <= 0 or row["changed"] != list(CASES[case])
                or set(row["files"]) != {"balance", "dispatch", "transfers", "minimum_gross"}
                or any(_sha256(folder / case / (key+".csv")) != sha for key, sha in row["files"].items())):
            raise ValueError(f"{case} solution changed")
        for metric in ("unserved_mwh", "artificial_supply_mwh", "artificial_absorption_mwh",
                       "price_eur_per_mwh", "spread_eur_per_mwh", "generation"):
            if row["primary"][metric] != row["minimum_gross"][metric]:
                raise ValueError("Rerouting changed price, generation or balancing")
        for mode in ("primary", "minimum_gross"):
            if row[mode]["max_balance_difference_mw"] > 1e-6 or row[mode]["free_exchanges"]["count"] != 27*672:
                raise ValueError("Unverified market balance or panel")
    return report, times


def verify(first, second):
    if first.resolve() == second.resolve():
        raise ValueError("Use separate market runs")
    report, times = reopen(first)
    repeat, second_times = reopen(second)
    if repeat != report:
        raise ValueError("Inconsistent rerun results or source evidence")
    prior = json.loads(Path("docs/benchmarks/march-2026-trade-ranges.json").read_bytes())
    for case, field in (("primary", "reference_mae_mw"), ("minimum_gross", "minimum_gross_mae_mw")):
        if abs(report["cases"]["reference"][case]["free_exchanges"]["mae_mw"]-prior[field]) > 1e-8:
            raise ValueError("Control exchanges disagree with independent market range study")
    report["verified_export_pairs"] = sum(len(v["files"]) for v in report["cases"].values())
    report["run_seconds_clear_then_reroute"] = [times, second_times]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first", type=Path, required=True)
    parser.add_argument("--second", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    verified = verify(args.first, args.second)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(verified, out, indent=2, allow_nan=False)
        out.write("\n")
    print(verified["verified_export_pairs"], "exports reproduced")
