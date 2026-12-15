"""Constrained dispatch over all four quarters of seven UTC noon hours on the March grid."""

import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from euroenergy.balkan_exchanges import FREE, FIXED
from euroenergy.french_grid import _crossings, _match, _network, _original
from euroenergy.french_solvers import FIELDS, METHODS, adjustment, check_actions, scheduled
from euroenergy.grid import EQUATION_TOLERANCE_MW, bus_weights, physical_dispatch
from euroenergy.grid_routing import GridRouting
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256


COUNTRIES = Path("data/raw/pilot-market-geography/norway-march-2026/fingrid-utsjoki/replay-country-assignments.csv")
BENCHMARK = Path("docs/benchmarks/march-2026-bulgarian-capacity.json")
GRID_HASH = "bb6fd33946e1e765be3bf990e79dcaba59f372423594085b64b37abba5103445"
TIMES = CLOCK[CLOCK.hour == 12]
CASES = ("reference", "both")
PAIRS = FREE + FIXED + (("GR", "AL"),)


def benchmark_hash():
    # Git for Windows can rewrite the tracked report's LF endings on checkout.
    return hashlib.sha256(BENCHMARK.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def boundaries(grid):
    left = grid.branches.bus0.map(grid.buses.area)
    right = grid.branches.bus1.map(grid.buses.area)
    relevant = (left.isin(["BG", "GR"]) | right.isin(["BG", "GR"])) & left.ne(right)
    cuts = {}
    for a, b in PAIRS:
        direction = (left.eq(a) & right.eq(b)).astype(int) - (left.eq(b) & right.eq(a)).astype(int)
        if not direction.abs().sum():
            raise ValueError(f"No physical crossing on {a} to {b}")
        cuts[a+"--"+b] = direction.to_numpy()
    if not np.array_equal(np.abs(list(cuts.values())).sum(axis=0), relevant.to_numpy().astype(int)):
        raise ValueError("Incomplete or overlapping Bulgarian or Greek boundary")
    return cuts


def inputs(reference, runs, *, full_week=False):
    report = json.loads(BENCHMARK.read_bytes())
    proof = reference / "comparison.json"
    if _sha256(proof) != report["march_comparison_sha256"] or report["verified_export_pairs"] != 16:
        raise ValueError("Different market report")
    folder = reference / "joint"
    hashes = json.loads(proof.read_bytes())["results"]["joint"]["sha256"]
    for file in ("summary.json", "generation_dispatch.csv", "zonal_clearing.csv"):
        if _sha256(folder / file) != hashes[file]:
            raise ValueError("Changed original market exports")
    if _sha256(folder / "grid_branches.csv") != GRID_HASH:
        raise ValueError("Changed original grid export")
    grid = _network(json.loads((folder / "summary.json").read_bytes()), CLOCK, countries=COUNTRIES)
    return samples_from_market(folder, runs, report, grid, CLOCK, CLOCK if full_week else TIMES, 47)


def samples_from_market(folder, runs, report, grid, clock, times, area_count):
    """Allocate verified market results to buses on an explicit clock, before changing topology."""
    first = clock[48]
    if not times.isin(clock).all() or times.empty or not times.is_unique:
        raise ValueError("Invalid sample times for the verified dispatch")
    archived = pd.read_csv(folder / "grid_branches.csv", float_precision="round_trip", index_col="branch")
    if not pd.to_datetime(archived.utc_start, utc=True).eq(first).all():
        raise ValueError("Wrong grid reference timestamp")
    _crossings(grid, archived)
    cuts = boundaries(grid)

    def read(path):
        return pd.read_csv(path, float_precision="round_trip", parse_dates=["utc_start"])

    base = read(folder / "generation_dispatch.csv")
    zonal = read(folder / "zonal_clearing.csv")
    reference_areas = zonal.loc[zonal.utc_start.eq(first)].set_index("area", verify_integrity=True)
    reference_powers = _original(grid, base.loc[base.utc_start.eq(first)], reference_areas)
    samples = {}
    by_time = base.groupby("utc_start", sort=False)
    weights = bus_weights(grid).reindex(grid.buses.index, fill_value=0)
    for case in CASES:
        files = report["cases"][case]["files"]
        for key in ("balance", "dispatch"):
            if _sha256(runs / case / (key+".csv")) != files[key]:
                raise ValueError(f"Different market output for {case}")
        gen = read(runs / case / "dispatch.csv").set_index("utc_start", verify_integrity=True)
        balance = read(runs / case / "balance.csv")
        if not gen.index.equals(clock) or len(balance) != area_count*len(clock):
            raise ValueError("Wrong market dispatch clock")
        area_groups = balance.groupby("utc_start", sort=False)
        for t in times:
            offers = by_time.get_group(t).copy()
            if not offers.offer.is_unique or set(offers.offer) != set(gen):
                raise ValueError("Unmatched offer labels")
            offers["generation_mw"] = gen.loc[t, offers.offer].to_numpy()
            areas = area_groups.get_group(t).set_index("area", verify_integrity=True)
            if set(areas.index) != set(reference_areas.index):
                raise ValueError("Unmatched area labels")
            powers = _original(grid, offers, areas, weights=weights)
            if case == "reference" and t == first:
                _match(powers, reference_powers, "Opening bus injections")
            samples[t, case] = powers
    return grid, cuts, samples, reference_powers, archived.constrained_flow_mw.to_numpy()


def solve(grid, powers, method):
    log = []
    start = perf_counter()
    flow, buses = physical_dispatch(grid, scheduled(powers), powers[2], powers[1], powers[0],
                                    enforce_thermal=True, prefer_ipm=method == "highs-ipm", solver_log=log)
    seconds = perf_counter()-start
    if (len(log) != 1 or not np.isfinite(flow.values).all() or not np.isfinite(buses.values).all()
            or buses.balance_residual_mw.abs().max() > EQUATION_TOLERANCE_MW
            or (flow.abs() - grid.branches.rating_mw).max() > EQUATION_TOLERANCE_MW):
        raise ValueError("Unverified constrained dispatch")
    return flow.to_numpy(), buses[list(FIELDS)].to_numpy().T, log[0], seconds


def run(reference, runs, output, method, add_crossing=False):
    grid, cuts, samples, baseline, archived = inputs(reference, runs)
    if add_crossing:
        from euroenergy.balkan_topology import extend

        grid, topology = extend(grid)
        cuts = boundaries(grid)
    routing = GridRouting(grid)
    output.mkdir(parents=True, exist_ok=True)
    source = {"schema_version": 1, "forecast_eligible": False, "market_sha256": benchmark_hash(),
              "grid_sha256": GRID_HASH, "requested": method, "branches": len(grid.branches),
              "buses": len(grid.buses), "crossings": {k: int(abs(v).sum()) for k, v in cuts.items()}}
    if add_crossing:
        source["extension"] = topology
    elif method == "highs-ds":
        flow, _, _, _ = solve(grid, baseline, method)
        source["archived_first_max_mw"] = _match(flow, archived, "Archived March grid")
    fingerprint = digest(source)
    rows = []
    for i, t in enumerate(TIMES):
        for case in CASES:
            path = output / f"{i:02d}-{case}.npz"
            receipt = path.with_suffix(".json")
            powers = samples[t, case]
            spec = {"case": case, "utc_start": t.isoformat(), "fingerprint": fingerprint}
            if receipt.exists():
                row = json.loads(receipt.read_bytes())
                if (any(row[k] != v for k, v in spec.items()) or row["sha256"] != _sha256(path)):
                    raise ValueError("Different stored dispatch receipt")
                with np.load(path, allow_pickle=False) as stored:
                    flow, actions = stored["flow"], stored["actions"]
            else:
                flow, actions, solver, seconds = solve(grid, powers, method)
                with path.open("xb") as out:
                    np.savez_compressed(out, flow=flow, actions=actions)
                row = {**spec, "used": solver, "seconds": seconds, "sha256": _sha256(path)}
                with receipt.open("x", encoding="utf-8") as out:
                    json.dump(row, out, indent=2, allow_nan=False)
            check = check_actions(powers, actions)
            residuals = routing.audit(flow, scheduled(powers)+adjustment(actions))
            exports = {k: float(v @ flow) for k, v in cuts.items()}
            rows.append({**row, **check, "residuals": residuals, "exports_mw": exports})
            print(t, case, row["used"], round(row["seconds"], 2), round(exports["BG--GR"], 3), flush=True)
    verified = {**source, "solutions": rows}
    target = output / "summary.json"
    if target.exists():
        if json.loads(target.read_bytes()) != verified:
            raise ValueError("Saved physical results changed")
    else:
        with target.open("x", encoding="utf-8", newline="\n") as out:
            json.dump(verified, out, indent=2, allow_nan=False)
            out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--method", choices=METHODS, required=True)
    parser.add_argument("--add-crossing", action="store_true")
    run(**vars(parser.parse_args()))
