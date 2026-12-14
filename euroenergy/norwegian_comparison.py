"""Audit all six Norwegian allocation cases on a common meter and replay."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.norwegian_spatial import FILES, STUDY
from euroenergy.sources import _sha256


CASES = {"control": (None, False), "hydro": (None, True), "demand": ("all", False),
         "both": ("all", True), "nonindustrial": ("nonindustrial", False), "mixed": ("nonindustrial", True)}


def _case(folder, name, source):
    case = folder.with_name(f"{folder.name}-{name}")
    receipt = json.loads((case / "summary.json").read_bytes())
    flags = receipt.get("norwegian_spatial", {})
    path = case / "flows.csv"
    if (receipt["study"] != "regional_dc_with_fixed_national_net_exchange"
            or (receipt["origin"], receipt["destination"]) != ("NO5", "NO2")
            or receipt["exclude_isolated_terminals"] or receipt["flows_sha256"] != _sha256(path)
            or (flags.get("demand"), flags.get("hydro", False)) != CASES[name]
            or (name != "control" and flags["summary_sha256"] != source)):
        raise ValueError(f"Unmatched Norwegian study or spatial inputs for {name}")
    data = pd.read_csv(path, parse_dates=["utc_start"], index_col="utc_start")
    if (not data.index.equals(STUDY) or not np.isfinite(data.to_numpy()).all()
            or data.residual_mw.abs().max() > 1e-4 or data.net_deviation_mw.abs().max() > 1e-4):
        raise ValueError(f"Missing, invalid or unbalanced Norwegian quarter in {name}")
    return data, receipt


def compare(folder):
    folder = Path(folder)
    source = folder / "summary.json"
    weights = json.loads(source.read_bytes())
    if weights["files_sha256"] != {name: _sha256(folder / name) for name in FILES}:
        raise ValueError("Site evidence changed after preparation")
    reference = _sha256(source)
    results = {}
    common = ("registry_sha256", "grid_sha256", "assignments", "observation_receipt_sha256", "replay_sha256",
              "cut_branches", "branches_with_two_confirmed_terminals")
    control, baseline = _case(folder, "control", reference)
    for name in CASES:
        frame, report = (control, baseline) if name == "control" else _case(folder, name, reference)
        if (any(report[k] != baseline[k] for k in common) or not frame.meter_mw.equals(control.meter_mw)
                or not frame.published_day_ahead_mw.equals(control.published_day_ahead_mw)
                or any(report[k] != weights[k] for k in ("grid_sha256", "assignments", "registry_sha256"))):
            raise ValueError("Physical comparisons require the same grid, market, observations and cut")
        error = frame.model_mw - frame.meter_mw
        feasible = frame[["unserved_mw", "artificial_mw", "external_excess_mw"]].max(axis=1).le(1e-5)
        if (not np.isclose(error.abs().mean(), report["meter_comparison_mw"]["model_mw"]["mae"], atol=1e-7, rtol=0)
                or feasible.sum() != report["feasible_regional_quarters"]):
            raise ValueError(f"Scores disagree with the quarter-hour records for {name}")
        values = {
            "meter_mae_mw": float(error.abs().mean()), "bias_mw": float(error.mean()),
            "rmse_mw": float(np.sqrt((error**2).mean())), "feasible_quarters": int(feasible.sum()),
            "unserved_mwh": float(frame.unserved_mw.sum()/4), "artificial_mwh": float(frame.artificial_mw.sum()/4),
            "redispatch_mwh": float(frame.redispatch_mw.sum()/4),
            "rerouted_border_mwh": float(frame.rerouted_border_mw.sum()/4),
            "maximum_net_deviation_mw": float(frame.net_deviation_mw.abs().max()),
            "regional_solve_seconds": report["regional_solve_seconds"], "flows_sha256": report["flows_sha256"],
            "daily_mae_mw_utc": {str(t.date()): v for t, v in error.abs().resample("D").mean().items()},
        }
        for kind in ("generation", "headroom", "demand"):
            stats = [r[kind] for r in report.get("norwegian_spatial", {}).get("by_zone", {}).values() if kind in r]
            if stats:
                values[kind] = {k: sum(row[k] for row in stats) for k in stats[0] if not k.startswith("max_")}
                values[kind]["max_change_to_zonal_total_mw"] = max(r["max_change_to_zonal_total_mw"] for r in stats)
        results[name] = values
    return {
        "schema_version": 1, "scope": "NO5 to NO2 development replay, fixed national net exchange",
        "start": weights["start"], "end_exclusive": weights["end_exclusive"], "quarters": len(STUDY),
        "sources": {k: baseline[k] for k in ("registry_sha256", "grid_sha256", "observation_receipt_sha256",
                                            "replay_sha256")},
        "spatial_files_sha256": weights["files_sha256"], "by_zone": weights["by_zone"],
        "hydro": weights["hydro"], "demand": weights["demand"], "planning": weights["planning"],
        "cases": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        table = compare(args.weights)
        with args.output.open("x", encoding="utf-8") as target:
            target.write(json.dumps(table, indent=2, allow_nan=False, sort_keys=True) + "\n")
    except (OSError, KeyError, ValueError) as error:
        parser.exit(1, f"{error}\n")
