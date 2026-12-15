"""Reproduce the July French grid dispatch and record both HiGHS solution methods."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from euroenergy.french_grid import _match, snapshot_inputs
from euroenergy.french_independent import CASES, save
from euroenergy.french_windows import FINGERPRINT, ROOT
from euroenergy.grid import EQUATION_TOLERANCE_MW, physical_dispatch
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256


REFERENCE = Path("docs/benchmarks/france-independent-2026.json")
WINDOW = "july"
METHODS = ("highs-ds", "highs-ipm")
FIELDS = ("up_mw", "down_mw", "unserved_mw", "unmodelled_injection_mw", "unmodelled_withdrawal_mw")


def inputs(root, allocations, original):
    report = json.loads(REFERENCE.read_bytes())
    if (report["plan_sha256"] != FINGERPRINT or report["forecast_eligible"] is not False
            or report["identical_arrays_and_scores"] is not True):
        raise ValueError("Expected the replicated French benchmark")
    panel = report["regional"]["windows"][WINDOW]
    study = report["grid"]["windows"][WINDOW]
    grid, cuts, times, _, grid_hash = snapshot_inputs(root, allocations, WINDOW, panel)
    path = original / (WINDOW + ".npz")
    if _sha256(path) != study["flows_sha256"] or grid_hash != study["grid_branches_sha256"]:
        raise ValueError("Different French grid comparison")
    with np.load(path, allow_pickle=False) as data:
        if (list(data["cases"]) != list(CASES[:2]) or list(data["branches"]) != list(grid.branches.index)
                or not np.array_equal(data["utc_start_ns"], pd.DatetimeIndex(times).as_unit("ns").asi8)):
            raise ValueError("Different grid case, branch or clock order")
        reference = data["flow_mw"]
    return grid, cuts, times, reference, digest(report)


def scheduled(powers):
    demand, generation, _, supply, absorption = powers
    return generation + supply - demand - absorption


def adjustment(actions):
    up, down, shed, supply, absorption = actions
    return up - down + shed + supply - absorption


def check_actions(powers, actions):
    load, gen, headroom = powers[:3]
    if (actions.shape != (5, len(load)) or not np.isfinite(actions).all()
            or np.min(actions) < -EQUATION_TOLERANCE_MW
            or np.max(actions[:3] - np.stack([headroom, gen, load])) > EQUATION_TOLERANCE_MW):
        raise ValueError("Infeasible redispatch or shed load")
    totals = actions.sum(axis=1)
    return {"objective": float(np.dot(totals, [1, 1, 10000, 100000, 100000])),
            "redispatch_mw": float(totals[0] + totals[1]), "unserved_mw": float(totals[2]),
            "artificial_mw": float(totals[3] + totals[4])}


def run(root, allocations, original, output):
    grid, _, times, reference, fingerprint = inputs(root, allocations, original)
    output.mkdir(parents=True, exist_ok=False)
    report = {"schema_version": 1, "forecast_eligible": False, "reference_digest": fingerprint, "solutions": []}
    for day, (stamp, dispatches) in enumerate(times.items()):
        for c, (case, powers) in enumerate(dispatches.items()):
            for method in METHODS:
                log = []
                started = perf_counter()
                flow, buses = physical_dispatch(
                    grid, scheduled(powers), powers[2], powers[1], powers[0], enforce_thermal=True,
                    prefer_ipm=method == "highs-ipm", solver_log=log,
                )
                seconds = perf_counter() - started
                if (len(log) != 1 or not np.isfinite(flow.values).all() or not np.isfinite(buses.values).all()
                        or buses.balance_residual_mw.abs().max() > EQUATION_TOLERANCE_MW
                        or (flow.abs() - grid.branches.rating_mw).max() > EQUATION_TOLERANCE_MW):
                    raise ValueError("Infeasible or unidentified grid solution")
                actions = buses[list(FIELDS)].to_numpy().T
                metrics = check_actions(powers, actions)
                if method == METHODS[0]:
                    metrics["max_original_gap_mw"] = _match(flow, reference[day, c], "Replayed July grid")
                path = output / f"{day}-{case}-{method}.npz"
                np.savez_compressed(path, flow_mw=flow.values, actions_mw=actions,
                                    bus_ids=np.asarray(grid.buses.index, dtype=str),
                                    branch_ids=np.asarray(grid.branches.index, dtype=str))
                row = {"utc_start": stamp.isoformat(), "case": case, "requested": method,
                       "used": log[0], "seconds": seconds, **metrics, "sha256": _sha256(path)}
                report["solutions"].append(row)
                print(stamp, case, method, log[0], round(seconds, 2), round(row["objective"], 6), flush=True)
    save(output / "summary.json", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    for key in ("allocations", "original", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    run(**vars(parser.parse_args()))
