"""Compare JAO and nominal ratings on the same March NO5 to NO2 validation series."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import mauranger_limit
from euroenergy.cut_range_validation import POINTS, _check_range, _close, _read, _scores, verified_chunks
from euroenergy.mauranger_archive import verify_repeat
from euroenergy.mauranger_limit import ARCHIVE, LINE, RECEIPT_SHA256, SOURCE, load_limits
from euroenergy.norwegian_cut_range import CASES, REFERENCE
from euroenergy.norwegian_spatial import STUDY
from euroenergy.sources import _sha256
from euroenergy.zonal_flow import _meter_and_schedule


def _pair(directory, solutions, reference, label, ratings):
    old, source = _read(solutions, reference, label)
    folder = directory / label
    path = folder / "solutions.csv"
    receipt = json.loads((folder / "receipt.json").read_bytes())
    code = Path(mauranger_limit.__file__).read_text(encoding="utf-8").encode()
    if (receipt["source"] != source or receipt["branch"] != LINE or receipt["quarters"] != len(STUDY)
            or receipt["code_sha256"] != hashlib.sha256(code).hexdigest()
            or receipt["source_receipt_sha256"] != RECEIPT_SHA256 or receipt["solutions_sha256"] != _sha256(path)
            or receipt["nominal_mw"] != 1005.455):
        raise ValueError("Unmatched original solve, rating or grid branch")
    config = {k: v for k, v in receipt.items() if k not in ("quarters", "solve_seconds", "solutions_sha256")}
    new = verified_chunks(folder, config, receipt["solve_seconds"])
    new["midpoint_mw"] = (new.lower_mw + new.upper_mw)/2
    new["jao_limit_mw"] = ratings
    _check_range(new)
    if new.to_csv(lineterminator="\n").encode() != path.read_bytes():
        raise ValueError("Rating study CSV and solve receipts disagree")
    return old, new, receipt


def _differences(old, new, circuit, meter):
    if (not old.index.equals(new.index) or not old.index.equals(meter.index)
            or not circuit.index.equals(meter.index) or not np.isfinite(circuit).all()):
        raise ValueError("Expected complete matching flow, rating and meter data")
    exceeded = circuit.abs() > new.jao_limit_mw + 1e-5
    movement = new.default_mw - old.default_mw
    path_change = new.schedule_l1_mw - old.schedule_l1_mw
    same_actions = (new.primary_mw-old.primary_mw).abs() <= 1e-5
    same_budget = same_actions & path_change.abs().le(1e-5)
    # A tighter rating with unchanged action limits cannot improve minimum path deviation.
    tighter = new.jao_limit_mw.le(1005.455)
    if (tighter & same_actions & (path_change < -1e-4)).any():
        raise ValueError("A tighter line bound improved the path objective at fixed action limits")
    if (tighter & same_budget & ((new.lower_mw < old.lower_mw-1e-3) | (new.upper_mw > old.upper_mw+1e-3))).any():
        raise ValueError("The tightened cut interval is inconsistent with unchanged action and path budgets")
    delta = (new.default_mw-meter).abs() - (old.default_mw-meter).abs()
    return {
        "original_line_over_limit_quarters": int(exceeded.sum()),
        "primary_changed_quarters": int((~same_actions).sum()),
        "minimum_path_deviation_changed_quarters": int(path_change.abs().gt(1e-5).sum()),
        "path_rerouting_change_mwh": float(path_change.sum()/8),
        "default_change_over_1_mw": int(movement.abs().gt(1).sum()),
        "default_change_over_1_mw_at_previously_feasible_point": int((~exceeded & movement.abs().gt(1)).sum()),
        "mae_change_contribution_mw_previously_feasible": float(delta[~exceeded].sum()/len(delta)),
        "mae_change_contribution_mw_previously_over": float(delta[exceeded].sum()/len(delta)),
        "mean_abs_default_change_mw": float(movement.abs().mean()),
        "maximum_abs_default_change_mw": float(movement.abs().max()),
        "mae_change_mw": {
            k: float(((new[k+"_mw"]-meter).abs() - (old[k+"_mw"]-meter).abs()).mean()) for k in POINTS
        },
    }


def validate(directory, solutions, spatial, observations, repeat=None):
    ratings = load_limits()
    reference = json.loads(REFERENCE.read_bytes())
    pairs = {k: _pair(directory, solutions, reference, k, ratings) for k in CASES}
    if _sha256(observations / "source-receipt.json") != reference["sources"]["observation_receipt_sha256"]:
        raise ValueError("Different flow validation archive")
    meter, _ = _meter_and_schedule(observations, "NO5", "NO2", STUDY)
    results = {}
    for label, (old, new, receipt) in pairs.items():
        folder = spatial.with_name(spatial.name + "-" + label)
        recorded = json.loads((folder / "summary.json").read_bytes())
        archive = folder / "flows.csv"
        if (_sha256(archive) != reference["cases"][label]["flows_sha256"]
                or recorded["branches_with_two_confirmed_terminals"] != {LINE: -1}):
            raise ValueError("Unverified original Mauranger flow or cut series")
        flows = pd.read_csv(archive, index_col="utc_start", parse_dates=["utc_start"])
        if (not flows.index.equals(STUDY) or not _close(flows.model_mw, old.default_mw)
                or not _close(flows.meter_mw, meter)):
            raise ValueError("Unmatched original solution or meter")
        results[label] = {
            "scores": _scores(new, meter),
            "differences": _differences(old, new, flows.confirmed_terminals_mw, meter),
            "solve_seconds": receipt["solve_seconds"], "original_sha256": receipt["source"]["solutions_sha256"],
            "revised_sha256": receipt["solutions_sha256"], "solver_code_sha256": receipt["code_sha256"],
        }
    return {
        "schema_version": 1, "scope": "NO5 to NO2 March development replay, change one circuit rating",
        "source": SOURCE, "source_receipt_sha256": RECEIPT_SHA256,
        "retrieved_utc": json.loads((ARCHIVE / "archive-receipt.json").read_bytes())["retrieved_utc"],
        "branch": LINE, "terminal_pairs": len(ratings), "nominal_mw": 1005.455,
        "usage": "retrospective_day_ahead_base_case_sensitivity", "forecast_eligible": False,
        "repeat_capture": verify_repeat(repeat) if repeat is not None else None,
        "minimum_fmax_mw": float(ratings.min()), "maximum_fmax_mw": float(ratings.max()),
        "quarters": len(STUDY), "start": reference["start"], "end_exclusive": reference["end_exclusive"],
        "observation_receipt_sha256": reference["sources"]["observation_receipt_sha256"], "cases": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("directory", "solutions", "spatial", "observations", "output"):
        parser.add_argument("--"+key, type=Path, required=True)
    parser.add_argument("--repeat", type=Path)
    args = parser.parse_args()
    summary = validate(args.directory, args.solutions, args.spatial, args.observations, args.repeat)
    with args.output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(summary, indent=2, allow_nan=False, sort_keys=True) + "\n")
