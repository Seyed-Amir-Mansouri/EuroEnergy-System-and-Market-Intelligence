"""Evaluate exterior injections on the unchanged March network. No physical flows are read for allocation."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.balkan_grid import COUNTRIES, GRID_HASH, boundaries
from euroenergy.balkan_grid_week import array_digest
from euroenergy.external_trade import BORDERS, national
from euroenergy.external_trade_replay import CASES, allocate, prepare
from euroenergy.french_grid import _crossings, _network, _original
from euroenergy.french_nuclear_replay import audit
from euroenergy.french_solvers import scheduled
from euroenergy.grid import bus_weights
from euroenergy.march_grid_sequence import swiss_cuts, write_sequence
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE
from euroenergy.sources import _sha256
from euroenergy.swiss_restart_replay import read_tables


PAIRS = tuple(p for p in BORDERS if p[1] in CASES["network"])
OUTSIDE = {national(p)[1] for p in PAIRS}
PLACEMENTS = ("reference", "sites", "terminals")
# Ordered branch identities and fixed fields from the authenticated March control.
STRUCTURE = "470e18b8b78c102d4e190ce6791721ff71753fc71ab8927406665aa8ffc2a0f7"


def structure(archived):
    fields = ["bus0", "bus1", "rating_mw", "kind", "susceptance_mw", "area0", "area1"]
    return hashlib.sha256(archived[fields].to_csv(lineterminator="\n").encode()).hexdigest()


def label(pair):
    return pair[1]+"-to-"+pair[0]


def placement(grid, weights, mode):
    """Use only the external side of every crossing. Positive MW inject outside the market."""
    if mode not in PLACEMENTS or not weights.index.equals(grid.buses.index) or not grid.buses.index.is_unique:
        raise ValueError("Invalid placement or bus alignment")
    links, area = grid.branches, grid.buses.area
    left, right = links.bus0.map(area), links.bus1.map(area)
    if left.isin(["TR", "MT"]).any() or right.isin(["TR", "MT"]).any():
        raise ValueError("Unexpected external geography")
    cuts, rows = {}, []
    for pair in PAIRS:
        inside, outside = national(pair)
        forward, reverse = left.eq(outside) & right.eq(inside), right.eq(outside) & left.eq(inside)
        directions = forward.astype(int)-reverse.astype(int)
        section = links[forward | reverse]
        if section.empty or not np.isfinite(section.rating_mw).all() or section.rating_mw.min() <= 0.:
            raise ValueError("Missing or unrated border")
        cuts[label(pair)] = directions.to_numpy()
        if mode == "terminals":
            endpoint = section.bus0.where(forward, section.bus1)
            rating = section.rating_mw.groupby(endpoint).sum()
            row = (rating/rating.sum()).reindex(area.index, fill_value=0.)
        else:
            row = weights.where(area.eq(outside), 0.)
        if (not np.isfinite(row).all() or row.min() < 0. or abs(row.sum()-1.) > 1e-10
                or row[~area.eq(outside)].any() or row[~grid.buses.is_ac].any()):
            raise ValueError("Invalid exterior injection weights")
        rows.append(row.to_numpy())
    expected = left.isin(OUTSIDE) ^ right.isin(OUTSIDE)
    if not np.array_equal(np.abs(list(cuts.values())).sum(axis=0), expected):
        raise ValueError("Incomplete external boundary")
    return cuts, np.stack(rows)


def injections(grid, trade, allocation, *, clock=CLOCK):
    if (list(trade.columns) != list(PAIRS) or not trade.index.equals(clock)
            or not np.isfinite(trade.values).all() or allocation.shape != (len(PAIRS), len(grid.buses))):
        raise ValueError("Misaligned boundary schedule")
    exterior = trade.to_numpy() @ allocation
    for outside in OUTSIDE:
        target = trade.loc[:, [p for p in PAIRS if national(p)[1] == outside]].sum(axis=1)
        if not np.allclose(exterior[:, grid.buses.area.eq(outside)].sum(axis=1), target, atol=1e-6, rtol=0):
            raise ValueError("External net position changed")
    if exterior[:, ~grid.buses.area.isin(OUTSIDE)].any():
        raise ValueError("External MW assigned to a domestic bus")
    return exterior


def combine(original, exterior, outside):
    # The last two LP input vectors are fixed injections and withdrawals. Market assistance
    # remains distinct in the source balance. No exterior load, generation or flexibility.
    if any(v[outside].any() for v in original) or exterior[~outside].any() or not np.isfinite(exterior).all():
        raise ValueError("Overlapping domestic and external schedules")
    powers = (*original[:3], original[3]+np.maximum(exterior, 0.), original[4]+np.maximum(-exterior, 0.))
    if abs(scheduled(powers).sum()) > 1e-5:
        raise ValueError("Unbalanced grid schedule")
    return powers


def setup(market, mode, reference=REFERENCE, data=Path("data")):
    proof, model, _, trade, evidence = prepare(reference, data)
    report = json.loads((market/"replay.json").read_bytes())
    if (report["march_comparison_sha256"] != proof or report["boundary_trade"] != evidence
            or report["forecast_eligible"] or set(report["cases"]) != set(CASES)):
        raise ValueError("Different market replay")
    return schedules_for_market(market, mode, reference, model, trade, report, CLOCK, COUNTRIES,
                                {"purpose": "historical_development_only", "march_comparison_sha256": proof})


def schedules_for_market(market, mode, reference, model, trade, report, clock, countries, identity):
    case = "reference" if mode == "reference" else "network"
    files = report["cases"][case]["files"]
    solution = read_tables(market/case, files)
    imports = allocate(trade, model[0], CASES[case])
    checks = audit(solution, model, model[2], clock=clock, external_imports=imports)
    folder = reference/"joint"
    branch_hash = _sha256(folder/"grid_branches.csv")
    if clock.equals(CLOCK) and branch_hash != GRID_HASH:
        raise ValueError("Different archived grid")
    grid = _network(json.loads((folder/"summary.json").read_bytes()), clock, countries=countries)
    archived = pd.read_csv(folder/"grid_branches.csv", float_precision="round_trip", index_col="branch")
    if structure(archived) != STRUCTURE or not pd.to_datetime(archived.utc_start, utc=True).eq(clock[48]).all():
        raise ValueError("Changed grid topology, geography, ratings or sample time")
    if not clock.equals(CLOCK):
        identity = {**identity, "march_grid_sha256": GRID_HASH, "grid_structure_sha256": STRUCTURE}
    _crossings(grid, archived)
    weights = bus_weights(grid).reindex(grid.buses.index, fill_value=0.)
    cuts, allocation = placement(grid, weights, mode)
    exterior = injections(grid, trade[list(PAIRS)] * (case != "reference"), allocation, clock=clock)
    if imports is not None and not np.allclose(exterior.sum(axis=1), imports.sum(axis=1), atol=1e-6, rtol=0):
        raise ValueError("Unmatched market and network boundary")
    # Keep the offer order and round-trip precision of the prior constrained dispatch.
    base = pd.read_csv(folder/"generation_dispatch.csv", parse_dates=["utc_start"], float_precision="round_trip")
    records = base.groupby("utc_start", sort=False)
    balances = solution["balance"].groupby("utc_start", sort=False)
    outside = grid.buses.area.isin(OUTSIDE).to_numpy()
    schedules = []
    for t, change in zip(clock, exterior, strict=True):
        offers = records.get_group(t).copy()
        offers["generation_mw"] = solution["dispatch"].loc[t, offers.offer].to_numpy()
        balance = balances.get_group(t).set_index("area", verify_integrity=True)
        original = _original(grid, offers, balance, weights=weights)
        schedules.append(combine(original, change, outside))
    spec = {"schema_version": 1, "forecast_eligible": False, **identity,
            "case": mode, "market_case": case, "quarters": len(clock), "market_files": files,
            "grid_sha256": branch_hash, "market_checks": checks,
            "buses": len(grid.buses), "branches": len(grid.branches), "exterior_sha256": array_digest(exterior),
            "solver": "highspy-simplex", "threads": 1, "clock_start": clock[0].isoformat(),
            "crossings": {k: int(abs(v).sum()) for k, v in cuts.items()},
            "active_exterior_buses": {z: int((exterior[:, grid.buses.area.eq(z)] != 0.).any(axis=0).sum())
                                      for z in sorted(OUTSIDE)}}
    return grid, cuts | boundaries(grid) | swiss_cuts(grid), schedules, spec


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=PLACEMENTS, required=True)
    args = parser.parse_args()
    write_sequence(args.output, *setup(args.market, args.mode))
