"""Independent fixed-injection LP to isolate influential ratings in the Norwegian cut range."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd
from scipy.optimize import linprog

from euroenergy.cut_range import _validate
from euroenergy.grid import EQUATION_TOLERANCE_MW, _dispatch_lp
from euroenergy.norwegian_cut_range import REFERENCE
from euroenergy.norwegian_spatial import STUDY
from euroenergy.sources import _sha256
from euroenergy.zonal_flow import _prepare_regional_flow


def fixed_grid(region, signed, dispatch):
    """Eliminate all bus adjustments, including the 0.0001 MW allowance."""
    n = len(region.branches)
    keep = n + len(region.buses)
    _, problem, _ = _dispatch_lp(region, *dispatch, enforce_thermal=True)
    weight = np.pad(signed.reindex(region.branches.index, fill_value=0).to_numpy(dtype=float), (0, keep-n))
    return weight, problem["A_eq"][:, :keep], problem["bounds"][:keep]


def extremum(coefficients, limits, injection, objective, n):
    rhs = np.pad(injection, (0, coefficients.shape[0]-len(injection)))
    constraints = dict(A_eq=coefficients, b_eq=rhs, bounds=limits)
    result = linprog(objective, method="highs-ds", **constraints)
    if not result.success:
        raise ValueError(f"Infeasible fixed-injection flow: {result.message}")
    residual = _validate(result.x, constraints)
    # Increasing a symmetric rating raises the upper and lowers the lower bound.
    # Return the predicted increase in feasible reach per extra MW on that branch.
    value = result.lower.marginals[:n] - result.upper.marginals[:n]
    ratings = np.array([b[1] for b in limits[:n]])
    active = np.abs(np.abs(result.x[:n])-ratings) <= 1e-5
    if not np.isfinite(value).all() or value.min() < -1e-7 or (value[~active] > 1e-7).any():
        raise ValueError("Invalid rating sensitivities or complementary slackness")
    return result.x, residual, active, np.maximum(0., value)


def screen(region, powers, signed, boundary, expected):
    n = len(region.branches)
    weight, coefficients, bounds = fixed_grid(region, signed, powers[0])
    rows = []
    border = boundary.anchor(region)
    stats = dict(max_violation_mw=0., max_net_change_mw=0., max_endpoint_change_mw=0.)
    for sign, side in ((1, "lower"), (-1, "upper")):
        values, counts, positive = np.zeros(n), np.zeros(n, dtype=int), np.zeros(n, dtype=int)
        for t, dispatch in enumerate(powers):
            solution, violation, active, marginal = extremum(coefficients, bounds, dispatch[0], sign*weight, n)
            net = abs(float(np.sum(border @ solution[:n]-boundary.targets[t])))
            difference = float(sign * (weight @ solution - expected["thermal_"+side].iat[t]))
            if difference < -EQUATION_TOLERANCE_MW or net > EQUATION_TOLERANCE_MW:
                raise ValueError("Fixed injections must be nested within earlier limits and preserve national exchange")
            stats["max_violation_mw"] = max(stats["max_violation_mw"], violation)
            stats["max_net_change_mw"] = max(stats["max_net_change_mw"], net)
            stats["max_endpoint_change_mw"] = max(stats["max_endpoint_change_mw"], abs(difference))
            counts += active
            positive += marginal > 1e-7
            values += marginal
        for i, (branch_id, branch) in enumerate(region.branches.iterrows()):
            if counts[i]:
                rows.append({
                    "side": side, "branch": branch_id, "kind": branch.kind, "rating_mw": float(branch.rating_mw),
                    "at_limit_quarters": int(counts[i]), "positive_marginal_quarters": int(positive[i]),
                    "mean_reach_per_mw": float(values[i]/len(powers)),
                })
    return rows, stats


def audit(replay, grid_dir, registry, crosswalk, country_assignments, spatial, limits):
    reference = json.loads(REFERENCE.read_bytes())
    for directory, hashes in ((replay, reference["sources"]["replay_sha256"]),
                             (grid_dir, reference["sources"]["grid_sha256"]),
                             (spatial, reference["spatial_files_sha256"])):
        if any(_sha256(directory / file) != digest for file, digest in hashes.items()):
            raise ValueError("Inputs differ from the original allocation study")
    region, powers, boundary, signed, _, timeline, digest, _ = _prepare_regional_flow(
        replay, grid_dir, registry, crosswalk, "NO5", "NO2", country_assignments=country_assignments,
        preserve_net=True, norway_spatial=spatial, spatial_demand="all", spatial_hydro=True,
    )
    receipt = json.loads((limits / "both/receipt.json").read_bytes())
    path = limits / "both/limits.csv"
    if (digest != reference["sources"]["registry_sha256"] or signed.to_dict() != receipt["source"]["cut_branches"]
            or not timeline.equals(STUDY) or receipt["limits_sha256"] != _sha256(path)):
        raise ValueError("Unexpected geography, target dates or thermal limits")
    expected = pd.read_csv(path, index_col="utc_start", parse_dates=["utc_start"])
    if not expected.index.equals(STUDY) or not np.isfinite(expected.to_numpy()).all():
        raise ValueError("Incomplete or nonfinite restriction results")
    started = perf_counter()
    rows, stats = screen(region, powers, signed, boundary, expected)
    return {
        "schema_version": 1, "scope": "NO5 to NO2, combined allocation, fixed injections, free boundary paths",
        "limits_sha256": receipt["limits_sha256"], "grid_sha256": reference["sources"]["grid_sha256"],
        "start": reference["start"], "end_exclusive": reference["end_exclusive"], "quarters": len(timeline),
        "solve_seconds": perf_counter()-started, "solver": "highs-ds", **stats, "bindings": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("replay", "grid-dir", "registry", "crosswalk", "country-assignments", "spatial", "limits", "output"):
        parser.add_argument("--"+key, type=Path, required=True)
    args = vars(parser.parse_args())
    output = args.pop("output")
    summary = audit(**args)
    with output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(summary, indent=2, allow_nan=False, sort_keys=True) + "\n")
