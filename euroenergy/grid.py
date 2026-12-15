"""Linearized physical power flow and redispatch on the European network."""

import hashlib
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import sparse
from scipy.optimize import linprog
from scipy.sparse.csgraph import connected_components


MARKET_AREA = {"DE": "DE-LU", "LU": "DE-LU"}
EQUATION_TOLERANCE_MW = 1e-4


@dataclass(frozen=True)
class Grid:
    buses: pd.DataFrame
    branches: pd.DataFrame
    excluded: dict[str, int]


def load_grid(folder):
    """Load the prebuilt network and retain the origin of branch parameters."""
    folder = Path(folder)
    buses = pd.read_csv(folder / "buses.csv", quotechar="'", usecols=[
        "bus_id", "voltage", "dc", "under_construction", "country", "x", "y"
    ]).set_index("bus_id", verify_integrity=True)
    buses = buses.loc[buses.under_construction.ne("t")].copy()
    buses["area"] = buses.country.replace(MARKET_AREA)
    buses["is_ac"] = buses.dc.eq("f")
    tables = []
    excluded = {}
    types = [
        ("lines", "line_id", "s_nom", ["voltage", "x", "under_construction"]),
        ("transformers", "transformer_id", "s_nom", []),
        ("links", "link_id", "p_nom", ["under_construction"]),
        ("converters", "converter_id", "p_nom", []),
    ]
    for kind, identifier, rating, extra in types:
        raw = pd.read_csv(folder / f"{kind}.csv", quotechar="'", usecols=[
            identifier, "bus0", "bus1", rating, *extra
        ])
        raw[rating] = pd.to_numeric(raw[rating], errors="coerce")
        valid = (
            raw.bus0.isin(buses.index) & raw.bus1.isin(buses.index)
            & raw.bus0.ne(raw.bus1) & raw[rating].gt(0)
        )
        if "under_construction" in raw:
            valid &= raw.under_construction.ne("t")
        if kind == "lines":
            raw["x"] = pd.to_numeric(raw.x, errors="coerce")
            raw["voltage"] = pd.to_numeric(raw.voltage, errors="coerce")
            valid &= raw.x.gt(0) & raw.voltage.gt(0)
        branch = raw.loc[valid, [identifier, "bus0", "bus1", rating]].rename(
            columns={identifier: "branch", rating: "rating_mw"}
        )
        branch["kind"] = kind
        branch["susceptance_mw"] = np.nan
        if kind == "lines":
            branch["susceptance_mw"] = raw.loc[valid, "voltage"].pow(2) / raw.loc[valid, "x"]
        if kind == "transformers":
            branch["susceptance_mw"] = branch.rating_mw / 0.12
        excluded[kind] = len(raw) - len(branch)
        tables.append(branch)
    branches = pd.concat(tables, ignore_index=True).set_index("branch", verify_integrity=True)
    return Grid(buses, branches, excluded)


def add_hvdc_links(grid, links):
    """Add lossless bidirectional HVDC links between existing AC terminals."""
    links = links[["branch", "bus0", "bus1", "rating_mw"]].set_index("branch", verify_integrity=True)
    if links.empty or links.index.isna().any() or links.index.isin(grid.branches.index).any():
        raise ValueError("Supplemental HVDC links need new, nonempty branch IDs")
    ac_buses = grid.buses.index[grid.buses.is_ac]
    if not (links.bus0.isin(ac_buses) & links.bus1.isin(ac_buses) & links.bus0.ne(links.bus1)).all():
        raise ValueError("Supplemental HVDC links need two distinct AC terminals in the grid")
    ratings = pd.to_numeric(links.rating_mw)
    if not (np.isfinite(ratings) & ratings.gt(0)).all():
        raise ValueError("Supplemental HVDC ratings must be finite and positive")
    branches = pd.concat([grid.branches, links.assign(rating_mw=ratings, kind="links", susceptance_mw=np.nan)])
    return Grid(grid.buses, branches, grid.excluded)


