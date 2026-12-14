"""Cross-check a fresh driver run and continuous scenario audit against prior local results."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.price_drivers import _case_plan
from euroenergy.sources import _sha256


def drivers(replay, config, prior, fresh):
    hashes = {}
    for filename in ("summary.json", "prices.csv", "dispatch.csv", "exchanges.csv"):
        digest = _sha256(fresh / filename)
        if digest != _sha256(prior / filename):
            raise ValueError(f"Different price study export {filename}")
        hashes[filename] = digest
    summary = json.loads((fresh / "summary.json").read_bytes())
    assumptions, cases = _case_plan(json.loads(config.read_bytes()))
    plan = {"+".join(names) or "baseline": names for names in cases}
    if (summary["assumptions"] != assumptions or len(plan) != 14 or set(summary["cases"]) != set(plan)
            or summary["intervals"] != 672 or summary["start"] != "2026-03-23T00:00:00+00:00"):
        raise ValueError("Unexpected controlled price study")
    for filename in ("summary.json", "zonal_clearing.csv", "generation_dispatch.csv", "border_exchanges.csv"):
        if _sha256(replay / filename) != summary["source_sha256"][filename]:
            raise ValueError("Changed source for the March case study")
    keys = ["utc_start", "area"]
    control = pd.read_csv(replay / "zonal_clearing.csv").set_index(keys, verify_integrity=True)
    ref = control.simulated_price_eur_per_mwh
    raw = pd.read_csv(fresh / "prices.csv")
    matrix = raw.pivot(index=keys, columns="case", values="price_eur_per_mwh")
    if (set(matrix) != set(plan) or not matrix.index.equals(ref.sort_index().index) or len(matrix) != 672*33
            or not np.isfinite(matrix.to_numpy()).all() or not np.array_equal(matrix.baseline, ref.sort_index())):
        raise ValueError("Missing or unequal March baseline prices")
    changes = matrix.subtract(matrix.baseline, axis=0)
    reported = raw.pivot(index=keys, columns="case", values="price_change_eur_per_mwh")
    interactions = raw.pivot(index=keys, columns="case", values="interaction_eur_per_mwh")
    if not np.allclose(changes, reported[changes.columns], rtol=0, atol=1e-8):
        raise ValueError("Different price changes")
    results = {}
    for case, components in plan.items():
        residual = changes[case] - changes[list(components)].sum(axis=1)
        if summary["cases"][case]["drivers"] != list(components) or not np.allclose(
                residual, interactions[case], rtol=0, atol=1e-8):
            raise ValueError(f"Different price interaction for {case}")
        means = changes[case].groupby(level="area").mean()
        results[case] = {"nonzero_interactions": int(residual.abs().gt(1e-5).sum()),
                         "mean_price_change_eur_per_mwh": means[["ES", "FR"]].to_dict()}
    trades = pd.read_csv(fresh / "exchanges.csv")
    fixed = trades[trades.fixed_trade].pivot(index=["utc_start", "border"], columns="case", values="exchange_mw")
    original = pd.read_csv(replay / "border_exchanges.csv")
    schedules = original[original.fixed_trade].set_index(
        ["utc_start", "border"], verify_integrity=True).simulated_exchange_mw.sort_index()
    if (fixed.empty or not np.isfinite(fixed.to_numpy()).all() or set(fixed) != set(plan)
            or (fixed.nunique(axis=1) != 1).any() or not schedules.index.equals(fixed.index)
            or not np.allclose(fixed.baseline, schedules, rtol=0, atol=1e-6)):
        raise ValueError("Fixed transfers changed between driver cases")
    return {"reference_price_matches": len(matrix), "verified_price_cells": int(matrix.size),
            "unchanged_fixed_border_quarters_per_case": len(fixed), "cases": results,
            "source_sha256": summary["source_sha256"], "case_config_sha256": _sha256(config),
            "matching_output_sha256": hashes}


def scenario(root, fresh):
    original = root / "continuous-2026-2050-final-verification/scenario-audit.json"
    result = json.loads(fresh.read_bytes())
    if (result != json.loads(original.read_bytes()) or result["quarters"] != 844224
            or result["areas"] != 120 or result["storage_units"] != 141 or result["committed_windows"] != 8794
            or pd.Timestamp(result["end_exclusive"]) != pd.Timestamp("2050-12-31T23:00Z")):
        raise ValueError("A different continuous physical audit requires review")
    for field, name in (("configuration_sha256", "continuous-inputs/scenario.json"),
                        ("archive_sha256", "continuous-2026-2050-resumed/scenario_windows.zip"),
                        ("index_sha256", "continuous-2026-2050-resumed/window_index.csv")):
        if result[field] != _sha256(root / name):
            raise ValueError("Scenario configuration, index or archive no longer matches the audit")
    return {
        "audit_sha256": _sha256(fresh), "matching_prior_physical_audit": True,
        "weighted_offer_days": result["demand_response_budgets"]["weighted"]["checked_offer_days"],
        **{k: v for k, v in result.items() if k != "demand_response_budgets"},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("outputs/data-foundation/independent-2026"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    base = Path("outputs/data-foundation")
    report = {
        "schema_version": 1,
        "scope": "Reproduction of March driver runs and physical verification of the existing continuous archive",
        "price_drivers": drivers(Path("outputs/europe-march-2026"), Path("data/price-driver-cases.json"),
                                 base / "price-driver-recheck", args.root / "march-drivers"),
        "continuous_archive": scenario(base / "commodities/other-non-res", args.root / "scenario-audit.json"),
    }
    encoded = json.dumps(report, indent=2, allow_nan=False)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        file.write(encoded + "\n")
