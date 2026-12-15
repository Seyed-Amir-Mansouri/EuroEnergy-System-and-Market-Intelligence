"""Audit primal and dual vectors, independently reconstruct the network and match Swissgrid and A11 meters."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import balkan_grid_week as week
from euroenergy import march_grid_sequence as runs
from euroenergy.balkan_grid_week_audit import HOURS
from euroenergy.french_solvers import scheduled
from euroenergy.grid import _dispatch_lp
from euroenergy.grid import EQUATION_TOLERANCE_MW
from euroenergy.grid_routing import GridRouting
from euroenergy.grid_sequence import GAP_TOL, certify
from euroenergy.nordic_archive import CLOCK
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256
from euroenergy.swiss_allocation import CASES, WORKBOOK, WORKBOOK_SHA
from euroenergy.swiss_balance import _read_swissgrid_balance


SWISS = ["CH--"+neighbor for neighbor in runs.NEIGHBORS]
COLUMNS = ["physical_"+country+"_mw" for country in ("AT", "DE", "FR", "IT")]


def meter_panels():
    if _sha256(WORKBOOK) != WORKBOOK_SHA:
        raise ValueError("Swissgrid receipt changed")
    swiss = _read_swissgrid_balance(WORKBOOK, CLOCK)[COLUMNS].set_axis(SWISS, axis=1)
    report = json.loads(runs.WEEK.read_bytes())
    original = pd.DataFrame(report["net_meters_mw"], index=pd.DatetimeIndex(report["hours_utc"]))
    if (not swiss.index.equals(CLOCK) or not np.isfinite(swiss.values).all() or not original.index.equals(HOURS)
            or not np.isfinite(original.values).all() or original.shape != (168, 7) or report["meter_product"] != "A11"):
        raise ValueError("Incomplete or unexpected meter panel")
    return swiss, original


def errors(prediction, observed):
    if (not prediction.index.equals(observed.index) or not prediction.columns.equals(observed.columns)
            or not np.isfinite(prediction.values).all() or not np.isfinite(observed.values).all()):
        raise ValueError("Unmatched meter timing, geography or values")
    gap = prediction-observed
    return {"count": gap.size, "mae_mw": float(gap.abs().values.mean()), "bias_mw": float(gap.values.mean()),
            "by_border_mae_mw": gap.abs().mean().to_dict(), "by_border_bias_mw": gap.mean().to_dict(),
            "opposite": (prediction*observed < -1e-6).sum().to_dict(),
            "daily_mae_mw": gap.abs().resample("D").mean().mean(axis=1).tolist()}


def score(table, meters):
    swiss, original = meters
    predicted = pd.DataFrame([x["exports_mw"] for x in table], index=pd.DatetimeIndex([r["utc_start"] for r in table]))
    if (not predicted.index.equals(CLOCK) or set(predicted) != set(swiss) | set(original)
            or not np.isfinite(predicted.values).all()):
        raise ValueError("Missing or repeated grid observation")
    ch = predicted[SWISS]
    return {"swiss": errors(ch, swiss),
            "swiss_net_export_mae_mw": float((ch.sum(axis=1)-swiss.sum(axis=1)).abs().mean()),
            "balkan": errors(predicted[original.columns].resample("h").mean(), original),
            "redispatch_mwh": float(sum(r["redispatch_mw"] for r in table)/4),
            "additional_unserved_mwh": float(sum(r["unserved_mw"] for r in table)/4),
            "additional_artificial_mwh": float(sum(r["artificial_mw"] for r in table)/4),
            "solver_seconds": float(sum(r["seconds"] for r in table))}


def pair(first, second, spec, *, clock=CLOCK):
    if first.samefile(second):
        raise ValueError("Require two separate solver runs")
    data = [json.loads((p/"summary.json").read_bytes()) for p in (first, second)]
    for p, report in zip((first, second), data, strict=True):
        if (any(report[k] != v for k, v in spec.items()) or len(report["solutions"]) != len(clock)
                or {f.name for f in p.glob("*.npz")} != {f"{i:03}.npz" for i in range(len(clock))}
                or report["points_digest"] != digest([r["point_sha256"] for r in report["solutions"]])
                or not report["version"] or not np.isfinite(report["wall_seconds"])
                or not 0 < report["construction_seconds"] <= report["wall_seconds"]):
            raise ValueError("Different week, case or solver scope")
        for i, row in enumerate(report["solutions"]):
            if (not np.isfinite(row["seconds"]) or row["seconds"] <= 0 or row["iterations"] < 0
                    or row["utc_start"] != clock[i].isoformat() or _sha256(p/f"{i:03}.npz") != row["file_sha256"]):
                raise ValueError("Invalid runtime, chronology or grid checkpoint")
    a, b = data
    if (a["version"] != b["version"] or a["points_digest"] != b["points_digest"]
            or any({k: v for k, v in x.items() if k != "seconds"} != {k: v for k, v in y.items() if k != "seconds"}
                   for x, y in zip(a["solutions"], b["solutions"], strict=True))):
        raise ValueError("Solver sequence did not reproduce")
    return a, b


def check_point(grid, routing, cuts, powers, point, row, compiled):
    with np.load(point, allow_pickle=False) as archive:
        x, y = archive["primal"], archive["dual"]
    if week.array_digest(*powers) != row["inputs_sha256"] or week.array_digest(x, y) != row["point_sha256"]:
        raise ValueError("Different input or optimizer vector")
    objective, matrix, lower, upper = compiled
    load, gen, headroom = powers[:3]
    n, m = len(load), len(grid.branches)
    rhs = np.r_[scheduled(powers), np.zeros(matrix.shape[0]-n)]
    hi = upper.copy()
    hi[m+n:m+4*n] = np.r_[headroom, gen, load]
    checks = certify(matrix, objective, rhs, lower, hi, x, y)
    result = week.verify(x[:m], x[m+n:].reshape(5, n), powers, routing, cuts)
    if (any(result[k] != row[k] for k in result) or checks != row["certificate"]
            or abs(result["objective"]-float((x*objective).sum())) > 1e-6):
        raise ValueError("Changed dispatch statistics or certificate")
    return x[:m]


def check_cold(folder, previous, routing, cuts, powers, current, warm):
    file = folder/previous["file"]
    if _sha256(file) != previous["sha256"]:
        raise ValueError("Different cold-start dispatch")
    identity = {k: previous[k] for k in ("utc_start", "case", "inputs_sha256", "study_sha256")}
    flow, actions, receipt = week.read(file, identity)
    if any(previous[k] != v for k, v in receipt.items()):
        raise ValueError("Cold-start receipts disagree with the summary")
    metrics = week.verify(flow, actions, powers, routing, cuts)
    if (abs(metrics["objective"]-previous["objective"]) > 1e-6
            or abs(previous["objective"]-current["objective"]) > GAP_TOL
            or previous["inputs_sha256"] != current["inputs_sha256"]
            or any(metrics["exports_mw"][k] != v for k, v in previous["exports_mw"].items())):
        raise ValueError("Archived and chronological solves do not agree on inputs or cost")
    return ({"utc_start": previous["utc_start"], "seconds": previous["seconds"], **metrics},
            float(abs(flow-warm).max()))


def fixed_actions(routing, cuts, before, after, flow, actions, optimum):
    """Keep redispatch and controllable branches unchanged, then enforce passive network physics."""
    shift = scheduled(after)-scheduled(before)
    if np.max(abs(routing.members @ shift)) > EQUATION_TOLERANCE_MW:
        raise ValueError("Placement moved injection between AC components")
    candidate = flow.copy()
    candidate[routing.ac] += routing.passive_flows(shift)
    limits = np.array([after[2], after[1], after[0]])
    excess = float(np.max(np.abs(candidate)-routing.ratings, initial=0.))
    invalid = float(np.max(actions[:3]-limits, initial=0.))
    if max(excess, invalid) > EQUATION_TOLERANCE_MW:
        return None, excess, invalid
    result = week.verify(candidate, actions, after, routing, cuts)
    if result["objective"] < optimum-GAP_TOL:
        raise ValueError("Counterfactual improves on the certified optimum")
    return result, excess, invalid


def paired_results(before, adjusted, after, meter):
    available = [i for i, (row, _, _) in enumerate(adjusted) if row is not None]
    equivalent = [i for i in available if abs(adjusted[i][0]["objective"]-after[i]["objective"]) <= GAP_TOL]
    result = {"feasible_quarters": len(available), "same_cost_quarters": len(equivalent),
              "max_overload_mw": max(r[1] for r in adjusted), "max_action_excess_mw": max(r[2] for r in adjusted)}
    for label, indices in (("feasible", available), ("same_cost", equivalent)):
        if not indices:
            continue
        idx = CLOCK[indices]
        def table(rows):
            return pd.DataFrame([rows[i]["exports_mw"] for i in indices], index=idx)[SWISS]
        base, fixed, solved = table(before), table([r[0] for r in adjusted]), table(after)
        obs = meter.loc[idx]
        result[label] = {"reference_mae_mw": errors(base, obs)["mae_mw"],
                         "held_actions_mae_mw": errors(fixed, obs)["mae_mw"],
                         "reoptimized_mae_mw": errors(solved, obs)["mae_mw"],
                         "max_routing_difference_mw": float((solved-fixed).abs().values.max())}
    return result


def audit_case(root, case, meters, setup, market, archive, previous):
    grid, cuts, original, cold, common = setup
    spec = {**common, "case": case}
    schedules = original
    if case != "reference":
        from euroenergy.swiss_allocation import prepare

        schedules, spec["allocation"] = prepare(case, grid, original, market)
    first, second = root/case/"01", root/case/"02"
    report, other = pair(first, second, spec)
    rows = report["solutions"]
    routing = GridRouting(grid)
    blank = np.zeros(len(grid.buses))
    objective, lp, _ = _dispatch_lp(grid, blank, blank, blank, blank, True)
    lower, upper = np.array(lp["bounds"], dtype=float).T.copy()
    lower[np.isnan(lower)] = -np.inf
    upper[np.isnan(upper)] = np.inf
    compiled = objective, lp["A_eq"], lower, upper
    prior, differences, adjusted = [], [], []
    for i, (row, powers) in enumerate(zip(rows, schedules, strict=True)):
        warm = check_point(grid, routing, cuts, powers, first/f"{i:03}.npz", row, compiled)
        if case == "reference":
            metrics, maximum = check_cold(archive, cold[i], routing, cuts, powers, row, warm)
            prior.append(metrics)
            differences.append(maximum)
            with np.load(first/f"{i:03}.npz", allow_pickle=False) as f:
                previous.append((f["primal"], row))
        else:
            x = previous[i][0]
            m, n = len(grid.branches), len(grid.buses)
            adjusted.append(fixed_actions(routing, cuts, original[i], powers, x[:m],
                                          x[m+n:].reshape(5, n), row["objective"]))
    output = {**spec, **score(rows, meters), "version": report["version"],
              "points_digest": report["points_digest"], "identical_points": True,
              "construction_seconds": [r["construction_seconds"] for r in (report, other)],
              "wall_seconds": [r["wall_seconds"] for r in (report, other)],
              "repeated_solver_seconds": sum(r["seconds"] for r in other["solutions"]),
              "cold_retries": sum(r["cold_retry"] for r in rows),
              "maxima": {f: {k: max(r[f][k] for r in rows) for k in rows[0][f]} for f in ("certificate", "residuals")}}
    if prior:
        reference_score = score(prior, meters)
        expected = json.loads(runs.WEEK.read_bytes())["grids"]["original"]["reference"]["mae_mw"]
        if abs(reference_score["balkan"]["mae_mw"]-expected) > 1e-6:
            raise ValueError("Cold reference failed to reproduce the A11 score")
        changes = np.array([[abs(r["exports_mw"][k]-p["exports_mw"][k]) for k in cuts]
                            for r, p in zip(rows, prior, strict=True)])
        output["cold_start"] = reference_score
        output["solver_comparison"] = {
            "max_abs_objective_difference": max(abs(r["objective"]-p["objective"]) for r, p in zip(rows, prior, strict=True)),
            "max_abs_branch_difference_mw": max(differences),
            "max_abs_border_difference_mw": dict(zip(cuts, changes.max(axis=0).tolist(), strict=True)),
            "solver_time_ratio": reference_score["solver_seconds"]/output["solver_seconds"]}
    else:
        output["held_reference_actions"] = paired_results([p[1] for p in previous], adjusted, rows, meters[0])
    return output


def run(root, output, cases, market=runs.RUNS, archive=runs.ARCHIVE, reference=runs.REFERENCE):
    if output.exists() or len(set(cases)) != len(cases) or not cases or cases[0] != "reference":
        raise ValueError("Expected distinct cases and a fresh output")
    if any(not (root/case/rep/"summary.json").is_file() for case in cases for rep in ("01", "02")):
        raise ValueError("Finish both sequences for every case before auditing")
    meters = meter_panels()
    report = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_development_only",
              "swissgrid_sha256": WORKBOOK_SHA, "meter_evidence_digest": json.loads(runs.WEEK.read_bytes())["meter_evidence_digest"],
              "cases": {}}
    setup = runs.setup(market, archive, reference, "reference")
    previous = []
    for case in cases:
        print("Checking", case, flush=True)
        report["cases"][case] = audit_case(root, case, meters, setup, market, archive, previous)
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cases", nargs="+", choices=("reference", *CASES),
                        default=("reference", "documented", "canton", "high_voltage", "combined"))
    parser.add_argument("--market", type=Path, default=runs.RUNS)
    parser.add_argument("--archive", type=Path, default=runs.ARCHIVE)
    parser.add_argument("--reference", type=Path, default=runs.REFERENCE)
    run(**vars(parser.parse_args()))
