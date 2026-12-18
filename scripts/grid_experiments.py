"""Meter-blind G03 dispatch sensitivities with immutable G01 commercial schedules."""

from dataclasses import replace

import numpy as np
import pandas as pd

from euroenergy.cut_range import _validate, cut_range
from euroenergy.grid import _dispatch_lp, _schedule_lp, _solve_grid_lp
from euroenergy.norwegian_spatial import _hydro_totals
from euroenergy.regional_grid import _nodal_allocation
from scripts.verify_foundation import require


PRIORITY = {"NO": "NO5--NO2", "SE": "SE3--SE4"}
STRESSES = ("transformer", "directional", "outage")


def commercial(rows, pair, clock):
    a, b = pair
    forward = rows.origin.eq(a) & rows.destination.eq(b)
    backward = rows.origin.eq(b) & rows.destination.eq(a)
    cut = rows.loc[forward | backward].set_index("utc_start", verify_integrity=True)
    require(cut.index.equals(clock) and cut.origin.nunique() == 1 and np.isfinite(cut.simulated_exchange_mw).all(),
            "Ambiguous or incomplete trading orientation")
    return cut.simulated_exchange_mw * (1 if cut.origin.iloc[0] == a else -1)


def terminals(midpoint):
    require(np.isfinite(midpoint).all(), "Incomplete converter series")
    half = 0.01 * midpoint.abs()
    west, east = midpoint + half, midpoint - half
    require(np.allclose(west-east, 2*half, rtol=0, atol=1e-8), "Unbalanced converter loss")
    return pd.DataFrame({"west": west, "east": east})


def relocate(powers, indices, default, weights, volumes):
    """Move only an evidenced fraction. Increment the injection and corresponding physical budget together."""
    require(weights.min() >= 0 and weights.sum() <= 1+1e-9 and abs(default.sum()-1) < 1e-9
            and default.min() >= 0, "Invalid assignment shares")
    change = weights - weights.sum()*default
    log = {}
    for channel, volume in volumes.items():
        name = {1: "headroom", 2: "generation", 3: "load"}[channel]
        delta = np.outer(volume, change)
        error = float(np.abs(delta.sum(axis=1)).max())
        require(np.isfinite(delta).all() and volume.min() >= -1e-6 and error <= 1e-5,
                "Nonconserving assignment")
        powers[:, channel, indices] += delta
        require(powers[:, channel, indices].min() >= -1e-6, "Negative allocation")
        if channel != 1:
            powers[:, 0, indices] += delta if channel == 2 else -delta
        log[name] = dict(total_mwh=float(volume.sum()/4), proxy_mwh=float(volume.sum()*weights.sum()/4),
                         moved_mwh=float(np.abs(delta).sum()/8), max_zonal_change_mw=error)
    return log


def redistribute(e, market, region, original, mapping, register):
    plants, demand, report = register
    zones = sorted(report["demand"])
    allocation = _nodal_allocation(market, region.buses.iloc[:-1], zones)
    if mapping == "hydro":
        gen, reserve = _hydro_totals(e.folder/"generation_dispatch.csv", e.clock)
    else:
        require(mapping == "demand", "Unknown spatial hypothesis")
    result, log = original.copy(), {}
    for area in zones:
        eligible = allocation[area].loc[lambda s: s > 0]
        ids = region.buses.index.get_indexer(eligible.index)
        require((ids >= 0).all(), "Unknown physical site")
        if mapping == "hydro":
            block = plants.loc[plants.zone.eq(area)]
            assigned = block.groupby("candidate_bus").capacity_mw.sum()/block.capacity_mw.sum()
            volume = {2: gen[area].to_numpy(), 1: reserve[area].to_numpy()}
        else:
            block = demand.loc[demand.zone.eq(area)]
            assigned = block.set_index("bus_id", verify_integrity=True).applied_proxy_mwh/report["demand"][area]["served_mwh"]
            volume = {3: original[:, 3, ids].sum(axis=1)}
        require(assigned.index.isin(eligible.index).all(), "Ineligible spatial proxy")
        weights = assigned.reindex(eligible.index, fill_value=0.).to_numpy()
        log[area] = dict(mapped_share=float(weights.sum()), locations=int((weights > 0).sum()),
                         changes=relocate(result, ids, eligible.to_numpy(), weights, volume))
    require(np.abs(result[:, 0].sum(axis=1)).max() <= 1e-4 and np.array_equal(result[:, :, -1], original[:, :, -1]),
            "Changed scheduled net power")
    return result, log