def apply_hvdc_ratings(grid, path, start, end):
    """Apply documented HVDC operating ratings valid throughout a physical check."""
    if path is None:
        return grid, {}
    raw = Path(path).read_bytes()
    columns = ["branch", "rating_mw", "valid_from_utc", "valid_to_utc", "source"]
    rows = pd.read_csv(BytesIO(raw), usecols=columns, dtype="string").set_index("branch", verify_integrity=True)
    if rows.empty or rows.isna().any().any():
        raise ValueError("An HVDC rating file needs complete branch, rating, validity and source fields")
    if not grid.branches.kind.reindex(rows.index).isin(("links", "converters")).all():
        raise ValueError("HVDC ratings must identify existing links or converters")
    ratings = pd.to_numeric(rows.rating_mw)
    if not (np.isfinite(ratings) & ratings.gt(0)).all():
        raise ValueError("HVDC operating ratings must be finite and positive")
    for column in ("valid_from_utc", "valid_to_utc"):
        if not rows[column].str.endswith(("Z", "+00:00")).all():
            raise ValueError("HVDC rating validity timestamps must explicitly use UTC")
        rows[column] = pd.to_datetime(rows[column], format="ISO8601", utc=True)
        if rows[column].isna().any() or not rows[column].eq(rows[column].dt.floor("15min")).all():
            raise ValueError("HVDC rating validity timestamps must align with quarter-hours")
    if not (rows.valid_from_utc.le(start) & rows.valid_to_utc.ge(end)).all():
        raise ValueError("HVDC operating ratings must cover the entire physical check window")
    branches = grid.branches.copy()
    original = grid.branches.loc[ratings.index, "rating_mw"]
    branches["rating_mw"] = branches.rating_mw.astype(float)
    branches.loc[ratings.index, "rating_mw"] = ratings.astype(float)
    provenance = rows.assign(rating_mw=ratings, original_rating_mw=original)
    for column in ("valid_from_utc", "valid_to_utc"):
        provenance[column] = provenance[column].map(pd.Timestamp.isoformat)
    return Grid(grid.buses, branches, grid.excluded), {
        "hvdc_ratings_sha256": hashlib.sha256(raw).hexdigest(),
        "hvdc_operating_ratings": provenance.to_dict(orient="index"),
    }


def corridor_ratings(grid):
    """Sum source ratings of cross-area branches as an engineering proxy."""
    physical = grid.branches
    border = pd.DataFrame({
        "area0": physical.bus0.map(grid.buses.area),
        "area1": physical.bus1.map(grid.buses.area),
        "rating_mw": physical.rating_mw,
    }).dropna()
    border = border.loc[border.area0.ne(border.area1)]
    area0, area1 = np.sort(border[["area0", "area1"]], axis=1).T
    border = border.assign(area0=area0, area1=area1)
    return border.groupby(["area0", "area1"]).rating_mw.sum()


def bus_weights(grid):
    """Allocate area totals across the voltage levels of mapped AC substations."""
    endpoints = pd.Index(pd.unique(grid.branches[["bus0", "bus1"]].to_numpy().ravel()))
    buses = grid.buses.loc[grid.buses.index.isin(endpoints) & grid.buses.is_ac].copy()
    if "transit_only" in buses:
        buses = buses.loc[~buses.transit_only]
    sites = buses.sort_values("voltage", ascending=False).drop_duplicates(
        ["area", "x", "y"]
    )
    counts = sites.groupby("area").area.transform("size")
    return (1 / counts).rename("weight")


def _solve_grid_lp(objective, *, retry_infeasible=False, prefer_ipm=False, solver_log=None, **constraints):
    retry_status = (2, 4) if retry_infeasible else (4,)
    rejected_residual = None
    methods = ("highs-ipm", "highs-ds") if prefer_ipm else ("highs-ds", "highs-ipm")
    attempts = [(name, None) for name in methods] + [("highs-ds", {"presolve": False})]
    for method, options in attempts:
        result = linprog(objective, method=method, options=options, **constraints)
        if result.success:
            balance = np.abs(constraints["A_eq"] @ result.x - constraints["b_eq"]).max(initial=0.0)
            excess = 0.0
            if "A_ub" in constraints:
                excess = (constraints["A_ub"] @ result.x - constraints["b_ub"]).max(initial=0.0)
            if np.isfinite([balance, excess]).all() and max(balance, excess) <= EQUATION_TOLERANCE_MW:
                if solver_log is not None:
                    solver_log.append(method if options is None else method + "-no-presolve")
                return result.x
            rejected_residual = max(balance, excess)
        elif result.status not in retry_status and rejected_residual is None:
            break
    if rejected_residual is not None:
        raise ValueError(f"Physical dispatch failed the constraint check with residual {rejected_residual:.6g} MW")
    raise ValueError(f"Physical dispatch failed: {result.message}")


