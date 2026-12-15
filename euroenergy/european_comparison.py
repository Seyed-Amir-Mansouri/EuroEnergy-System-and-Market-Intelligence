"""Evaluate different European market partitions against a fixed zonal panel."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.replay_coverage import _market_map, replay_coverage
from euroenergy.sources import _sha256
from euroenergy.zonal_comparison import _price_metrics


def _panel(archive, summary, catalog):
    coverage = replay_coverage(archive, None, price_catalog=catalog)
    zones = sorted(z for z, evidence in coverage["price_zones"].items()
                   if evidence["status"] == "supported" and evidence.get("catalog"))
    timeline = pd.date_range(summary["start"], summary["end_exclusive"], freq="15min", inclusive="left")
    prices = pd.read_csv(archive / "price_comparison.csv", parse_dates=["utc_start"])
    actual = prices.pivot(index="utc_start", columns="observed_zone", values="observed_price_eur_per_mwh")[zones]
    if not zones or not actual.index.equals(timeline) or not np.isfinite(actual.to_numpy()).all():
        raise ValueError("Reference panel requires complete observed quarter-hour series")
    pairs = []
    for split in [summary["zonal_reconstruction"], *summary.get("additional_zonal_reconstructions", [])]:
        spec = split["registry"]
        pairs.extend((a, b) for a, b in spec["borders"] if a in zones and b in zones and b in spec["zones"])
    if not pairs or len(set(map(frozenset, pairs))) != len(pairs):
        raise ValueError("Expected distinct internal borders in the reference geography")
    return actual, pairs, coverage


def _matched_inputs(folder, summary, actual, mapping):
    prices = pd.read_csv(folder / "price_comparison.csv", parse_dates=["utc_start"])
    rows = pd.read_csv(folder / "zonal_clearing.csv", parse_dates=["utc_start"])
    areas = [mapping.get(z, (None,))[0] for z in actual]
    cleared = rows.pivot(index="utc_start", columns="area", values="simulated_price_eur_per_mwh")
    if (not cleared.index.equals(actual.index) or set(cleared) != set(summary["market_areas"])
            or set(areas).difference(cleared) or not np.isfinite(cleared.to_numpy()).all()):
        raise ValueError("All cases need full market solutions on the fixed panel")
    modeled = cleared[areas].set_axis(actual.columns, axis=1)
    # The control can lack an observed price (e.g. Sicily) but still has its national proxy.
    shared = [z for z in actual if mapping[z][2]]
    selection = prices.loc[prices.observed_zone.isin(shared)]
    for key, matrix in [("observed_price_eur_per_mwh", actual), ("simulated_price_eur_per_mwh", modeled)]:
        check = selection.pivot(index="utc_start", columns="observed_zone", values=key)
        if (set(check) != set(shared) or not check.index.equals(actual.index)
                or not np.allclose(check[shared], matrix[shared], rtol=0, atol=1e-6)):
            raise ValueError(f"{key} mismatch in the common comparison panel")
    diagnostic = rows.pivot(index="utc_start", columns="area", values="diagnostic_interval")
    if (not diagnostic.isin([True, False]).all().all() or diagnostic.nunique(axis=1).gt(1).any()
            or diagnostic.any(axis=1).sum() != summary["market_diagnostic_intervals"]):
        raise ValueError("Inconsistent diagnostic timestamps across areas")
    return modeled, diagnostic.any(axis=1), sorted(set(actual) - set(shared))


def compare_europe(reference, cases, price_catalog, output, *, data="data", plan_path=None):
    """Use one observed panel and one union of diagnostic times across every compared run."""
    folders = [Path(p) for p in (reference, *cases)]
    if not cases or len({p.name for p in folders}) != len(folders):
        raise ValueError("Use distinct folder names for all runs")
    summaries = [json.loads((folder / "summary.json").read_bytes()) for folder in folders]
    first = summaries[0]
    if not first.get("market_input_manifest_sha256") or not first.get("zonal_reconstruction"):
        raise ValueError("Supply the multi-zone replay as reference")
    if plan_path is not None:
        from euroenergy.validation_plan import PLAN_SHA256, check_cases, read_plan

        from euroenergy.nordic_plan import NORDIC_SHA256, read_nordic_plan
        from euroenergy.routing_plan import PLAN_DIGEST, read_routing_plan
        from euroenergy.italian_validation_plan import PIN as ITALIAN_PIN, read_italian_plan
        from euroenergy.external_validation_plan import PIN as EXTERNAL_PIN, read_external_plan

        plan_hash = first.get("price_panel", {}).get("plan_sha256", PLAN_SHA256)
        if plan_hash == NORDIC_SHA256:
            plan = read_nordic_plan(plan_path)
        elif plan_hash == PLAN_DIGEST:
            plan = read_routing_plan(plan_path)
        elif plan_hash == ITALIAN_PIN:
            plan = read_italian_plan(plan_path)
        elif plan_hash == EXTERNAL_PIN:
            plan = read_external_plan(plan_path)
        elif plan_hash == PLAN_SHA256:
            plan = read_plan(plan_path)
        else:
            raise ValueError("Unrecognised independent replay plan")
        window = check_cases(plan, folders, summaries)
        if any("price_panel" not in run or "base_sources_sha256" not in run for run in summaries):
            raise ValueError("The fixed comparison requires audited market and native price archives")
    actual, pairs, panel = _panel(folders[0], first, price_catalog)
    if plan_path is not None:
        if (not set(plan["observed_zones"]).issubset(actual)
                or not set(map(tuple, plan["internal_spreads"])).issubset(pairs)):
            raise ValueError("Incomplete frozen price or spread panel")
        actual = actual[plan["observed_zones"]]
        pairs = list(map(tuple, plan["internal_spreads"]))
    solutions, results = {}, {}
    clean = pd.Series(True, index=actual.index)
    for folder, summary in zip(folders, summaries, strict=True):
        for key in ("market_input_manifest_sha256", "start", "end_exclusive", "calibration_start", "offer_case",
                    "transfer_case", "bus_country_assignments", "day_ahead_exchange_overrides", "grid_interval",
                    "hvdc_ratings_sha256", "alegro_route_limits", "flow_based_domain", "base_sources_sha256",
                    "input_archive_end_exclusive"):
            if first.get(key) != summary.get(key):
                raise ValueError(f"Unmatched European comparison setting {key}")
        for key in ("native_prices_sha256", "source_sha256", "energinet", "plan_sha256"):
            if first.get("price_panel", {}).get(key) != summary.get("price_panel", {}).get(key):
                raise ValueError(f"Unmatched historical price source {key}")
        report = panel if folder == folders[0] else replay_coverage(folder, None, price_catalog=price_catalog)
        _, mapping = _market_map(pd.read_csv(folder / "coverage.csv"), summary)
        model, flags, absent = _matched_inputs(folder, summary, actual, mapping)
        clean &= ~flags
        solutions[folder.name] = model
        seconds = folder / "replay_seconds.txt"
        results[folder.name] = {
            "catalog_zone_counts": report["catalog_zone_counts"], "reference_only_observations": absent,
            "elapsed_seconds": float(seconds.read_text(encoding="ascii")) if seconds.exists() else None,
            "market_areas": len(summary["market_areas"]), "market_corridors": summary["market_corridors"],
            "market_unserved_mwh": summary["market_unserved_mwh"],
            "market_unmodelled_balance_mwh": summary["market_unmodelled_balance_mwh"],
            "market_diagnostic_intervals": summary["market_diagnostic_intervals"],
            "sha256": {**report["replay_sha256"], "zonal_clearing.csv": _sha256(folder / "zonal_clearing.csv")},
        }
    for name, model in solutions.items():
        for label, keep in [("all", pd.Series(True, index=actual.index)), ("common_without_diagnostics", clean)]:
            results[name][label] = _price_metrics(actual, model, pairs, keep) if keep.any() else None
    comparison = {
        "schema_version": 1, "study": "European historical price reconstruction on a common observed panel",
        "reference": folders[0].name, "start": first["start"], "end_exclusive": first["end_exclusive"],
        "observed_zones": list(actual), "domestic_spreads": pairs, "quarters": len(actual),
        "price_catalog_sha256": panel["price_catalog_sha256"],
        "diagnostic_union_utc": [t.isoformat() for t in actual.index[~clean]], "results": results,
    }
    if "price_panel" in first:
        from euroenergy.replay_integrity import compare_dispatch

        comparison["schema_version"] = 2
        comparison["dispatch_panel"] = compare_dispatch(data, folders, summaries, clean, results)
    if plan_path is not None:
        observed = set(comparison["dispatch_panel"]["commercial_corridors"])
        expected = set(map(tuple, plan["commercial_corridors"]))
        if expected != observed:
            raise ValueError(f"Different commercial observation panel. Missing {sorted(expected - observed)}, "
                             f"additional {sorted(observed - expected)}")
        if any(r["elapsed_seconds"] is None or not np.isfinite(r["elapsed_seconds"]) or r["elapsed_seconds"] <= 0
               for r in results.values()):
            raise ValueError("The frozen comparison requires elapsed time for every case")
        comparison["frozen_plan"] = {
            "sha256": plan_hash, "window": window, "role": plan["windows"][window]["role"],
            "meter_checks": "Separate physical validation required",
        }
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(comparison, indent=2, allow_nan=False) + "\n")
    return comparison
