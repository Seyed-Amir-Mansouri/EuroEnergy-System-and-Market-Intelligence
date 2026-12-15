"""Reopen the frozen French observations for the offline European source inventory."""

import argparse
import json
from pathlib import Path

from euroenergy import entsoe_evidence
from euroenergy.french_meters import meters
from euroenergy.french_window_data import check_gaps, read_rte
from euroenergy.french_windows import FINGERPRINT, requests_for, windows
from euroenergy.source_contract import digest, summarize
from euroenergy.sources import _sha256


REFERENCE = Path("docs/benchmarks/france-independent-2026.json")


def collect(rte, checks, archive, retry):
    report = json.loads(REFERENCE.read_bytes())
    regional, metered = report["regional"], report["meter"]
    if (report["plan_sha256"] != FINGERPRINT or report["forecast_eligible"] is not False
            or report["identical_arrays_and_scores"] is not True or check_gaps(checks) != regional["gap_checks"]):
        raise ValueError("French plan, evaluation or source checks differ")
    batches = {"inputs": [], "evaluation": [], "meters": []}
    unavailable = {}
    for window, spec in windows().items():
        panel = regional["windows"][window]
        for purpose, *_ in requests_for(window):
            _, rows, info = read_rte(rte, window, purpose)
            evaluation = purpose == "evaluation"
            if info != (panel["evaluation"] if evaluation else panel["inputs"][purpose]):
                raise ValueError(f"Different RTE archive for {window} {purpose}")
            if "issue" in info:
                unavailable[f"{window}-{purpose}"] = info
            batches["evaluation" if evaluation else "inputs"].extend(rows)
        if spec["role"] == "transfer":
            _, rows, info = meters(window, archive, retry)
            proof = metered["windows"][window]
            if info != {k: v for k, v in proof.items() if k != "comparison"}:
                raise ValueError(f"Different A11 evidence for {window}")
            batches["meters"].extend(rows)
    rte_rows = batches["inputs"] + batches["evaluation"]
    meter_rows = batches["meters"]
    if summarize(rte_rows) != regional["evidence"] or summarize(meter_rows) != metered["evidence"]:
        raise ValueError("French archives disagree with the repeated validation")
    return rte_rows, meter_rows, {
        "benchmark_sha256": _sha256(REFERENCE), "plan_sha256": FINGERPRINT, "unavailable": unavailable,
        "rte": regional["evidence"], "a11": metered["evidence"],
    }


def coverage(row):
    """Count delivery time covered by a native A11 interval without resampling the observation."""
    step = row["native_minutes"]
    if step not in (15, 60) or row["dataset"] != "A11" or row["usage"] != "validation_only":
        raise ValueError("Unexpected French physical flow source")
    covered = row["native_intervals"] * (step // 15)
    missing = len(row["missing_utc"]) * (step // 15)
    if covered + missing != 672 or min(covered, missing) < 0:
        raise ValueError("A11 coverage does not reconcile to the native week")
    return dict(row, covered_quarters=covered, missing_quarters=missing)


def verify_extension(original, expanded):
    """Compare every previous record, the supplementary batches and the two large auxiliary manifests."""
    baseline = json.loads((original / "records.json").read_bytes())
    combined = json.loads((expanded / "records.json").read_bytes())
    report = json.loads((expanded / "inventory.json").read_bytes())
    parent = json.loads((original / "inventory.json").read_bytes())
    extension = report["french_independent"]
    approved = json.loads(REFERENCE.read_bytes())
    if (combined[:len(baseline)] != baseline or extension["preceding_records_sha256"] != digest(baseline)
            or extension["benchmark_sha256"] != _sha256(REFERENCE) or extension["plan_sha256"] != FINGERPRINT):
        raise ValueError("Different preceding inventory, French benchmark or plan")
    for data, rows in [(parent, baseline), (report, combined)]:
        if any(data[k] != v for k, v in summarize(rows).items()):
            raise ValueError("Source inventory does not describe the saved rows")
    for name in ("gfs-receipts", "planning-files"):
        key = name.replace("-", "_") + "_sha256"
        file = expanded / (name + ".json")
        if (_sha256(original / file.name) != _sha256(file) or digest(json.loads(file.read_bytes())) != report[key]
                or report[key] != parent[key]):
            raise ValueError("Changed weather or planning manifest")
    start = len(baseline)
    split = start + approved["regional"]["evidence"]["records"]
    for kind, field, batch in [("regional", "rte", combined[start:split]), ("meter", "a11", combined[split:])]:
        if extension[field] != approved[kind]["evidence"] or summarize(batch) != extension[field]:
            raise ValueError("Evidence differs from the independent experiment")
    previous = [{k: v for k, v in row.items() if k != "schema"}
                for row in baseline if row["dataset"] in entsoe_evidence.KINDS]
    flows = [coverage(row) for row in combined[split:]]
    for data, rows in [(parent, previous), (report, previous + flows)]:
        checked = entsoe_evidence.inventory(rows)
        if any(checked[k] != v for k, v in data["entsoe"].items()):
            raise ValueError("Unexpected commercial or physical delivery overlap")
    return {
        "schema_version": 1, "schema": report["schema"], "records": len(combined),
        "records_sha256": report["records_sha256"], "forecast_eligible_records": report["forecast_eligible_records"],
        "unchanged_records": len(baseline), "entsoe": report["entsoe"], "extension": extension,
        "additional_a11": entsoe_evidence.inventory(flows)["by_dataset"]["A11"],
        **{k: report[k] for k in ("gfs_receipts_sha256", "planning_files_sha256")},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("original", "expanded", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    result = verify_extension(args.original, args.expanded)
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2, allow_nan=False)
        file.write("\n")
    print(result["records"], result["records_sha256"])