def _schedule_lp(primary, coefficients, targets, limits, n_branch, n_bus, anchor, allowance_pct):
    """Build the same action caps and absolute schedule deviations for dispatch and ambiguity tests."""
    directions, scheduled_mw = anchor
    directions = sparse.csc_matrix(directions)
    scheduled_mw = np.asarray(scheduled_mw, dtype=float)
    n_border = directions.shape[0]
    if (directions.shape[1] != n_branch or n_border == 0 or scheduled_mw.shape != (n_border,)
            or not np.isfinite(directions.data).all() or not np.isfinite(scheduled_mw).all()):
        raise ValueError("Invalid physical border schedule targets")

    n_original = len(primary)
    first_adjustment = n_branch + n_bus
    # One cap for up plus down, one for load shedding, and one for artificial power.
    budget_rows = sparse.csc_matrix((
        np.ones(5 * n_bus), (np.repeat([0, 0, 1, 2, 2], n_bus), np.arange(first_adjustment, n_original)),
    ), shape=(3, n_original))
    primary_totals = np.maximum(0, budget_rows @ primary)
    allowed_totals = primary_totals + [1e-4, 0.0, 0.0]
    allowed_totals[0] += primary_totals[0] * (allowance_pct / 100)
    allowed_totals[1:] += np.where(primary_totals[1:] > 1e-7, 1e-6, 0.0)
    if not np.isfinite(allowed_totals).all():
        raise ValueError("The schedule anchor requires finite action limits")
    flow_rows = sparse.hstack((directions, sparse.csc_matrix((n_border, n_original - n_branch))))
    deviations = -sparse.eye(n_border, format="csc")
    inequalities = sparse.bmat([[flow_rows, deviations], [-flow_rows, deviations], [budget_rows, None]], format="csc")
    inequality_targets = np.r_[scheduled_mw, -scheduled_mw, allowed_totals]
    expanded_eq = sparse.hstack((coefficients, sparse.csc_matrix((len(targets), n_border))), format="csc")
    constraints = dict(A_eq=expanded_eq, b_eq=targets, A_ub=inequalities, b_ub=inequality_targets,
                       bounds=[*limits, *([(0, None)] * n_border)])
    return np.r_[np.zeros(n_original), np.ones(n_border)], constraints, flow_rows


def _closest_border_schedule(primary, coefficients, targets, limits, n_branch, n_bus, anchor, allowance_pct):
    objective, constraints, flow_rows = _schedule_lp(
        primary, coefficients, targets, limits, n_branch, n_bus, anchor, allowance_pct,
    )
    refined = _solve_grid_lp(objective, retry_infeasible=True, **constraints)
    n_original, scheduled_mw = len(primary), anchor[1]
    deviation_before = np.abs(flow_rows @ primary - scheduled_mw).sum()
    deviation_after = np.abs(flow_rows @ refined[:n_original] - scheduled_mw).sum()
    if deviation_after > deviation_before + 1e-4:
        raise ValueError("Schedule refinement increased the deviation from commercial schedules")
    return refined[:n_original]


