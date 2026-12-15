"""Verify matching Greek load comparisons and check the direction of exchange against BG to GR schedules."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.greek_load_replay import BORDER, CLOCK, PROOF, REFERENCE
from euroenergy.greek_load_sources import RECEIPT, exchange
from euroenergy.sources import _sha256


def reopen(folder):
    report = json.loads((folder / "summary.json").read_bytes())
    proof = json.loads(PROOF.read_bytes())["march_comparison_sha256"]
    if (report["march_comparison_sha256"] != proof or report["load"]["receipt_sha256"] != RECEIPT
            or set(report["cases"]) != {"reference", "hourly_mean", "native"}):
        raise ValueError("Unexpected demand comparison")
    times = {}
    for case, row in report["cases"].items():
        times[case] = row.pop("seconds")
        if (times[case] <= 0 or set(row["files"]) != {"balance", "dispatch", "transfers"}
                or any(_sha256(folder / case / (key+".csv")) != sha for key, sha in row["files"].items())):
            raise ValueError(f"{case} solution changed")
    return report, times


def direction(series, schedule, lower, upper):
    if (any(not s.index.equals(CLOCK) or not np.isfinite(s).all() for s in (series, schedule, lower, upper))
            or (series < lower-1e-5).any() or (series > upper+1e-5).any()):
        raise ValueError("Unexpected Greek market exchange limits or clock")
    opposite = (series.gt(1e-6) & schedule.lt(-1e-6)) | (series.lt(-1e-6) & schedule.gt(1e-6))
    return {"mean_mw": float(series.mean()), "opposite_quarters": int(opposite.sum()),
            "lower_binding": int((series-lower).abs().lt(1e-6).sum()),
            "upper_binding": int((series-upper).abs().lt(1e-6).sum())}


def verify(first, second, data, reference):
    if first.resolve() == second.resolve():
        raise ValueError("Need distinct runs")
    report, times = reopen(first)
    repeat, other_times = reopen(second)
    if repeat != report:
        raise ValueError("Replayed prices, dispatch, transfers or evidence changed")
    original = reference / "joint" / "border_exchanges.csv"
    manifest = reference / "comparison.json"
    if (_sha256(manifest) != report["march_comparison_sha256"]
            or _sha256(original) != json.loads(manifest.read_bytes())["results"]["joint"]["sha256"][original.name]):
        raise ValueError("Different March transfer limits")
    rows = pd.read_csv(original, parse_dates=["utc_start"])
    border = rows.loc[rows.border.eq(BORDER)].set_index("utc_start")
    net, files = exchange(data)
    if files != report["exchange_documents"]:
        raise ValueError("Different BG to GR measurements")
    schedule = net["A09"]
    lower, upper = border.lower_mw, border.upper_mw
    cases = {}
    for case in report["cases"]:
        frame = pd.read_csv(first / case / "transfers.csv", parse_dates=["utc_start"]).set_index("utc_start")
        cases[case] = direction(frame[BORDER], schedule, lower, upper)
    report["timings_seconds"] = [times, other_times]
    report["verified_export_pairs"] = sum(len(r["files"]) for r in report["cases"].values())
    report["bg_gr_direction"] = {
        "positive": "BG to GR", "schedule_mean_mw": float(schedule.mean()),
        "observation_mean_mw": float(border.observed_exchange_mw.mean()), "meter_mean_mw": float(net["A11"].mean()),
        "schedules_outside_bounds": int(((schedule < lower-1e-5) | (schedule > upper+1e-5)).sum()), "cases": cases,
    }
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--first", type=Path, required=True)
    parser.add_argument("--second", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = verify(args.first, args.second, args.data, args.reference)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(result, out, indent=2, allow_nan=False)
        out.write("\n")
    print(result["verified_export_pairs"], "exports reproduced")
