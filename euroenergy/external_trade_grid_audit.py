"""Audit March grid checkpoints and compare signed external flows with independent metered exchanges."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import march_sequence_audit as audit
from euroenergy.balkan_grid_week import read, verify
from euroenergy.external_trade import national, validation
from euroenergy.external_trade_grid import OUTSIDE, PAIRS, PLACEMENTS, label, setup
from euroenergy.french_solvers import scheduled
from euroenergy.grid import EQUATION_TOLERANCE_MW, _dispatch_lp
from euroenergy.grid_routing import GridRouting
from euroenergy.grid_sequence import GAP_TOL
from euroenergy.march_grid_sequence import ARCHIVE, COLD_REFERENCE, cold_digest
from euroenergy.nordic_archive import CLOCK
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256


REFERENCE = Path("docs/benchmarks/march-2026-swiss-grid-sequence.json")
LINKS = [label(p) for p in PAIRS]
POLAND = label(("PL", "UA-IPS"))


def observations(data, attempts, sources):
    values, records = validation(data, attempts)
    if sources != records:
        raise ValueError("Different market and network observation sources")
    observed = {}
    for pair in PAIRS:
        for a, b in (pair, pair[::-1]):
            row = records["documents"][f"A11-{a}-to-{b}"]
            if row["native_minutes"] != (15 if label(pair) == POLAND else 60) or row["missing_utc"]:
                raise ValueError("Unexpected meter coverage")
        observed[label(pair)] = values["A11", pair]
    return pd.DataFrame(observed)


def panel(table, *, clock=CLOCK):
    frame = pd.DataFrame([r["exports_mw"] for r in table], index=pd.DatetimeIndex([r["utc_start"] for r in table]))
    if (not frame.index.equals(clock) or not np.isfinite(frame.values).all()
            or not np.array_equal(frame["GR--AL"], -frame["AL-to-GR"])):
        raise ValueError("External flow orientation or time mismatch")
    return frame


def scores(table, meters, observed):
    simulated = panel(table)
    swiss, balkan = meters
    # Greece–Albania already enters the external panel. Exclude it from the neighboring cuts.
    other = balkan.drop(columns=["GR--AL"])
    mean = simulated.resample("h").mean()
    target = observed.resample("h").mean()
    if not np.allclose(target["AL-to-GR"], -balkan["GR--AL"], rtol=0., atol=1e-6):
        raise ValueError("Conflicting Albania meter sign or scope")
    hourly = audit.errors(mean[LINKS], target[LINKS])
    poland = audit.errors(simulated[[POLAND]], observed[[POLAND]])
    return {"external_hourly": hourly, "poland_quarter_hourly": poland,
            "other_balkan_hourly": audit.errors(mean[other.columns], other),
            "swiss_quarter_hourly": audit.errors(simulated[swiss.columns], swiss),
            "external_net_position_mae_mw": {
                z: float((mean[cols].sum(axis=1)-target[cols].sum(axis=1)).abs().mean())
                for z in sorted(OUTSIDE) if (cols := [label(p) for p in PAIRS if national(p)[1] == z])}}


def check_positions(row, grid, powers):
    worst = 0.
    for z in OUTSIDE:
        external = scheduled(powers)[grid.buses.area.eq(z)].sum()
        exported = sum(row["exports_mw"][label(p)] for p in PAIRS if national(p)[1] == z)
        worst = max(worst, abs(external-exported))
    if not np.isfinite(row["artificial_mw"]) or worst > 1e-4 or row["artificial_mw"] > EQUATION_TOLERANCE_MW:
        raise ValueError("Unreconciled exterior position or additional grid assistance")
    return float(worst)


def compile_dispatch(grid):
    blank = np.zeros(len(grid.buses))
    objective, lp, _ = _dispatch_lp(grid, blank, blank, blank, blank, True)
    lower, upper = np.array(lp["bounds"], dtype=float).T.copy()
    lower[np.isnan(lower)] = -np.inf
    upper[np.isnan(upper)] = np.inf
    return objective, lp["A_eq"], lower, upper


def cold_points(archive, reference, schedules, routing, cuts):
    source = json.loads((archive/"summary.json").read_bytes())
    original = [row for row in source["solutions"] if row["market_case"] == "reference"]
    if cold_digest(original) != COLD_REFERENCE:
        raise ValueError("Changed prior cold dispatch")
    result = []
    for row, warm, powers in zip(original, reference, schedules, strict=True):
        path = archive/row["file"]
        identity = {k: row[k] for k in ("utc_start", "case", "inputs_sha256", "study_sha256")}
        if (_sha256(path) != row["sha256"] or row["utc_start"] != warm["utc_start"]
                or warm["inputs_sha256"] != row["inputs_sha256"]):
            raise ValueError("Changed cold-start point")
        flow, actions, _ = read(path, identity)
        metrics = verify(flow, actions, powers, routing, cuts)
        if abs(metrics["objective"]-warm["objective"]) > GAP_TOL:
            raise ValueError("Cold dispatch exceeds optimality tolerance")
        result.append({"utc_start": row["utc_start"], **metrics})
    return result


def complete_hours(keep):
    indices = pd.Index(keep)
    if not indices.is_unique or not indices.isin(range(len(CLOCK))).all():
        raise ValueError("Invalid subset of March quarters")
    return CLOCK[::4][np.isin(np.arange(len(CLOCK)), keep).reshape(-1, 4).all(axis=1)]


def controlled(first, previous, current, routing, cuts, observed):
    """Hold the site dispatch and controllable branches fixed while moving exterior injections."""
    before, initial = previous
    after, solved = current
    feasible, same_cost, shifts, overloads, unbalanced = {}, [], [], [], []
    m, n = routing.m, routing.n
    for i, (a, b) in enumerate(zip(before, after, strict=True)):
        if max(abs(routing.members @ (scheduled(b)-scheduled(a)))) > EQUATION_TOLERANCE_MW:
            unbalanced.append(i)
            continue
        with np.load(first/f"{i:03}.npz", allow_pickle=False) as pack:
            x = pack["primal"]
        trial, excess, invalid = audit.fixed_actions(routing, cuts, a, b, x[:m], x[m+n:].reshape(5, n),
                                                   solved[i]["objective"])
        if invalid > EQUATION_TOLERANCE_MW:
            raise ValueError("Exterior placement changed the domestic action set")
        overloads.append(excess)
        if trial is None:
            continue
        feasible[i] = trial["exports_mw"]
        if abs(trial["objective"]-solved[i]["objective"]) <= GAP_TOL:
            same_cost.append(i)
            shifts.append(max(abs(feasible[i][k]-solved[i]["exports_mw"][k]) for k in LINKS))
    summary = {"feasible_quarters": len(feasible), "component_mismatch_quarters": len(unbalanced),
               "worst_overload_mw": max(overloads, default=None), "same_cost_quarters": len(same_cost),
               "largest_equal_cost_difference_mw": max(shifts, default=None)}
    for key, keep in (("feasible", list(feasible)), ("same_cost", same_cost)):
        hours = complete_hours(keep)
        summary[key+"_hours"] = len(hours)
        if len(hours):
            held = pd.DataFrame([feasible[i] for i in keep], index=CLOCK[keep])
            target = observed[LINKS].resample("h").mean().loc[hours]
            summary[key+"_mae_mw"] = {
                name: audit.errors(tbl[LINKS].resample("h").mean().loc[hours], target)["mae_mw"]
                for name, tbl in (("sites", panel(initial)), ("held", held), ("terminals", panel(solved)))}
    return summary


def run(root, output, archive=ARCHIVE, data=Path("data"), attempts=2):
    market = root/"run-01"
    report = json.loads((market/"replay.json").read_bytes())
    proof = json.loads((root/"verification.json").read_bytes())
    if (proof["replay_sha256"] != [_sha256(root/f"run-{i}"/"replay.json") for i in ("01", "02")]
            or proof["matching_market_exports"] != 18 or proof["forecast_eligible"]):
        raise ValueError("Grid requires verified matching market results")
    observations_mw = observations(data, attempts, report["validation_sources"])
    meters = audit.meter_panels()
    recorded = json.loads(REFERENCE.read_bytes())["cases"]["reference"]
    results = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_development_only",
               "market_verification_sha256": _sha256(root/"verification.json"),
               "meter_evidence_digest": digest(report["validation_sources"]), "cases": {}}
    previous = None
    for mode in PLACEMENTS:
        print("Checking", mode, flush=True)
        grid, cuts, schedules, spec = setup(market, mode, data=data)
        directory = root/"grid"/mode
        first, second = directory/"01", directory/"02"
        a, b = audit.pair(first, second, spec)
        rows = a["solutions"]
        routing, compiled = GridRouting(grid), compile_dispatch(grid)
        errors = []
        for i, (row, powers) in enumerate(zip(rows, schedules, strict=True)):
            audit.check_point(grid, routing, cuts, powers, first/f"{i:03}.npz", row, compiled)
            errors.append(check_positions(row, grid, powers))
        summary = {**spec, "points_digest": a["points_digest"], "identical_points": True, "version": a["version"],
                   "solver_seconds": [sum(r["seconds"] for r in run["solutions"]) for run in (a, b)],
                   "wall_seconds": [run["wall_seconds"] for run in (a, b)],
                   "cold_retries": sum(r["cold_retry"] for r in rows),
                   "maxima": {f: {k: max(r[f][k] for r in rows) for k in rows[0][f]}
                              for f in ("certificate", "residuals")},
                   "max_position_error_mw": max(errors), **scores(rows, meters, observations_mw)}
        for name in ("redispatch", "unserved", "artificial"):
            summary["grid_"+name+"_mwh"] = float(sum(row[name+"_mw"] for row in rows)/4)
        results["cases"][mode] = summary
        if mode == "reference":
            if summary["points_digest"] != recorded["points_digest"]:
                raise ValueError("Chronological control did not reproduce")
            cold = cold_points(archive, rows, schedules, routing, cuts)
            results["cold_reference"] = scores(cold, meters, observations_mw)
            gap = (panel(rows)[LINKS]-panel(cold)[LINKS]).abs()
            results["cold_reference"]["maximum_change_mw"] = float(gap.values.max())
            results["cold_reference"]["quarters_above_one_mw"] = int(gap.max(axis=1).gt(1.).sum())
        elif mode == "sites":
            previous = schedules, rows
        else:
            results["fixed_dispatch"] = controlled(root/"grid/sites/01", previous, (schedules, rows),
                                                   routing, cuts, observations_mw)
    with output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(results, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--attempts", type=int, default=2)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
