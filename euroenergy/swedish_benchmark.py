"""Cross-check Swedish load, production, schedules and meters on the frozen March solution pairs."""

import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.entsoe_evidence import _spans, inventory, market, validation_pair
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_meters import cuts
from euroenergy.nordic_replay import CASES, REFERENCE, inputs, measured_swedish_demand
from euroenergy.nordic_validation import _results
from euroenergy.sources import _sha256
from euroenergy.svk_meter import read_svk_meters
from euroenergy.zonal_comparison import _scores


PAIRS = ("SE1--SE2", "SE2--SE3", "SE3--SE4")
ZONE = ("SE1", "SE2", "SE3", "SE4")
ORIGINAL = Path("docs/benchmarks/march-2026-nordic-domain.json")


def _read(path):
    return json.loads(path.read_bytes())


def _reconcile(flow, domestic, schedule, second_schedule):
    for series in (flow, domestic, schedule, second_schedule):
        if not series.index.equals(CLOCK):
            raise ValueError("Swedish comparisons require 672 aligned quarters")
    if (flow.isna().all() or not flow.isna().equals(domestic.isna())
            or not np.isfinite(flow.dropna()).all() or not np.isfinite(domestic.dropna()).all()
            or not np.isfinite(schedule).all() or not np.array_equal(schedule, second_schedule)):
        raise ValueError("Different meter gaps or inconsistent day-ahead schedules")
    maximum = float((flow - domestic).abs().max())
    if maximum > .005001:
        raise ValueError("Swedish meter disagreement exceeds 0.01 MW rounding precision")
    return {"meter_coverage": int(flow.count()), "schedule_coverage": int(schedule.count()),
            "meter_gaps_utc": _spans(CLOCK[flow.isna()]), "maximum_meter_difference_mw": maximum,
            "schedule_to_meter_mw": _scores(flow.dropna(), schedule[flow.notna()])}


def _observe(data, swedish, meters, report):
    registry = data / "sweden-market-march-2026.json"
    values, exchange, evidence = market(registry, swedish)
    report["swedish_market"] = inventory(evidence)
    svk = read_svk_meters(data / "raw/svk/physical-20260323-20260330", CLOCK)
    flows, schedules = {}, {}
    report["signed_observations"] = {}
    for link in PAIRS:
        pair = tuple(link.split("--"))
        net, documents = validation_pair(registry, meters / link, pair, CLOCK)
        flows[link], schedules[link] = net["A11"], net["A09"]
        report["signed_observations"][link] = {
            "evidence": inventory(documents),
            **_reconcile(net["A11"], svk[link], exchange[pair].loc[CLOCK], net["A09"]),
        }
    demand = pd.DataFrame({z: values[z].load.loc[CLOCK] for z in ZONE})
    generation = pd.DataFrame({z: values[z].drop(columns=["load", "pumping"], errors="ignore")
                               .loc[CLOCK].sum(axis=1) for z in ZONE})
    return demand, generation, pd.DataFrame(flows), pd.DataFrame(schedules)


def _solution(path, case, run, validation, demand, generation, meters, schedules, offers):
    metrics = run["cases"][case]
    bundle = _results(path / case, metrics)
    load = bundle["balance"].pivot(index="utc_start", columns="area", values="demand_mw")
    if not load.index.equals(CLOCK) or not np.allclose(load[demand.columns], demand, rtol=0, atol=1e-6):
        raise ValueError(f"{case} exported demand differs from the intended input")
    if not bundle["dispatch"].columns.equals(offers.index):
        raise ValueError("Unexpected dispatch order")
    output = bundle["dispatch"].T.groupby(offers.area).sum().T[list(ZONE)]
    projected = cuts(bundle["projected_flows"])[list(PAIRS)]
    obs = meters.stack()
    evidence = validation["scores"][case]["all"]
    results = {
        "europe": {k: v for k, v in evidence.items() if k not in ("by_zone", "by_border")},
        "swedish_generation_mw": _scores(generation.stack(), output.stack()),
        "swedish_physical_mw": _scores(obs, projected.stack().reindex(obs.index)),
        "nordic_physical_mw": validation["meter_scores_mw"][case + "_projected"]["all_quarterly"],
        "swedish_zones_price_mae_eur_per_mwh": {z: evidence["by_zone"][z]["mae"] for z in ZONE},
        "swedish_physical_by_cut": {k: _scores(meters[k].dropna(), projected.loc[meters[k].notna(), k])
                                    for k in PAIRS},
        **{k: metrics[k] for k in ("unserved_mwh", "artificial_supply_mwh", "artificial_absorption_mwh",
                                  "solve_and_verify_seconds", "diagnostic_quarters", "max_balance_error_mw")},
    }
    # The flow-based formulation has no unique bilateral AC trade.
    if case.endswith("control"):
        transfers = bundle["transfers"][list(PAIRS)]
        results["swedish_schedule_mw"] = _scores(schedules.stack(), transfers.stack())
    return results


