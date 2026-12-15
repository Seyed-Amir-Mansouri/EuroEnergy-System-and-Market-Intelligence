"""Audit national controls and preserve failed input checks without scoring a reduced panel."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.european_comparison import _matched_inputs
from euroenergy.independent_panel import recheck_panel
from euroenergy.nordic_archive import study_clock
from euroenergy.nordic_panel import INVENTORY
from euroenergy.nordic_plan import NORDIC_SHA256, read_nordic_plan
from euroenergy.replay_archive import verify_replay_sources
from euroenergy.replay_coverage import _market_map, replay_coverage
from euroenergy.replay_integrity import _check_dispatch, _metrics
from euroenergy.sources import _sha256
from euroenergy.validation_plan import check_cases
from euroenergy.zonal_comparison import _price_metrics


def national(root, folder, window):
    plan = read_nordic_plan()
    if window not in plan["windows"]:
        raise ValueError("Require one of the two frozen Nordic windows")
    span = plan["windows"][window]
    clock = study_clock(window)
    summary = json.loads((folder / "summary.json").read_bytes())
    if summary.get("zonal_reconstruction") or summary.get("additional_zonal_reconstructions"):
        raise ValueError("Regional splits are outside the national control")
    # Check only the national case. A one-case audit never certifies a comparison.
    key = plan["controls"]["national"]
    single = {**plan, "reference": key, "cases": {key: plan["cases"][key]}}
    if (check_cases(single, [folder], [summary]) != window
            or summary["price_panel"]["plan_sha256"] != NORDIC_SHA256):
        raise ValueError("Wrong national control or comparison window")
    inventory = verify_replay_sources(root, span["calibration_start"], span["end_exclusive"], separate_prices=True)
    if (inventory != json.loads((folder / "base_sources.json").read_bytes())
            or inventory["manifest_sha256"] != summary["market_input_manifest_sha256"]):
        raise ValueError("Base observations changed")
    coverage = replay_coverage(folder, None, price_catalog=INVENTORY)
    prices = recheck_panel(root, folder, summary)
    zones = plan["observed_zones"]
    actual = pd.DataFrame({z: prices[z][0].loc[clock] for z in zones})
    _, mapping = _market_map(pd.read_csv(folder / "coverage.csv"), summary)
    simulated, flags, absent = _matched_inputs(folder, summary, actual, mapping)
    if absent or not np.isfinite(actual.to_numpy()).all() or not np.isfinite(simulated.to_numpy()).all():
        raise ValueError("Incomplete price panel")
    energy, _, scheduled, observed = _check_dispatch(folder, summary, clock)
    links = list(map(tuple, plan["commercial_corridors"]))
    elapsed = float((folder / "replay_seconds.txt").read_text())
    if not np.isfinite(elapsed) or elapsed <= 0 or not np.isfinite(observed[links].to_numpy()).all():
        raise ValueError("Incomplete commercial panel or runtime")
    result = {
        **span, "base_manifest_sha256": inventory["manifest_sha256"], "base_status": inventory["status_counts"],
        "unavailable_inputs": [row for row in inventory["sources"] if row["status"] != "available"],
        "summary_sha256": _sha256(folder / "summary.json"),
        "export_sha256": {name: _sha256(folder / name) for name in (
            "zonal_clearing.csv", "generation_dispatch.csv", "border_exchanges.csv", "native_prices.csv",
            "price_comparison.csv", "base_sources.json", "coverage.csv", "replay_seconds.txt",
        )},
        "market_areas": len(summary["market_areas"]), "catalog_zone_counts": coverage["catalog_zone_counts"],
        "unserved_mwh": summary["market_unserved_mwh"], "unserved_mwh_by_area": summary["market_unserved_mwh_by_area"],
        "demand_interpolations": summary["interpolated_market_demand_intervals"],
        "balance": energy, "elapsed_seconds": elapsed,
        "diagnostic_utc": [t.isoformat() for t in clock[flags]],
    }
    for label, keep in (("all", pd.Series(True, index=clock)), ("without_own_diagnostics", ~flags)):
        if not keep.any():
            result[label] = None
            continue
        scores = _price_metrics(actual, simulated, plan["internal_spreads"], keep)
        result[label] = {k: v for k, v in scores.items() if k not in ("by_zone", "by_border")}
        result[label]["free_commercial_exchange"] = _metrics(scheduled, observed[links], keep)
    if (result["all"]["price_eur_per_mwh"]["count"] != summary["matched_price_intervals"]
            or not np.isclose(result["all"]["price_eur_per_mwh"]["mae"],
                              summary["mean_absolute_price_error_eur_per_mwh"], rtol=0, atol=1e-6)):
        raise ValueError("Inconsistent national price score")
    return result


def audit(root, controls):
    from euroenergy.october_load import audit as october_load

    plan = read_nordic_plan()
    windows = {}
    for name, span in plan["windows"].items():
        if name == "october":
            inventory = verify_replay_sources(root, span["calibration_start"], span["end_exclusive"],
                                              separate_prices=True)
            check = october_load(root)
            if any(row["unresolved_quarters_utc"] for row in check["countries"].values()):
                windows[name] = {
                    **span, "status": "incomplete", "all": None, "without_own_diagnostics": None,
                    "reason": "Missing national loads exclude BG, DK1 and DK2 from the required 38-zone panel.",
                    "base_manifest_sha256": inventory["manifest_sha256"], "base_status": inventory["status_counts"],
                    "unavailable_inputs": [row for row in inventory["sources"] if row["status"] != "available"],
                    "load_evidence": check,
                }
                continue
        windows[name] = {"status": "verified", **national(root, controls / name / "national-eur", name)}
    return {
        "schema_version": 1, "plan_sha256": NORDIC_SHA256,
        "scope": "National controls only. This report cannot establish a paired regional gain.",
        "windows": windows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--controls", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.root, args.controls)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
    for name, run in result["windows"].items():
        print(name, run["status"], run["all"]["price_eur_per_mwh"] if run["all"] else run["reason"])
    if any(w["status"] != "verified" for w in result["windows"].values()):
        parser.exit(1, "Incomplete national controls. See report for unresolved dates and source checks.\n")
