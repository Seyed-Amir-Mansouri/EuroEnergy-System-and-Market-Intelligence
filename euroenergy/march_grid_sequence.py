"""Run a chronological European grid case with a reusable LP and independently checkable solutions."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np

from euroenergy import balkan_grid as study
from euroenergy.balkan_grid_week import array_digest, verify
from euroenergy.grid_routing import GridRouting
from euroenergy.grid_sequence import DispatchSequence
from euroenergy.nordic_replay import REFERENCE
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256


WEEK = Path("docs/benchmarks/march-2026-balkan-grid-week.json")
NEIGHBORS = ("AT", "DE-LU", "FR", "IT-North")
# The recorded file digests include timings. Pin the reference dispatch and all other fields separately.
COLD_REFERENCE = "340b6913503e2d35e6423d2cb165ae6da834f9caface810223bd3ff0d83a3527"
RUNS = Path("outputs/data-foundation/market-geography/bulgaria-march/run-01")
ARCHIVE = Path("outputs/data-foundation/market-geography/bulgaria-march/grid-week-01/original")


def swiss_cuts(grid):
    branches = grid.branches
    a, b = branches.bus0.map(grid.buses.area), branches.bus1.map(grid.buses.area)
    cuts = {"CH--"+neighbor: ((a.eq("CH") & b.eq(neighbor)).astype(int)
                             -(b.eq("CH") & a.eq(neighbor)).astype(int)).to_numpy() for neighbor in NEIGHBORS}
    if (not all(abs(v).sum() for v in cuts.values())
            or not np.array_equal(np.abs(list(cuts.values())).sum(axis=0), a.eq("CH") ^ b.eq("CH"))):
        raise ValueError("Incomplete Swiss boundaries")
    return cuts


def cold_digest(rows):
    return digest([{k: v for k, v in row.items() if k not in ("sha256", "seconds")} for row in rows])


def setup(runs, archive, reference, case):
    original = archive/"summary.json"
    report = json.loads(original.read_bytes())
    prior = [row for row in report["solutions"] if row["market_case"] == "reference"]
    if (report["market_sha256"] != study.benchmark_hash() or report["grid_sha256"] != study.GRID_HASH
            or report["added_crossing"] or report["forecast_eligible"] or cold_digest(prior) != COLD_REFERENCE):
        raise ValueError("Different cold-start grid or solution")
    grid, cuts, samples, _, _ = study.inputs(reference, runs, full_week=True)
    if [r["utc_start"] for r in prior] != [t.isoformat() for t in study.CLOCK]:
        raise ValueError("Wrong baseline grid times")
    powers = [samples[t, "reference"] for t in study.CLOCK]
    if any(array_digest(*a) != r["inputs_sha256"] for a, r in zip(powers, prior, strict=True)):
        raise ValueError("Different grid schedule")
    spec = {"case": case, "schema_version": 1, "forecast_eligible": False, "purpose": "historical_development_only",
            "cold_grid_summary_sha256": _sha256(original), "quarters": len(powers),
            "grid_sha256": study.GRID_HASH, "market_sha256": study.benchmark_hash(),
            "clock_start": study.CLOCK[0].isoformat(), "solver": "highspy-simplex", "threads": 1}
    if case != "reference":
        from euroenergy.swiss_allocation import prepare

        powers, spec["allocation"] = prepare(case, grid, powers, runs)
    return grid, cuts | swiss_cuts(grid), powers, prior, spec


def generate(output, case="reference", runs=RUNS, archive=ARCHIVE, reference=REFERENCE):
    if output.exists():
        raise FileExistsError("Use a new sequence folder")
    grid, cuts, schedules, _, report = setup(runs, archive, reference, case)
    write_sequence(output, grid, cuts, schedules, report)


def write_sequence(output, grid, cuts, schedules, report, *, clock=study.CLOCK):
    """Solve and retain both optimizer vectors for each quarter of a frozen week."""
    if (len(clock) != 672 or report["quarters"] != len(clock) or len(schedules) != len(clock)
            or report["clock_start"] != clock[0].isoformat() or not clock.is_unique
            or not (clock[1:]-clock[:-1] == study.CLOCK[1]-study.CLOCK[0]).all()):
        raise ValueError("Incomplete or misaligned grid sequence")
    output.mkdir(parents=True, exist_ok=False)
    routing = GridRouting(grid)
    started = perf_counter()
    seq = DispatchSequence(grid, schedules[0])
    report.update(version=seq.version, construction_seconds=perf_counter()-started)
    solutions = []
    for i, (stamp, powers) in enumerate(zip(clock, schedules, strict=True)):
        x, dual, metrics = seq.solve(powers)
        flow, actions = seq.split(x)
        review = verify(flow, actions, powers, routing, cuts)
        path = output/f"{i:03}.npz"
        with path.open("xb") as f:
            np.savez_compressed(f, primal=x, dual=dual)
        solutions.append({"utc_start": stamp.isoformat(), "inputs_sha256": array_digest(*powers),
                          "file_sha256": _sha256(path), "point_sha256": array_digest(x, dual), **metrics, **review})
        if i % 48 == 0:
            print(stamp, i+1, round(sum(r["seconds"] for r in solutions), 2), flush=True)
    report.update(solutions=solutions, points_digest=digest([r["point_sha256"] for r in solutions]),
                  wall_seconds=perf_counter()-started)
    with (output/"summary.json").open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case", default="reference")
    parser.add_argument("--runs", type=Path, default=RUNS)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    generate(**vars(parser.parse_args()))