def compare(data, swedish, meters, baseline, original_scores, trial, output):
    before, after = _read(ORIGINAL), _read(trial / "benchmark.json")
    if any(before[k] != after[k] for k in ("march_comparison_sha256", "jao", "meter_receipt_or_source_sha256",
                                           "diagnostic_union_utc", "all_counts", "meter_quarters")):
        raise ValueError("Swedish variants require the same reference, constraints and comparison panels")
    if before["march_comparison_sha256"] != _sha256(REFERENCE / "comparison.json"):
        raise ValueError("March reference changed")
    report = {"schema_version": 1, "basis": "historical_development_only",
              "start_utc": before["start_utc"], "end_exclusive_utc": before["end_exclusive_utc"],
              "source": after["swedish_demand"], "original_control_check": after["max_control_deviation"],
              "common_meter_sources": before["meter_receipt_or_source_sha256"],
              "cases": {}, "original_acquisition_issues": {}}
    for path in ("sweden-20260316-20260330", "se2-se3-20260323-20260330"):
        receipt = data / "raw/entsoe" / path / "source-receipt.json"
        files = _read(receipt)["files"]
        report["original_acquisition_issues"][path] = {
            "receipt_sha256": _sha256(receipt), "issues": dict(Counter(v["issue"] for v in files.values())),
            "by_document": {k: v["issue"] for k, v in files.items()}}
    demand, generation, flows, schedules = _observe(data, swedish, meters, report)
    inventory_report = _read(trial / "evidence/inventory.json")
    for group in ("swedish_market", *PAIRS):
        check = report[group] if group == "swedish_market" else report["signed_observations"][group]["evidence"]
        if json.loads(json.dumps(check)) != inventory_report["batches"][group]:
            raise ValueError("Source evidence inventory changed")
    previous = inputs(REFERENCE)
    changed, differences = measured_swedish_demand(previous, demand)
    if any(report["source"][k] != v for k, v in differences.items()):
        raise ValueError("Different Swedish national or zonal load")
    for label, root, validation, summary, market_inputs in (
        ("settlement_shares", baseline, original_scores, before, previous),
        ("observed_load", trial, trial / "validation.json", after, changed),
    ):
        run = _read(root / "run.json")
        checked = _read(validation)
        if (_sha256(root / "run.json") != summary["run_sha256"]
                or checked["run_sha256"] != summary["run_sha256"] or _sha256(validation) != summary["validation_sha256"]
                or run.get("swedish_demand") != summary.get("swedish_demand")
                or checked.get("swedish_demand") != summary.get("swedish_demand")):
            raise ValueError(f"{label} results or validation changed")
        report[label] = {k: summary[k] for k in ("run_sha256", "validation_sha256")}
        for case in CASES:
            result = _solution(root, case, run, checked, market_inputs[0], generation,
                               flows, schedules, market_inputs[1])
            report["cases"].setdefault(case, {})[label] = result
    with output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(report, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--swedish-archive", type=Path, required=True)
    parser.add_argument("--meters", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--original-scores", type=Path, required=True)
    parser.add_argument("--trial", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    compare(args.data, args.swedish_archive, args.meters, args.baseline, args.original_scores, args.trial, args.output)