def _dispatch_lp(grid, injections, up_limit, down_limit, load, enforce_thermal, hvdc_setpoints=None):
    """Build the physical LP without selecting a point on its optimal face."""
    branches = grid.branches
    setpoints = pd.Series(hvdc_setpoints, dtype=float)
    setpoint_branches = branches.reindex(setpoints.index)
    if (not setpoints.index.is_unique or not setpoint_branches.kind.eq("links").all()
            or not np.isfinite(setpoints).all() or setpoints.abs().gt(setpoint_branches.rating_mw).any()):
        raise ValueError("HVDC setpoints must be finite and within the ratings of existing links")
    n_bus, n_branch = len(grid.buses), len(branches)
    bus0 = grid.buses.index.get_indexer(branches.bus0)
    bus1 = grid.buses.index.get_indexer(branches.bus1)
    branch_ids = np.arange(n_branch)
    incidence = sparse.csc_matrix(
        (np.r_[np.ones(n_branch), -np.ones(n_branch)],
         (np.r_[bus0, bus1], np.tile(branch_ids, 2))),
        shape=(n_bus, n_branch),
    )
    ac = np.flatnonzero(branches.susceptance_mw.notna())
    ac_bus0, ac_bus1 = bus0[ac], bus1[ac]
    adjacency = sparse.csr_matrix(
        (np.ones(len(ac)), (ac_bus0, ac_bus1)), shape=(n_bus, n_bus)
    )
    _, components = connected_components(adjacency, directed=False)
    reference = set(np.unique(components, return_index=True)[1])
    # Express the angle variables in milliradians for the solver.
    susceptance = branches.susceptance_mw.to_numpy()[ac] / 1000
    angle_rows = sparse.csr_matrix(
        (np.r_[-susceptance, susceptance],
         (np.tile(np.arange(len(ac)), 2), np.r_[ac_bus0, ac_bus1])),
        shape=(len(ac), n_bus),
    )
    flow_rows = sparse.csr_matrix(
        (np.ones(len(ac)), (np.arange(len(ac)), ac)), shape=(len(ac), n_branch)
    )
    identity = sparse.eye(n_bus, format="csr")
    zero_bus = sparse.csr_matrix((n_bus, n_bus))
    zero_angle = sparse.csr_matrix((len(ac), n_bus))
    # Variables are branch flows, bus angles, up/down redispatch, shed load,
    # and residual imbalance. Residual imbalance is penalized and reported.
    coefficients = sparse.bmat([
        [incidence, zero_bus, -identity, identity, -identity, -identity, identity],
        [flow_rows, angle_rows, zero_angle, zero_angle, zero_angle, zero_angle, zero_angle],
    ], format="csc")
    limits = []
    for kind, rating in zip(branches.kind, branches.rating_mw, strict=True):
        bound = rating if enforce_thermal or kind in ("links", "converters") else None
        limits.append((-bound, bound) if bound is not None else (None, None))
    for index, value in zip(branches.index.get_indexer(setpoints.index), setpoints, strict=True):
        limits[index] = (value, value)
    limits += [(0, 0) if i in reference else (None, None) for i in range(n_bus)]
    for maximum in (up_limit, down_limit, load):
        limits += [(0, value) for value in maximum]
    limits += [(0, None)] * (2 * n_bus)
    objective = np.r_[np.zeros(n_branch + n_bus),
                      np.repeat([1.0, 1.0, 10_000.0, 100_000.0, 100_000.0], n_bus)]
    targets = np.r_[injections, np.zeros(len(ac))]
    return objective, dict(A_eq=coefficients, b_eq=targets, bounds=limits), incidence


def physical_dispatch(grid, injections, up_limit, down_limit, load, enforce_thermal, *,
                      border_anchor=None, anchor_redispatch_allowance_pct=0.0, hvdc_setpoints=None,
                      prefer_ipm=False, solver_log=None):
    """Find feasible flows with minimum energy adjustments from the schedule."""
    if (not np.isfinite(anchor_redispatch_allowance_pct) or anchor_redispatch_allowance_pct < 0
            or (border_anchor is None and anchor_redispatch_allowance_pct != 0)):
        raise ValueError("A redispatch allowance requires an anchor and a finite nonnegative percentage")
    branches = grid.branches
    n_bus, n_branch = len(grid.buses), len(branches)
    objective, constraints, incidence = _dispatch_lp(
        grid, injections, up_limit, down_limit, load, enforce_thermal, hvdc_setpoints,
    )
    solution = _solve_grid_lp(objective, **constraints, prefer_ipm=prefer_ipm, solver_log=solver_log)
    if border_anchor is not None:
        solution = _closest_border_schedule(
            solution, constraints["A_eq"], constraints["b_eq"], constraints["bounds"],
            n_branch, n_bus, border_anchor, anchor_redispatch_allowance_pct,
        )
    offsets = n_branch + n_bus
    up, down, shed, residual_plus, residual_minus = solution[offsets:].reshape(5, n_bus)
    outflow = incidence @ solution[:n_branch]
    net_injection = injections + up - down + shed + residual_plus - residual_minus
    buses = pd.DataFrame({
        "scheduled_injection_mw": injections,
        "up_mw": up,
        "down_mw": down,
        "unserved_mw": shed,
        "unmodelled_injection_mw": residual_plus,
        "unmodelled_withdrawal_mw": residual_minus,
        "balance_residual_mw": outflow - net_injection,
    }, index=grid.buses.index)
    return pd.Series(solution[:n_branch], index=branches.index), buses
