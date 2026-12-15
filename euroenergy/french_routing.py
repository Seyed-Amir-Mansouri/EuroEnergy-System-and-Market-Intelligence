"""Diagnose the French transfer regression without changing dispatch or selecting a meter fit."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import numpy as np

from euroenergy.french_independent import CASES, save
from euroenergy.french_route_bounds import solutions
from euroenergy.french_solvers import METHODS, REFERENCE, WINDOW, adjustment, inputs, scheduled
from euroenergy.french_windows import BORDERS, ROOT
from euroenergy.grid_routing import GridRouting
from euroenergy.sources import _sha256


def _check(left, right, tol=1e-5):
    if np.shape(left) != np.shape(right) or not np.allclose(left, right, rtol=0, atol=tol):
        raise ValueError("Different French dispatch, scores or bounds")


def _ranges(routing, directions, flow, net, cuts):
    points = routing.limits(flow, directions)
    values = np.einsum("ij,ikj->ik", directions, points)
    # Check every expanded endpoint, including branch angles, independently of the reduced LP.
    checks = [routing.audit(f, net) for pair in points for f in pair]
    return ({key: bounds.tolist() for key, bounds in zip(cuts, values, strict=True)},
            {key: max(row[key] for row in checks) for key in checks[0]})


def _attribution(routing, grid, cuts, equal, profile):
    p, before, a = equal
    q, after, b = profile
    parts, imbalances, error = routing.decompose(before, after, {
        "demand": p[0] - q[0], "generation": q[1] - p[1], "redispatch": adjustment(b) - adjustment(a),
    })
    if max(imbalances["demand"], imbalances["generation"]) > 1e-6:
        raise ValueError("French location changes must balance within each passive component")
    # Superpose the two balanced shifts without changing redispatch or controls.
    # This point can violate ratings. Never count it as a valid dispatch.
    direct = before + parts["demand"] + parts["generation"]
    excess = np.abs(direct) - routing.ratings
    overloaded = {}
    for i in np.flatnonzero(excess > 1e-4):
        branch = grid.branches.iloc[i]
        overloaded[grid.branches.index[i]] = {
            "kind": branch.kind, "areas": list(grid.buses.area.loc[[branch.bus0, branch.bus1]]),
            "rating_mw": float(branch.rating_mw), "excess_mw": float(excess[i]),
        }
    contributions = {}
    for border, signs in cuts.items():
        row = {key: float(signs @ value) for key, value in parts.items()}
        _check(sum(row.values()), signs @ (after - before), 1e-4)
        contributions[border] = row
    return {"contributions_mw": contributions, "max_component_imbalance_mw": imbalances,
            "max_reconstruction_error_mw": error, "direct_overloads": overloaded}


def _full_comparison(path, folder, fingerprint, routing, records):
    result = json.loads(path.read_bytes())
    if (result["forecast_eligible"] is not False or result["solver_sha256"] != _sha256(folder / "summary.json")
            or result["reference_digest"] != fingerprint or result["border"] != "DE-LU"
            or result["full_variables"] != routing.n + routing.m or result["reduced_variables"] != len(routing.chords)):
        raise ValueError("Incompatible angle cross-check")
    worst = 0.
    for ref, row in zip(result["results"], records, strict=True):
        if any(ref[k] != row[k] for k in ("case", "requested", "utc_start")):
            raise ValueError("Full angle comparison order changed")
        _check(ref["reduced_mw"], row["ranges_mw"]["DE-LU"])
        _check(ref["full_mw"], ref["reduced_mw"], 1e-4)
        gap = float(np.max(np.abs(np.subtract(ref["full_mw"], ref["reduced_mw"]))))
        _check(gap, ref["max_difference_mw"])
        worst = max(worst, gap)
    totals = {}
    for method in ("full", "reduced"):
        series = [result[method + "_initialization_seconds"]] + [row[method + "_seconds"] for row in result["results"]]
        if not np.isfinite(series).all() or min(series) <= 0:
            raise ValueError("Invalid routing timings")
        totals[method] = {"variables": result[method + "_variables"], "setup_seconds": series[0],
                          "total_seconds_including_setup": sum(series)}
    return {"endpoints": 2 * len(records), "border": "DE-LU", "max_error_mw": worst, **totals}


def _score(rows, observed):
    simulated = np.array([[r["exports_mw"][b] for b in observed] for r in rows])
    limits = np.array([[r["ranges_mw"][b] for b in observed] for r in rows])
    target = np.column_stack(list(observed.values()))
    if (simulated.shape != target.shape or not np.isfinite(target).all() or len(target) != 7
            or np.any(limits[:, :, 0] > simulated + 1e-5) or np.any(limits[:, :, 1] < simulated - 1e-5)):
        raise ValueError("Different meter panel or inconsistent routing bounds")
    error = np.abs(simulated - target)
    outside = np.maximum(0., np.maximum(limits[:, :, 0] - target, target - limits[:, :, 1]))
    widths = limits[:, :, 1] - limits[:, :, 0]
    return {
        "pairs": error.size, "mae_mw": float(error.mean()),
        "marginal_lower_bound_mae_mw": float(outside.mean()),
        "outside_by_over_1mw": int((outside > 1.).sum()),
        "solver_counts": dict(Counter(r["used"] for r in rows)),
        "dispatch_seconds": sum(r["seconds"] for r in rows),
        **{key.replace("_mw", "_mwh"): sum(r[key] for r in rows) / 4
           for key in ("redispatch_mw", "unserved_mw", "artificial_mw")},
        "borders": {b: {"mae_mw": float(error[:, i].mean()),
                        "outside_by_over_1mw": int((outside[:, i] > 1.).sum()),
                        "marginal_lower_bound_mae_mw": float(outside[:, i].mean()),
                        "widths_mw": widths[:, i].tolist()}
                    for i, b in enumerate(observed)},
    }


def _summarize(rows, decompositions, differences):
    # The meter data enter only after saving both solver outputs and deriving all bounds.
    benchmark = json.loads(REFERENCE.read_bytes())
    comparison = benchmark["meter"]["windows"][WINDOW]["comparison"]
    observed = comparison["observed_exports_mw"]
    original = benchmark["grid"]["windows"][WINDOW]["samples"]
    if set(observed) != {"BE", "DE-LU", "ES", "IT-NORD"}:
        raise ValueError("Expected the four complete native-quarter borders")
    out = {}
    for method in METHODS:
        scores = {}
        for case in CASES[:2]:
            selected = [r for r in rows if r["case"] == case and r["requested"] == method]
            if [x["utc_start"] for x in selected] != [x["utc_start"] for x in original]:
                raise ValueError("Changed meter comparison dates")
            scores[case] = _score(selected, observed)
            if method == METHODS[0]:
                _check(scores[case]["mae_mw"], comparison["cases"][case]["overall"]["mae_mw"])
        diag = [x for x in decompositions if x["requested"] == method]
        totals = {}
        for b in BORDERS:
            breakdown = [x["contributions_mw"][b] for x in diag]
            mean = {k: float(np.mean([x[k] for x in breakdown])) for k in breakdown[0]}
            totals[b] = {**mean, "net": sum(mean.values()),
                         "location": mean["demand"] + mean["generation"],
                         "redispatch_and_controls": mean["redispatch"] + mean["controls"]}
            if method == METHODS[0]:
                _check(totals[b]["net"], benchmark["mean_export_shift_mw"][WINDOW][b])
        counts = Counter(k for x in diag for k in x["direct_overloads"])
        out[method] = {
            "cases": scores, "mean_export_change_mw": totals, "direct_rating_exceedances": dict(counts),
            "snapshots_with_direct_overload": sum(bool(x["direct_overloads"]) for x in diag),
            "max_direct_overload_mw": max((row["excess_mw"] for x in diag for row in x["direct_overloads"].values()),
                                          default=0.),
        }
    return {
        "by_requested_method": out,
        "max_branch_change_across_methods_mw": max(x["max_branch_change_mw"] for x in differences),
        "max_objective_difference": max(x["objective_gap"] for x in differences),
        "max_cut_change_across_methods_mw": {b: max(abs(x["cut_changes_mw"][b]) for x in differences) for b in BORDERS},
        "max_reconstruction_error_mw": max(x["max_reconstruction_error_mw"] for x in decompositions),
        "max_endpoint_errors_mw": {k: max(x["endpoint_errors_mw"][k] for x in rows) for k in rows[0]["endpoint_errors_mw"]},
    }


def run(root, allocations, original, folder, check, output):
    if output.exists():
        raise FileExistsError(output)
    grid, cuts, times, reference, fingerprint = inputs(root, allocations, original)
    if list(cuts) != list(BORDERS):
        raise ValueError("Incomplete French model endpoints")
    routing = GridRouting(grid)
    records, decompositions, differences = [], [], []
    directions = np.stack(list(cuts.values()))
    grouped = defaultdict(dict)
    for day, case, method, powers, flow, actions, row in solutions(folder, grid, times, reference, fingerprint):
        net = scheduled(powers) + adjustment(actions)
        residuals = routing.audit(flow, net)
        limits, checks = _ranges(routing, directions, flow, net, cuts)
        records.append({**row, "grid_errors_mw": residuals, "endpoint_errors_mw": checks, "ranges_mw": limits,
                        "exports_mw": {k: float(sign @ flow) for k, sign in cuts.items()}})
        grouped[day][case, method] = (powers, flow, actions, row)
    for day, stamp in enumerate(times):
        for method in METHODS:
            result = _attribution(routing, grid, cuts, *(grouped[day][k, method][:3] for k in CASES[:2]))
            decompositions.append({"utc_start": stamp.isoformat(), "requested": method, **result})
        for case in CASES[:2]:
            a, b = (grouped[day][case, key] for key in METHODS)
            diff = b[1] - a[1]
            differences.append({"utc_start": stamp.isoformat(), "case": case,
                                "distinct_methods": a[3]["used"] != b[3]["used"],
                                "objective_gap": abs(a[3]["objective"] - b[3]["objective"]),
                                "max_branch_change_mw": float(np.max(np.abs(diff))),
                                "cut_changes_mw": {k: float(v @ diff) for k, v in cuts.items()}})
    cross_check = _full_comparison(check, folder, fingerprint, routing, records)
    summary = _summarize(records, decompositions, differences)
    save(output, {
        "schema_version": 1, "purpose": "retrospective_routing_diagnostic", "forecast_eligible": False,
        "reference_digest": fingerprint, "solver_sha256": _sha256(folder / "summary.json"),
        "controls": len(routing.controls), "passive_branches": len(routing.ac),
        "passive_components_including_isolated": int(routing.count),
        "endpoints_checked": len(records) * len(cuts) * 2, "full_comparison": cross_check,
        "summary": summary, "solutions": records, "decomposition": decompositions, "solver_changes": differences,
    })
    print("Verified", len(records), "grid solutions and", len(records) * len(cuts) * 2, "routing endpoints")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    for key in ("allocations", "original", "folder", "check", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    run(**vars(parser.parse_args()))
