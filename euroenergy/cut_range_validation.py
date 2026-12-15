"""Verify solved Norwegian cut intervals before opening the separate validation series."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.grid import EQUATION_TOLERANCE_MW
from euroenergy.norwegian_cut_range import CASES, CHUNK, REFERENCE, _fingerprint
from euroenergy.norwegian_spatial import STUDY
from euroenergy.sources import _sha256
from euroenergy.zonal_flow import _meter_and_schedule


METHODS = ("ds_primary", "ipm_primary", "ds_schedule", "ipm_schedule", "lower", "upper")
POINTS = ("default", "alternate", "midpoint")


def _close(x, y):
    return np.allclose(x, y, rtol=0, atol=EQUATION_TOLERANCE_MW)


def _check_range(frame):
    methods = [k + "_method" for k in METHODS]
    if (not frame.index.equals(STUDY) or not np.isfinite(frame.drop(columns=methods).to_numpy()).all()
            or not frame[methods].isin(["highs-ds", "highs-ipm", "highs-ds-no-presolve"]).all().all()):
        raise ValueError("Invalid timeline, solver identifiers or cut solutions")
    if (frame.max_net_deviation_mw.abs().max() > EQUATION_TOLERANCE_MW
            or frame.max_violation_mw.abs().max() > EQUATION_TOLERANCE_MW
            or frame.max_path_excess_mw.abs().max() > 2 * EQUATION_TOLERANCE_MW
            or frame.schedule_l1_mw.min() < -EQUATION_TOLERANCE_MW
            or frame.primary_mw.min() < -EQUATION_TOLERANCE_MW
            or not _close(frame.midpoint_mw, (frame.lower_mw + frame.upper_mw)/2)):
        raise ValueError("Invalid physical budget or cut midpoint")
    for key in POINTS:
        values = frame[key + "_mw"]
        if ((frame.lower_mw - values).max() > EQUATION_TOLERANCE_MW
                or (values - frame.upper_mw).max() > EQUATION_TOLERANCE_MW):
            raise ValueError("Solution outside the cut interval")


def verified_chunks(folder, config, solve_seconds):
    """Reassemble the fixed March week only when every block reproduces the run metadata."""
    rows, elapsed = [], 0.
    for i in range(0, len(STUDY), CHUNK):
        part = json.loads((folder / f"part-{i:04d}.json").read_bytes())
        if (part["first"] != i or part["metadata"] != config or len(part["rows"]) != CHUNK
                or not np.isfinite(part["seconds"]) or part["seconds"] < 0):
            raise ValueError("Mismatched or missing physical solve records")
        rows.extend(part["rows"])
        elapsed += part["seconds"]
    if elapsed != solve_seconds:
        raise ValueError("Solve times do not match")
    frame = pd.DataFrame(rows, index=STUDY)
    frame.index.name = "utc_start"
    return frame


def _read(folder, reference, label):
    path = folder / label / "solutions.csv"
    receipt = json.loads((path.parent / "receipt.json").read_bytes())
    config = _fingerprint(reference, label, pd.Series(receipt["cut_branches"]))
    config["dispatch_sha256"] = receipt["dispatch_sha256"]
    if (receipt["solutions_sha256"] != _sha256(path) or receipt["quarters"] != len(STUDY)
            or any(receipt[k] != v for k, v in config.items())):
        raise ValueError("Cut receipt or source digests do not match")
    frame = verified_chunks(path.parent, config, receipt["solve_seconds"])
    frame["midpoint_mw"] = (frame.lower_mw + frame.upper_mw) / 2
    if frame.to_csv(lineterminator="\n").encode() != path.read_bytes():
        raise ValueError("Cut CSV differs from individual solves")
    _check_range(frame)
    return frame, receipt


def _scores(frame, measured):
    """Bounds are a post-solve diagnostic. They must never be scored as predictions."""
    if not measured.index.equals(frame.index) or not np.isfinite(measured).all():
        raise ValueError("Expected complete aligned meter data")
    width = (frame.upper_mw - frame.lower_mw).clip(lower=0)
    lo, hi = frame.lower_mw - measured, frame.upper_mw - measured
    closest = np.maximum(0., np.maximum(lo, -hi))
    farthest = np.maximum(abs(lo), abs(hi))
    results = {}
    for key in POINTS:
        error = frame[key + "_mw"] - measured
        results[key] = {"mae_mw": float(error.abs().mean()), "bias_mw": float(error.mean()),
                        "daily_mae_mw": [float(x) for x in error.abs().resample("D").mean()]}
    raw = (frame.primary_ds_cut_mw - frame.primary_ipm_cut_mw).abs()
    final = (frame.default_mw - frame.alternate_mw).abs()
    return {
        "point_scores": results, "mean_width_mw": float(width.mean()), "max_width_mw": float(width.max()),
        "median_width_mw": float(width.median()), "quarters_wider_than_1_mw": int(width.gt(1).sum()),
        "quarters_wider_than_100_mw": int(width.gt(100).sum()),
        "quarters_allowing_both_signs_over_1_mw": int((frame.lower_mw.lt(-1) & frame.upper_mw.gt(1)).sum()),
        "meter_outside_by_over_1_mw": int(closest.gt(1).sum()),
        "diagnostic_mae_floor_mw": float(closest.mean()), "diagnostic_mae_ceiling_mw": float(farthest.mean()),
        "primary_difference_over_1_mw": int(raw.gt(1).sum()), "primary_mean_abs_difference_mw": float(raw.mean()),
        "schedule_difference_over_1_mw": int(final.gt(1).sum()), "schedule_mean_abs_difference_mw": float(final.mean()),
        "maximum_schedule_difference_mw": float(final.max()),
        "worst_net_deviation_mw": float(frame.max_net_deviation_mw.max()),
        "worst_path_excess_mw": float(frame.max_path_excess_mw.max()),
        "worst_constraint_violation_mw": float(frame.max_violation_mw.max()),
        "solver_counts": {k: frame[k + "_method"].value_counts().to_dict() for k in METHODS},
    }


def validate(solutions, spatial, observations):
    reference = json.loads(REFERENCE.read_bytes())
    # No meter or archived flow is opened before both cases have all 672 valid intervals.
    cases = {label: _read(solutions, reference, label) for label in CASES}
    receipt = _sha256(observations / "source-receipt.json")
    if receipt != reference["sources"]["observation_receipt_sha256"]:
        raise ValueError("Meter source differs from the original allocation study")
    measured, schedule = _meter_and_schedule(observations, "NO5", "NO2", STUDY)
    report = {
        "schema_version": 1, "scope": "NO5 to NO2 development replay, fixed national net exchange",
        "start": reference["start"], "end_exclusive": reference["end_exclusive"],
        "quarters": len(STUDY), "observation_receipt_sha256": receipt, "cases": {},
    }
    for label, (frame, metadata) in cases.items():
        folder = spatial.with_name(spatial.name + "-" + label)
        path = folder / "flows.csv"
        recorded = json.loads((folder / "summary.json").read_bytes())
        if (recorded["cut_branches"] != metadata["cut_branches"]
                or _sha256(path) != reference["cases"][label]["flows_sha256"]):
            raise ValueError("Expected the archived signed NO5 to NO2 cut")
        archived = pd.read_csv(path, index_col="utc_start", parse_dates=["utc_start"])
        if (not archived.index.equals(STUDY) or not _close(archived.meter_mw, measured)
                or not _close(archived.published_day_ahead_mw, schedule)
                or not _close(archived.model_mw, frame.default_mw)
                or not _close(archived.redispatch_mw, frame.default_redispatch_mw)
                or not _close(2*archived.rerouted_path_mw, frame.schedule_l1_mw)):
            raise ValueError("Original regional flow, action or validation series was not reproduced")
        result = _scores(frame, measured)
        if abs(result["point_scores"]["default"]["mae_mw"] - reference["cases"][label]["meter_mae_mw"]) > 1e-6:
            raise ValueError("Original meter score was not reproduced")
        report["cases"][label] = {
            "run": metadata, "archived_flows_sha256": reference["cases"][label]["flows_sha256"],
            "max_reproduction_difference_mw": float((archived.model_mw - frame.default_mw).abs().max()), **result,
        }
    base, revised = (report["cases"][k] for k in CASES)
    report["mae_improvement_mw"] = {
        k: base["point_scores"][k]["mae_mw"] - revised["point_scores"][k]["mae_mw"] for k in POINTS
    }
    report["gain_lower_bound_mw"] = base["diagnostic_mae_floor_mw"] - revised["diagnostic_mae_ceiling_mw"]
    report["gain_upper_bound_mw"] = base["diagnostic_mae_ceiling_mw"] - revised["diagnostic_mae_floor_mw"]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("solutions", "spatial", "observations", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    summary = validate(args.solutions, args.spatial, args.observations)
    with args.output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(summary, indent=2, allow_nan=False, sort_keys=True) + "\n")
