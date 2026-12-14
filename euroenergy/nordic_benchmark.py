"""Export aggregate Nordic market and meter diagnostics without redistributing raw observations."""

import argparse
import hashlib
import json
from pathlib import Path

from euroenergy.nordic_archive import CLOCK, PRODUCTS, ROOT, SOURCE
from euroenergy.nordic_domain import REAL
from euroenergy.nordic_replay import CASES
from euroenergy.sources import _sha256


def export(run, validation, output):
    record = json.loads((run / "run.json").read_bytes())
    scores = json.loads(validation.read_bytes())
    if (scores["run_sha256"] != _sha256(run / "run.json") or set(scores["scores"]) != set(CASES)
            or set(scores["jao"]) != set(PRODUCTS) or set(record["cases"]) != set(CASES)):
        raise ValueError("Expected matched, complete March results")
    report = {
        "schema_version": 1, "purpose": record["purpose"], "start_utc": record["start_utc"],
        "end_exclusive_utc": record["end_exclusive_utc"], "quarter_hours": len(CLOCK),
        "run_sha256": scores["run_sha256"], "validation_sha256": _sha256(validation),
        "market_score_units": "MAE in EUR/MWh for prices and spreads, MW for generation, exchanges and positions",
        "case_design": "No prefix = fixed bids. water = previous-week median. blocks = previous-week offer curve.",
        "control_projection": "Combined SE3-SE4 transfer assigned to AC. Control margin counts depend on this assumption.",
        "march_comparison_sha256": record["reference_sha256"],
        "jao_reference": SOURCE, "jao": {}, "meter_receipt_or_source_sha256": scores["meters"],
        "max_control_deviation": scores["max_control_deviation"],
        "published_position_check": scores["reconstruction"],
        "diagnostic_union_utc": scores["diagnostic_union_utc"],
        "limitations": [
            "Development replay with retrospective inputs. No original publication or revision history assumed.",
            "Lossless terminal transfers. External regions are not co-optimised with their actual flow-based domains.",
            "Control projections assume zero SouthWest Link split. Modelled flows are compared with separate meters.",
            "Unserved demand and artificial balancing persist. No independent validation of these variants.",
        ],
        "market": {}, "meter_comparison_mw": {},
    }
    if "swedish_demand" in record or "swedish_demand" in scores:
        if not record.get("swedish_demand") or record["swedish_demand"] != scores.get("swedish_demand"):
            raise ValueError("Swedish demand source evidence mismatch")
        report["swedish_demand"] = record["swedish_demand"]
        report["control_projection"] += " Original control re-solved before the Swedish load change."
    for key, (endpoint, selection, hours, use) in PRODUCTS.items():
        batches = scores["jao"][key]
        if len(batches) * hours * 4 != len(CLOCK) or (key in record["jao"] and batches != record["jao"][key]):
            raise ValueError("Different or incomplete JAO inputs")
        digest = hashlib.sha256(json.dumps(batches, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        report["jao"][key] = {"url": ROOT + endpoint, "filter": selection, "role": use,
                              "batches": len(batches), "sorted_batch_hashes_sha256": digest}
    for case in CASES:
        values = record["cases"][case]
        score = scores["scores"][case]
        compact = {key: value for key, value in values.items() if key != "sha256"}
        compact["network_audit"] = score["network_audit"]
        for label in ("all", "common_without_diagnostics"):
            full = score[label]
            compact[label] = {k: (v["mae"] if "mae" in v else v["mae_mw"]) if isinstance(v, dict) else v
                              for k, v in full.items() if k not in ("by_zone", "by_border")}
            if case == "control":
                report[label + "_counts"] = {k: v["count"] for k, v in full.items()
                                              if isinstance(v, dict) and "count" in v}
        compact["nordic_zone_mae_eur_per_mwh"] = {z: score["all"]["by_zone"][z]["mae"] for z in REAL}
        report["market"][case] = compact
    for case, values in scores["meter_scores_mw"].items():
        report["meter_comparison_mw"][case] = {
            "quarterly": values["all_quarterly"],
            "ac_cuts_including_parallel_swl": values["ac_cuts_including_parallel_swl"],
            "by_cut_mae": {k: v["mae"] for k, v in values["by_cut"].items()},
            "great_belt_hourly": values["great_belt_hourly"],
        }
    report["meter_quarters"] = {k: v["count"] for k, v in scores["meter_scores_mw"]["jao_published"]["by_cut"].items()}
    with output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(report, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    export(args.run, args.validation, args.output)