def forward_limits(bounds, indices, signs):
    require(len(indices) and min(indices) >= 0 and set(signs) <= {-1, 1}, "Invalid signed derating")
    for i, sign in zip(indices, signs, strict=True):
        low, high = bounds[i]
        bounds[i] = (low, high*0.9) if sign == 1 else (low*0.9, high)


def stress(region, signed, case, country):
    branches = region.branches.copy()
    info = {}
    if case == "transformer":
        mask = branches.kind.eq("transformers")
        require(mask.any(), "No transformers to test")
        branches.loc[mask, "susceptance_mw"] = branches.loc[mask, "rating_mw"]/0.15
        info["transformers"] = int(mask.sum())
    elif case == "outage":
        cut = branches.loc[signed.index]
        if country == "NO":
            opened = sorted(cut.index[cut.rating_mw.eq(cut.rating_mw.max())])[0]
        else:
            opened, = cut.index[cut.kind.eq("links")]
        info.update(opened=opened, rating_mw=float(branches.at[opened, "rating_mw"]))
        branches = branches.drop(index=opened)
        signed = signed.drop(index=opened)
        require(not signed.empty, "Outage removed whole cut")
    return replace(region, branches=branches), signed, info


def dispatch(region, inputs, border, anchor, signed, quarter, directional):
    """Same two-stage LP as grid.physical_dispatch with an optional asymmetric branch bound."""
    n, m = len(region.branches), len(region.buses)
    cost, problem, _ = _dispatch_lp(region, *inputs, enforce_thermal=True)
    if directional:
        forward_limits(problem["bounds"], region.branches.index.get_indexer(signed.index), signed.values)
    methods = []
    first = _solve_grid_lp(cost, **problem, solver_log=methods)
    first_error = _validate(first, problem)
    objective, constrained, path = _schedule_lp(first, problem["A_eq"], problem["b_eq"], problem["bounds"],
                                                 n, m, (anchor, border.targets[quarter]), 0)
    x = _solve_grid_lp(objective, **constrained, retry_infeasible=True, solver_log=methods)
    worst = max(first_error, _validate(x, constrained))
    actions = x[n+m:len(cost)].reshape(5, m)
    branches = pd.Series(x[:n], index=region.branches.index)
    deviations = border.changes(branches, quarter)
    require(np.abs(deviations).sum() <= np.abs(path @ first - border.targets[quarter]).sum()+1e-4,
            "Schedule refinement increased physical deviation")
    limit = np.asarray(problem["bounds"][:n])
    over = max(0., float((limit[:, 0]-x[:n]).max()), float((x[:n]-limit[:, 1]).max()))
    return dict(flow_mw=float(branches.loc[signed.index] @ signed), max_violation_mw=worst,
                max_thermal_excess_mw=over, net_deviation_mw=abs(float(deviations.sum())),
                balance_mw=float(np.abs(problem["A_eq"][:m] @ x[:len(cost)]-inputs[0]).max()),
                redispatch_mw=float(actions[:2].sum()), shed_mw=float(actions[2].sum()),
                artificial_mw=float(actions[3:].sum()), rerouted_mw=float(deviations.groupby(border.border).sum().abs().sum()/2),
                solver="/".join(methods))


def experiment(e, region, powers, border, cuts, case):
    label = PRIORITY[e.country]
    region, signed, info = stress(region, cuts[label], case, e.country)
    anchor = border.anchor(region)
    sample = range(0, len(e.clock), 12 if case in STRESSES or case.startswith("ties") else 1)
    rows = []
    for q in sample:
        if case.startswith("ties"):
            row = cut_range(region, powers[q], (anchor, border.targets[q]), signed)
        else:
            row = dispatch(region, powers[q], border, anchor, signed, q, case == "directional")
        rows.append(row)
    result = pd.DataFrame(rows, index=e.clock[list(sample)])
    require(np.isfinite(result.select_dtypes("number").to_numpy()).all(), "Incomplete solve")
    return result, info
