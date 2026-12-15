"""Rebuild historical scores twice from the six known archives. No fresh labels or new solves."""

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from euroenergy.european_evidence import CASES, MEASURES, SAMPLES
from euroenergy.planning_window_audit import ORIGINAL
from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256
from scripts.verify_foundation import BENCH, OUTPUT, require, verify


FOUNDATION = "b36be60dd3639e13231e3126eb4436bed137114231573fccbeb2c7689d50abf0"
BASELINE = "d2b07bccdc4fa1fcd9316fa977572dcc4e544413"
MODULES = {"evidence": "euroenergy.european_evidence", "dispatch": "scripts.verify_european_dispatch"}
SHAPES = {"national-eur": (33, 69), "joint": (47, 92)}
WEEK = timedelta(weeks=1)


def overlaps(start, end, other_start, other_end):
    """Use half-open, timezone-aware intervals, including for upstream calibration inputs."""
    require(all(t.utcoffset() is not None for t in (start, end, other_start, other_end)),
            "Ambiguous clock")
    start, end, other_start, other_end = (
        t.astimezone(timezone.utc) for t in (start, end, other_start, other_end))
    require(start < end and other_start < other_end, "Empty or reversed interval")
    return start < other_end and other_start < end


def windows(base, market, dispatch, protection):
    sealed = [datetime.fromisoformat(protection[k]) for k in ("holdout_start_utc", "end_exclusive_utc")]
    folders = {"march": base/"market-geography/audited-march-2026",
               **{key: base/location/key for key, (location, _) in ORIGINAL.items()}}
    result = {}
    for key, folder in folders.items():
        source = dispatch["sources"][key]
        path = folder/"comparison.json"
        # March is pinned to the original file bytes. Later reports use LF-normalized hashes.
        if key == "march":
            require(_sha256(path) == source["comparison_sha256"], "Changed March archive")
            report = json.loads(path.read_bytes())
        else:
            report = verified(path, source["comparison_sha256"])
        start, stop = (datetime.fromisoformat(source[k]) for k in ("start", "end_exclusive"))
        require(stop-start == WEEK and not overlaps(start-WEEK, stop, *sealed), "Protected archive")
        observed = market["windows"][key]
        panel = report["dispatch_panel"]
        fuels = panel["country_fuels"]
        non_proxy = [v for _, v in fuels if v not in panel["excluded_realised_proxy_fuels"]]
        widths = dict(zip(MEASURES, (38, 17, len(fuels), len(non_proxy), 27), strict=True))
        gaps = {}
        for sample, field in zip(SAMPLES, ("quarters", "common_quarters"), strict=True):
            counts = observed["errors"][sample]
            gaps[sample] = {m: n*observed[field]-counts[m]["count"] for m, n in widths.items()}
            require(all(v >= 0 and (m.startswith("generation") or v == 0)
                        for m, v in gaps[sample].items()), "Invalid matched sample")
        dispatch_checks = {}
        for case in CASES:
            row = report["results"][case]
            file = folder/case/"summary.json"
            require(_sha256(file) == row["sha256"]["summary.json"], "Changed archived run")
            summary = json.loads(file.read_bytes())
            bounds = [datetime.fromisoformat(summary[k]) for k in
                      ("calibration_start", "start", "end_exclusive", "input_archive_end_exclusive")]
            require(bounds == [start-WEEK, start, stop, stop], "Unexpected input or calibration dates")
            require((len(set(summary["market_areas"])), summary["market_corridors"]) == SHAPES[case],
                    "Different model coverage")
            balance = row["energy_balance"]
            dispatch_checks[case] = dict(
                interpolated_demand_intervals=summary["interpolated_market_demand_intervals"],
                free_trade_quarters_without_observations=balance["free_trade_quarters_without_observations"],
                max_abs_balance_error_mw=balance["max_abs_recomputed_balance_mw"])
        result[key] = dict(**source, calibration_start=(start-WEEK).isoformat(),
                           diagnostic_quarters=observed["quarters"]-observed["common_quarters"],
                           missing_within_panel=gaps, excluded_country_fuels=panel["excluded_country_fuels"],
                           models=dispatch_checks)
    return result


def pooled(market, stage):
    row = market[stage]
    energy = {k: v for k, v in row.items() if k.endswith("_mwh")}
    residuals = {}
    for case in CASES:
        residuals[case] = (energy["generation_mwh"][case]+energy["artificial_supply_mwh"][case]
                           + energy["unserved_mwh"][case]-energy["artificial_absorption_mwh"][case]
                           - energy["demand_mwh"][case])
        require(abs(residuals[case]) < 0.001, "Energy imbalance")
    return dict(energy=energy, balance_residual_mwh=residuals, archived_runtime_seconds=row["runtime_seconds"],
                **{s: {k: row[s][k] for k in MEASURES} for s in SAMPLES})


def rebuild(output, base, root):
    foundation = verified(BENCH/OUTPUT, FOUNDATION)
    require(foundation == verify(), "Baseline changed")
    hashes = {name: foundation["benchmark_sha256"][f"european-{name}-2026"] for name in MODULES}
    reports = {k: verified(BENCH/f"european-{k}-2026.json", v) for k, v in hashes.items()}
    market, dispatch = reports["evidence"], reports["dispatch"]
    # Validate dates against pinned metadata before invoking any reader of dispatch or meter data.
    archive = windows(base, market, dispatch, foundation["forecast"])
    output.mkdir(parents=True, exist_ok=False)
    builds = []
    for seed in (1, 2):
        paths = {}
        started = time.monotonic()
        for name, module in MODULES.items():
            dest = output/f"{name}-{seed}.json"
            args = ["--root", str(root)] if name == "dispatch" else []
            subprocess.run([sys.executable, "-B", "-u", "-m", module, "--base", str(base),
                            "--output", str(dest), *args], env=dict(os.environ, PYTHONHASHSEED=str(seed)),
                           check=True)
            paths[name] = _sha256(dest)
            require(paths[name] == hashes[name], f"Build {seed} differs from published {name}")
        builds.append(dict(python_hash_seed=seed, sha256=paths))
        print(f"Verified rebuild {seed} in {time.monotonic()-started:.2f} seconds", flush=True)
    physical = {s: {area: dict(native_minutes=row["native_minutes"],
                               scores=row["by_cut"] if area == "DK" else row["all_cuts"])
                    for area, row in regions.items()} for s, regions in dispatch["physical_meters"].items()}
    report = dict(schema_version=1, baseline_commit=BASELINE, foundation_sha256=FOUNDATION,
                  purpose="regression_only", fresh_evaluation=False, forecast_eligible=False,
                  builds=builds, windows=archive, physical_meters=physical,
                  physical_weeks=dispatch["physical_weeks"], regression_weeks=dispatch["market_weeks"],
                  development=pooled(market, "development"), regression=pooled(market, "independent"))
    with (output/"baseline.json").open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, sort_keys=True, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=Path("outputs/data-foundation"))
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True, help="Fresh directory for both builds")
    args = parser.parse_args()
    rebuild(args.output, args.base, args.root)
