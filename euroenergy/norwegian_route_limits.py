"""Bound terminal movements and test alternative optima without changing the Norwegian network."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd
from scipy import sparse

from euroenergy.cut_range import PATH_TOLERANCE_MW, _validate
from euroenergy.grid import _dispatch_lp, _schedule_lp, _solve_grid_lp
from euroenergy.nordic_meters import DC, GB
from euroenergy.nordic_validation import _results
from euroenergy.norwegian_route_validation import _verify
from euroenergy.norwegian_routes import (
    BENCHMARKS, CASES, DOMESTIC, MARKET, ROOT, STUDY, TOL, _dispatch, _paths, _prepare, _targets,
)
from euroenergy.sources import _sha256


REFERENCE = BENCHMARKS / "march-2026-norwegian-routes.json"
VARANGERBOTN = "way/257192868-220"
CASE = "retain_external"


def _floor(target, cap, net, fixed=None):
    """Minimum L1 displacement with box constraints and a single net equality."""
    cap = np.asarray(cap, dtype=float)
    if not np.isfinite(cap).all() or np.any(cap <= 0):
        raise ValueError("Invalid path ratings")
    low = np.broadcast_to(-cap, target.shape).copy()
    high = np.broadcast_to(cap, target.shape).copy()
    if fixed is not None:
        column, values = fixed
        if np.any(np.abs(values) > cap[column] + TOL):
            raise ValueError("Isolated demand exceeds the external rating")
        low[:, column] = high[:, column] = values
    if np.any(net < low.sum(axis=1)-TOL) or np.any(net > high.sum(axis=1)+TOL):
        raise ValueError("Infeasible national net exchange")
    # Starting at the nearest point of each interval, any remaining net gap can
    # be moved in just one direction. Each MW costs exactly one additional MW.
    nearest = np.clip(target, low, high)
    return np.abs(nearest - target).sum(axis=1) + np.abs(nearest.sum(axis=1) - net)


def _bounds(region, border, dispatch, target, actual, table):
    terminal = region.branches.loc[border.index]
    fi = np.flatnonzero(border.eq("FI--NO4"))
    local = region.branches.bus0.eq(VARANGERBOTN) | region.branches.bus1.eq(VARANGERBOTN)
    if len(fi) != 1 or terminal.bus1.iloc[fi[0]] != VARANGERBOTN or local.sum() != 1:
        raise ValueError("Varangerbotn is no longer an isolated boundary bus")
    required = -dispatch[:, 0, region.buses.index.get_loc(VARANGERBOTN)]
    net = dispatch[:, 0, -1]
    limit = terminal.rating_mw.to_numpy()
    delta = np.abs(actual - target).sum(axis=1)
    simple = _floor(target, limit, net)
    isolated = _floor(target, limit, net, (fi[0], required))
    # Every action MW can change both the fixed terminal and its counterflow.
    action = table[["redispatch_mw", "unserved_mw", "artificial_mw"]].sum(axis=1).to_numpy()
    discrepancy = np.abs(required - actual[:, fi[0]])
    if (not np.allclose(net, table.market_import_mw, rtol=0, atol=TOL)
            or (discrepancy > action + TOL).any() or (simple > isolated + TOL).any()
            or (isolated > delta + 2 * action + TOL).any()):
        raise ValueError("Physical flows contradict national or site balance bounds")
    return {
        "ratings_and_net_mwh": float(simple.sum()/4),
        "plus_isolated_site_scheduled_mwh": float(isolated.sum()/4),
        "full_grid_mwh": float(delta.sum()/4),
        "max_site_mismatch_mw": float(discrepancy.max()),
        "extra_over_isolated_quarters_gt_1kw": int((delta - isolated > .001).sum()),
        "max_extra_over_isolated_mw": float(np.maximum(delta - isolated, 0).max()),
        "max_primary_action_budget_mw": float(action.max()),
    }


def _alternate(region, power, anchor, optimum, dc, signed):
    n, m = len(region.branches), len(region.buses)
    objective, lp, _ = _dispatch_lp(region, *power, enforce_thermal=True)
    primary = _solve_grid_lp(objective, **lp)
    _validate(primary, lp)
    if abs(objective @ primary) > TOL:
        raise ValueError("Only zero-cost primary dispatch is supported")
    cost, schedule, rows = _schedule_lp(primary, lp["A_eq"], lp["b_eq"], lp["bounds"], n, m, anchor, 0)
    weights = signed.reindex(region.branches.index, fill_value=0.).to_numpy()
    best = _solve_grid_lp(cost, **schedule, retry_infeasible=True)
    _validate(best, schedule)
    if abs(cost @ best - optimum) > TOL:
        raise ValueError("Path deviation differs from the original solution")
    constrained = {
        **schedule, "A_ub": sparse.vstack((schedule["A_ub"], sparse.csc_matrix(cost[None, :])), format="csc"),
        "b_ub": np.r_[schedule["b_ub"], optimum + PATH_TOLERANCE_MW],
    }
    for label, keep in (("protect_dc", dc), ("protect_ac", ~dc)):
        priority = cost.copy()
        priority[-len(keep):] = keep
        vector = _solve_grid_lp(priority, **constrained, retry_infeasible=True)
        violation = _validate(vector, constrained)
        values = rows @ vector[:len(objective)]
        movement = np.abs(values - anchor[1])
        net = abs(values.sum() - power[0, -1])
        actions = vector[n+m:len(objective)].reshape(5, m)
        if (net > TOL or abs(actions[2:]).sum() > TOL or actions[:2].sum() > PATH_TOLERANCE_MW + TOL
                or abs(movement.sum() - optimum) > PATH_TOLERANCE_MW + TOL
                or abs(priority @ vector - movement[keep].sum()) > TOL):
            raise ValueError("Unmatched path budget, energy, action or group objective")
        yield label, {DOMESTIC: float(weights @ vector[:n]), "violation_mw": violation,
                      "path_error_mw": abs(movement.sum() - optimum), "net_error_mw": net,
                      "redispatch_mw": actions[:2].sum(), "shortfall_and_slack_mw": abs(actions[2:]).sum(),
                      "dc_change_mw": movement[dc].sum(), "ac_change_mw": movement[~dc].sum()}, values


def _check_repeat(reference, run):
    # Elapsed seconds are recorded independently. Every physical export must still match.
    def comparable(meta):
        if (set(meta["runs"]) != set(CASES)
                or any(not np.isfinite(row["grid_seconds"]) or row["grid_seconds"] <= 0
                       for row in meta["runs"].values())):
            raise ValueError("Missing or invalid grid runtime")
        return {**meta, "runs": {k: {field: value for field, value in row.items() if field != "grid_seconds"}
                                 for k, row in meta["runs"].items()}}

    if comparable(reference) != comparable(run):
        raise ValueError("Different Norwegian route evidence")


def run(folder, output, market_dir=ROOT / "nordic-domain/market-03"):
    report = json.loads(REFERENCE.read_bytes())
    meta = report["inputs"]
    _check_repeat(meta, json.loads((folder / "run.json").read_bytes()))
    if meta["market_sha256"] != _sha256(MARKET):
        raise ValueError("Different Nordic market evidence")
    region, baseline, boundary, signed, weights, market, runs = _prepare(market_dir=market_dir)
    terminal = region.branches.loc[boundary.border.index, ["bus1", "rating_mw"]].assign(border=boundary.border)
    if terminal.to_dict("index") != meta["terminals"] or signed.to_dict() != meta["cut_branches"]:
        raise ValueError("Terminal or cut inventory differs")
    output.mkdir(parents=True, exist_ok=False)
    result = {"schema_version": 1, "routes_sha256": _sha256(REFERENCE), "case": CASE, "bounds": {}, "files": {}}
    for case in CASES:
        path = folder / (case + ".csv")
        if _sha256(path) != meta["runs"][case]["sha256"]:
            raise ValueError("Unverified route solution")
        table = pd.read_csv(path, parse_dates=["utc_start"], index_col="utc_start")
        _verify(table, terminal, case)
        c = "control" if case == "bilateral" else case
        solution = _results(market_dir / c, runs[c])
        dispatch = _dispatch(solution, market, region.buses, weights, baseline)
        imports, _ = _targets(solution, case == "bilateral")
        targets = _paths(imports, terminal.border, terminal.rating_mw)
        actual = table["actual/" + terminal.index].to_numpy()
        if not np.allclose(targets, table["target/" + terminal.index], rtol=0, atol=TOL):
            raise ValueError("Targets differ from the original solution")
        result["bounds"][case] = _bounds(region, terminal.border, dispatch, targets, actual, table)
        if case == CASE:
            selected = (dispatch, targets, actual)
    powers, targets, actual = selected
    dc = terminal.border.isin([*DC, GB]).to_numpy()
    anchor = boundary.anchor(region)
    records = {"protect_dc": [], "protect_ac": []}
    started = perf_counter()
    print("Verified four site balances. Comparing converter and AC priorities.", flush=True)
    for i, power in enumerate(powers):
        optimum = np.abs(actual[i]-targets[i]).sum()
        for label, metrics, flows in _alternate(region, power, (anchor, targets[i]), optimum, dc, signed):
            records[label].append(metrics | dict(zip(terminal.index, flows, strict=True)))
    result["seconds"] = perf_counter() - started
    for label, rows in records.items():
        path = output / (label + ".csv")
        pd.DataFrame(rows, index=STUDY).to_csv(path, index_label="utc_start")
        result["files"][label] = _sha256(path)
    (output / "run.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--market-dir", type=Path, default=ROOT / "nordic-domain/market-03")
    run(**vars(parser.parse_args()))
