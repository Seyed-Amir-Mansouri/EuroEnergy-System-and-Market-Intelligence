"""Score nested Norwegian flow feasibility intervals only after all counterfactuals exist."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import norwegian_cut_limits
from euroenergy.cut_range_validation import _read
from euroenergy.grid import EQUATION_TOLERANCE_MW
from euroenergy.norwegian_cut_limits import RELAXATIONS
from euroenergy.norwegian_cut_range import CASES, CHUNK, REFERENCE
from euroenergy.norwegian_spatial import STUDY
from euroenergy.sources import _sha256
from euroenergy.zonal_flow import _meter_and_schedule


NESTED = (
    ("scheduled", "thermal"),
    ("thermal", "without_line_limits"), ("thermal", "without_transformer_limits"),
    ("without_line_limits", "without_ac_limits"), ("without_transformer_limits", "without_ac_limits"),
)


def _check_intervals(table):
    if (not table.index.equals(STUDY) or not np.isfinite(table.to_numpy()).all()
            or table.max_constraint_violation_mw.abs().max() > EQUATION_TOLERANCE_MW
            or table.max_net_deviation_mw.abs().max() > EQUATION_TOLERANCE_MW
            or not table.fallback_solves.isin(range(2*len(RELAXATIONS)+1)).all()):
        raise ValueError("Invalid timeline, solver count, residual or net exchange")
    for key in ("scheduled", *RELAXATIONS):
        if (table[key+"_lower"] - table[key+"_upper"]).max() > EQUATION_TOLERANCE_MW:
            raise ValueError("Reversed flow interval")
    for inner, outer in NESTED:
        if ((table[outer+"_lower"] - table[inner+"_lower"]).max() > EQUATION_TOLERANCE_MW
                or (table[inner+"_upper"] - table[outer+"_upper"]).max() > EQUATION_TOLERANCE_MW):
            raise ValueError(f"{outer} must include all flows in {inner}")


def _load(limits, solutions, reference, label):
    anchored, original = _read(solutions, reference, label)
    folder = limits / label
    receipt = json.loads((folder / "receipt.json").read_bytes())
    code = Path(norwegian_cut_limits.__file__).read_text(encoding="utf-8").encode()
    if (receipt["source"] != original or receipt["quarters"] != len(STUDY)
            or receipt["code_sha256"] != hashlib.sha256(code).hexdigest()
            or receipt["relaxations"] != {k: list(v) for k, v in RELAXATIONS.items()}
            or receipt["limits_sha256"] != _sha256(folder / "limits.csv")
            or anchored.primary_mw.abs().max() > 1e-9):
        raise ValueError("Unexpected counterfactuals, archived data or initial action requirements")
    config = {k: v for k, v in receipt.items() if k not in ("quarters", "solve_seconds", "limits_sha256")}
    rows = []
    elapsed = 0.
    for i in range(0, len(STUDY), CHUNK):
        part = json.loads((folder / f"part-{i:04d}.json").read_bytes())
        if (part["first"] != i or part["metadata"] != config or len(part["rows"]) != CHUNK
                or not np.isfinite(part["seconds"]) or part["seconds"] < 0):
            raise ValueError("Inconsistent restriction experiment records")
        rows.extend(part["rows"])
        elapsed += part["seconds"]
    table = pd.DataFrame(rows, index=STUDY)
    table.index.name = "utc_start"
    if (table.to_csv(lineterminator="\n").encode() != (folder / "limits.csv").read_bytes()
            or elapsed != receipt["solve_seconds"]):
        raise ValueError("Counterfactual output differs from solve records")
    table["scheduled_lower"] = anchored.lower_mw
    table["scheduled_upper"] = anchored.upper_mw
    table["point_mw"] = anchored.default_mw
    _check_intervals(table)
    return table, receipt


def _case(table, meter):
    if not meter.index.equals(table.index) or not np.isfinite(meter).all():
        raise ValueError("Expected complete matching meter series")
    answer = {}
    floors = {}
    for key in ("scheduled", *RELAXATIONS):
        lower, upper = table[key+"_lower"], table[key+"_upper"]
        distance = np.maximum(0., np.maximum(lower - meter, meter - upper))
        floors[key] = distance
        answer[key] = {
            "mean_width_mw": float((upper-lower).clip(lower=0).mean()),
            "diagnostic_mae_floor_mw": float(distance.mean()),
            "max_distance_mw": float(distance.max()),
            "daily_floor_mw": {str(k): float(v) for k, v in distance.groupby(table.index.date).mean().items()},
            "meter_below_by_over_1_mw": int((lower-meter > 1).sum()),
            "meter_above_by_over_1_mw": int((meter-upper > 1).sum()),
            "outside_by_over_1_mw": int(distance.gt(1).sum()),
        }
    differences = {}
    for inner, outer in NESTED:
        delta = floors[inner] - floors[outer]
        widened = (table[outer+"_upper"] - table[inner+"_upper"]
                   + table[inner+"_lower"] - table[outer+"_lower"])
        differences[f"{inner}_to_{outer}"] = {
            "floor_reduction_mw": float(delta.mean()), "quarters_reducing_distance_over_1_mw": int(delta.gt(1).sum()),
            "quarters_widening_over_1_mw": int(widened.gt(1).sum()),
            "quarters_back_within_1_mw": int((floors[inner].gt(1) & floors[outer].le(1)).sum()),
        }
    return {
        "default_mae_mw": float((table.point_mw-meter).abs().mean()), "intervals": answer,
        "pairwise_changes": differences, "maximum_net_deviation_mw": float(table.max_net_deviation_mw.max()),
        "maximum_violation_mw": float(table.max_constraint_violation_mw.max()),
        "fallback_solves": int(table.fallback_solves.sum()),
    }


def validate(limits, solutions, observations):
    reference = json.loads(REFERENCE.read_bytes())
    inputs = {label: _load(limits, solutions, reference, label) for label in CASES}
    prior = json.loads(Path("docs/benchmarks/march-2026-cut-range.json").read_bytes())
    digest = _sha256(observations / "source-receipt.json")
    if digest != reference["sources"]["observation_receipt_sha256"]:
        raise ValueError("Unexpected meter archive")
    meter, _ = _meter_and_schedule(observations, "NO5", "NO2", STUDY)
    results = {}
    for label, (table, run) in inputs.items():
        score = _case(table, meter)
        baseline = prior["cases"][label]
        if (baseline["run"]["solutions_sha256"] != run["source"]["solutions_sha256"]
                or abs(baseline["diagnostic_mae_floor_mw"] - score["intervals"]["scheduled"]["diagnostic_mae_floor_mw"]) > 1e-6
                or abs(score["default_mae_mw"] - reference["cases"][label]["meter_mae_mw"]) > 1e-6):
            raise ValueError("Original cut flow or width study was not reproduced")
        results[label] = {**score, "limits_sha256": run["limits_sha256"], "solve_seconds": run["solve_seconds"],
                          "source_sha256": run["source"]["solutions_sha256"], "branch_counts": run["branch_counts"],
                          "code_sha256": run["code_sha256"]}
    return {
        "schema_version": 1, "scope": "NO5 to NO2 feasibility diagnostics only",
        "start": reference["start"], "end_exclusive": reference["end_exclusive"], "quarters": len(STUDY),
        "observation_receipt_sha256": digest, "cases": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("limits", "solutions", "observations", "output"):
        parser.add_argument("--"+key, type=Path, required=True)
    args = parser.parse_args()
    summary = validate(args.limits, args.solutions, args.observations)
    with args.output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(summary, indent=2, allow_nan=False, sort_keys=True) + "\n")
