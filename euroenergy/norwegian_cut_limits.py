"""Diagnose NO5 to NO2 flow restrictions with fixed injections and unconstrained external path choices."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import cut_range, grid, zonal_flow
from euroenergy.cut_range_validation import _read
from euroenergy.norwegian_cut_range import CASES, CHUNK, REFERENCE, _part
from euroenergy.norwegian_spatial import STUDY
from euroenergy.sources import _sha256


# Preserve network equations, converter capacities and external link limits throughout.
RELAXATIONS = {
    "thermal": (), "without_line_limits": ("lines",), "without_transformer_limits": ("transformers",),
    "without_ac_limits": ("lines", "transformers"),
}


def limits(region, dispatch, anchor, signed):
    """Extrema given zero primary cost and the original redispatch allowance of 0.0001 MW."""
    n, m = len(region.branches), len(region.buses)
    objective, physical, _ = grid._dispatch_lp(region, *dispatch, enforce_thermal=True)
    # Zero primary cost implies no positive actions. Borrow exactly the same three caps
    # as the anchored run, dropping only its path-deviation variables and constraints.
    _, anchored, _ = grid._schedule_lp(
        np.zeros_like(objective), physical["A_eq"], physical["b_eq"], physical["bounds"], n, m, anchor, 0,
    )
    constraints = {**physical, "A_ub": anchored["A_ub"][-3:, :len(objective)], "b_ub": anchored["b_ub"][-3:]}
    weight = np.pad(signed.reindex(region.branches.index, fill_value=0).to_numpy(dtype=float), (0, len(objective)-n))
    result = {}
    residual, deviation, fallback = 0., 0., 0
    for case, kinds in RELAXATIONS.items():
        bounds = physical["bounds"].copy()
        for i in np.flatnonzero(region.branches.kind.isin(kinds)):
            bounds[i] = (None, None)
        constraints["bounds"] = bounds
        for direction, factor in (("lower", 1), ("upper", -1)):
            log = []
            vector = grid._solve_grid_lp(factor * weight, retry_infeasible=True, solver_log=log, **constraints)
            fallback += int(log[0] != "highs-ds")
            residual = max(residual, cut_range._validate(vector, constraints))
            changes = anchor[0] @ vector[:n] - anchor[1]
            deviation = max(deviation, abs(float(changes.sum())))
            if abs(vector[n+3*m:]).sum() > 1e-5 or deviation > grid.EQUATION_TOLERANCE_MW:
                raise ValueError("Nonzero shortage, residual supply or national exchange change")
            result[f"{case}_{direction}"] = float(weight @ vector)
    return {**result, "max_constraint_violation_mw": residual, "max_net_deviation_mw": deviation,
            "fallback_solves": fallback}


def _metadata(receipt, region):
    path = Path(__file__)
    return {"schema_version": 1, "source": receipt, "relaxations": {k: list(v) for k, v in RELAXATIONS.items()},
            "code_sha256": hashlib.sha256(path.read_text(encoding="utf-8").encode()).hexdigest(),
            "branch_counts": {k: int(v) for k, v in region.branches.kind.value_counts().items()}}


def generate(replay, grid_dir, registry, crosswalk, country_assignments, spatial, solutions, output, label):
    reference = json.loads(REFERENCE.read_bytes())
    original, receipt = _read(solutions, reference, label)
    for folder, hashes in ((replay, receipt["replay_sha256"]), (grid_dir, receipt["grid_sha256"]),
                           (spatial, receipt["spatial_files_sha256"])):
        if any(_sha256(folder / f) != h for f, h in hashes.items()):
            raise ValueError("Expected identical network, market and spatial inputs")
    if original.primary_mw.abs().max() > 1e-9:
        raise ValueError("This restriction experiment requires zero primary actions in every quarter")
    allocation = ({"norway_spatial": spatial, "spatial_demand": "all", "spatial_hydro": True}
                  if label == "both" else {})
    region, powers, boundary, signed, _, timeline, digest, _ = zonal_flow._prepare_regional_flow(
        replay, grid_dir, registry, crosswalk, "NO5", "NO2", country_assignments=country_assignments,
        preserve_net=True, **allocation,
    )
    inputs = hashlib.sha256(powers.astype("<f8").tobytes() + boundary.targets.astype("<f8").tobytes()).hexdigest()
    if (inputs != receipt["dispatch_sha256"] or signed.to_dict() != receipt["cut_branches"]
            or not timeline.equals(STUDY) or digest != receipt["registry_sha256"]):
        raise ValueError("Mismatched regional inputs")
    directions = boundary.anchor(region)
    config = _metadata(receipt, region)
    dest = output / label
    dest.mkdir(parents=True, exist_ok=True)

    def solve(i):
        return limits(region, powers[i], (directions, boundary.targets[i]), signed)

    rows, elapsed = [], 0.
    for i in range(0, len(timeline), CHUNK):
        part = _part(dest / f"part-{i:04d}.json", range(i, i + CHUNK), config, solve)
        rows.extend(part["rows"])
        elapsed += part["seconds"]
        if len(rows) % 96 == 0:
            print(label, len(rows), "quarters", round(elapsed, 2), "solve seconds", flush=True)
    result = pd.DataFrame(rows, index=timeline)
    result.index.name = "utc_start"
    path = dest / "limits.csv"
    result.to_csv(path, lineterminator="\n")
    report = {**config, "quarters": len(timeline), "solve_seconds": elapsed, "limits_sha256": _sha256(path)}
    (dest / "receipt.json").write_text(json.dumps(report, sort_keys=True, indent=2, allow_nan=False) + "\n",
                                       encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("replay", "grid-dir", "registry", "crosswalk", "country-assignments", "spatial", "solutions", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--cases", nargs="+", choices=CASES, default=CASES)
    args = vars(parser.parse_args())
    for name in args.pop("cases"):
        generate(**args, label=name)
