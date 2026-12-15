"""Measure non-uniqueness of a signed grid cut after both redispatch and schedule minimization."""

import numpy as np
from scipy import sparse

from euroenergy.grid import EQUATION_TOLERANCE_MW, _dispatch_lp, _schedule_lp, _solve_grid_lp


PATH_TOLERANCE_MW = 1e-4
BOUND_TOLERANCE_MW = 1e-5


def _validate(solution, constraints):
    if not np.isfinite(solution).all():
        raise ValueError("Nonfinite grid solution")
    lower, upper = np.asarray(constraints["bounds"], dtype=float).T
    excess = max(np.where(np.isnan(lower), 0, lower - solution).max(),
                 np.where(np.isnan(upper), 0, solution - upper).max())
    equality = np.abs(constraints["A_eq"] @ solution - constraints["b_eq"]).max()
    inequality = (max(0., float((constraints["A_ub"] @ solution - constraints["b_ub"]).max()))
                  if "A_ub" in constraints else 0.)
    if excess > BOUND_TOLERANCE_MW or max(equality, inequality) > EQUATION_TOLERANCE_MW:
        raise ValueError("Infeasible physical assignment witness")
    return float(max(equality, inequality, excess))


def cut_range(region, dispatch, anchor, signed):
    """Probe the allowable flow range without using any reference flows or observations.

    The domain is restricted to feasible cases without load shedding or residual supply.
    Use the original first-stage action budgets in both schedule solves. Keep their sum
    of absolute path deviations within PATH_TOLERANCE_MW of the default optimum.
    """
    n_branch, n_bus = len(region.branches), len(region.buses)
    if (signed.empty or not signed.index.is_unique or not signed.index.isin(region.branches.index).all()
            or not signed.isin([-1, 1]).all()):
        raise ValueError("Expected a nonempty signed physical cut")
    weights = signed.reindex(region.branches.index, fill_value=0).to_numpy(dtype=float)
    cost, problem, _ = _dispatch_lp(region, *dispatch, enforce_thermal=True)
    stats, methods = [], {}
    adjustment = n_branch + n_bus

    def solve(label, objective, constraints, *, ipm=False):
        log = []
        vector = _solve_grid_lp(objective, **constraints, prefer_ipm=ipm, retry_infeasible=not label.endswith("primary"),
                                solver_log=log)
        methods[label + "_method"] = log[0]
        stats.append(_validate(vector, constraints))
        actions = vector[adjustment:len(cost)].reshape(5, n_bus)
        if abs(actions[2:]).sum() > 1e-5:
            raise ValueError("The zero-shortfall cut study requires no shed load or artificial balance")
        return vector

    first = solve("ds_primary", cost, problem)
    other = solve("ipm_primary", cost, problem, ipm=True)
    if abs(cost @ (first - other)) > EQUATION_TOLERANCE_MW:
        raise ValueError("Grid solvers did not agree on the primary objective")
    schedule_cost, schedule, path = _schedule_lp(
        first, problem["A_eq"], problem["b_eq"], problem["bounds"], n_branch, n_bus, anchor, 0,
    )
    reference = solve("ds_schedule", schedule_cost, schedule)
    alternate = solve("ipm_schedule", schedule_cost, schedule, ipm=True)
    best = float(schedule_cost @ reference)
    if abs(best - schedule_cost @ alternate) > PATH_TOLERANCE_MW:
        raise ValueError("Grid solvers did not agree on minimum path deviation")

    restricted = {
        **schedule, "A_ub": sparse.vstack((schedule["A_ub"], sparse.csc_matrix(schedule_cost[None, :])), format="csc"),
        "b_ub": np.r_[schedule["b_ub"], best + PATH_TOLERANCE_MW],
    }
    cut = np.pad(weights, (0, len(schedule_cost) - n_branch))
    low = solve("lower", cut, restricted)
    high = solve("upper", -cut, restricted)
    flows = {}
    worst_net, worst_path_excess = 0., 0.
    for key, vector in (("default", reference), ("alternate", alternate), ("lower", low), ("upper", high)):
        changes = path @ vector[:len(cost)] - anchor[1]
        worst_net = max(worst_net, abs(float(changes.sum())))
        worst_path_excess = max(worst_path_excess, float(np.abs(changes).sum()) - best)
        flows[key + "_mw"] = float(cut @ vector)
    if (worst_net > EQUATION_TOLERANCE_MW or worst_path_excess > PATH_TOLERANCE_MW + EQUATION_TOLERANCE_MW
            or flows["lower_mw"] > min(flows.values()) + EQUATION_TOLERANCE_MW
            or flows["upper_mw"] < max(flows.values()) - EQUATION_TOLERANCE_MW):
        raise ValueError("An alternate solution lies outside the schedule or cut range")
    return {
        **flows, "primary_mw": float(cost @ first), "primary_ds_cut_mw": float(weights @ first[:n_branch]),
        "primary_ipm_cut_mw": float(weights @ other[:n_branch]),
        "default_redispatch_mw": float(reference[adjustment:adjustment+2*n_bus].sum()),
        "schedule_l1_mw": best, "max_net_deviation_mw": worst_net, "max_path_excess_mw": worst_path_excess,
        "max_violation_mw": max(stats), **methods,
    }
