"""Replay both Bulgarian market cases over a complete March week with resumable network checks."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from euroenergy import balkan_grid as study
from euroenergy.balkan_topology import extend
from euroenergy.french_solvers import adjustment, check_actions, scheduled
from euroenergy.grid_routing import GridRouting
from euroenergy.nordic_replay import REFERENCE
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256


METHOD = "highs-ipm"


def array_digest(*arrays):
    checksum = sha256()
    for block in arrays:
        values = np.asarray(block, dtype="<f8")
        if not np.isfinite(values).all():
            raise ValueError("Nonfinite grid values")
        checksum.update(str(values.shape).encode("ascii"))
        checksum.update(values.tobytes(order="C"))
    return checksum.hexdigest()


def setup(reference, runs, add_crossing):
    grid, cuts, samples, _, _ = study.inputs(reference, runs, full_week=True)
    spec = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_development_only",
            "requested": METHOD, "market_sha256": study.benchmark_hash(), "grid_sha256": study.GRID_HASH,
            "utc_start": study.CLOCK[0].isoformat(), "quarters": len(study.CLOCK), "quarter_minutes": 15,
            "cases": list(study.CASES), "added_crossing": add_crossing}
    if add_crossing:
        grid, topology = extend(grid)
        spec["extension"] = topology
        cuts = study.boundaries(grid)
    spec["buses"] = len(grid.buses)
    spec["branches"] = len(grid.branches)
    spec["crossings"] = {k: int(abs(v).sum()) for k, v in cuts.items()}
    return grid, cuts, samples, spec


def tasks(samples, spec, *, times=None):
    fingerprint = digest(spec)
    for i, t in enumerate(study.CLOCK if times is None else times):
        seen = {}
        for case in study.CASES:
            powers = samples[t, case]
            key = array_digest(*powers)
            owner = seen.setdefault(key, case)
            yield f"{i:03d}-{owner}.npz", powers, {
                "utc_start": t.isoformat(), "case": owner, "inputs_sha256": key, "study_sha256": fingerprint,
            }, case


def verify(flow, actions, powers, routing, cuts):
    metrics = check_actions(powers, actions)
    tests = routing.audit(flow, scheduled(powers) + adjustment(actions))
    return {**metrics, "residuals": tests, "exports_mw": {k: float(v @ flow) for k, v in cuts.items()}}


def save(path, identity, flow, actions, used, seconds):
    row = {**identity, "used": used, "seconds": seconds, "arrays_sha256": array_digest(flow, actions)}
    payload = json.dumps(row, sort_keys=True, allow_nan=False)
    if path.exists():
        raise FileExistsError(path)
    with NamedTemporaryFile(dir=path.parent, suffix=".partial", delete=False) as f:
        np.savez_compressed(f, flow=flow, actions=actions, receipt=payload, checksum=digest(row))
    Path(f.name).rename(path)


def read(path, identity):
    with np.load(path, allow_pickle=False) as pack:
        row = json.loads(pack["receipt"].item())
        flow, actions = pack["flow"], pack["actions"]
        if (set(row) != set(identity) | {"used", "seconds", "arrays_sha256"}
                or any(row[k] != v for k, v in identity.items()) or digest(row) != pack["checksum"].item()
                or row["used"] not in (*study.METHODS, "highs-ds-no-presolve")
                or not np.isfinite(row["seconds"]) or row["seconds"] <= 0
                or row["arrays_sha256"] != array_digest(flow, actions)):
            raise ValueError(f"Unverified inputs, solver or solution in {path.name}")
    return flow, actions, row


def run(runs, output, add_crossing=False, reference=REFERENCE, verify_only=False):
    grid, cuts, samples, spec = setup(reference, runs, add_crossing)
    return solve_samples(grid, cuts, samples, spec, study.CLOCK, output, verify_only)


def solve_samples(grid, cuts, samples, spec, times, output, verify_only):
    if (len(times) != spec["quarters"] or not times.is_unique or not times.is_monotonic_increasing
            or set(samples) != {(t, case) for t in times for case in study.CASES}):
        raise ValueError("Missing or repeated market cases on the requested grid clock")
    routing = GridRouting(grid)
    summary = output / "summary.json"
    if verify_only and not summary.is_file():
        raise ValueError("No complete grid week to verify")
    if summary.exists():
        verify_only = True
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    results = {}
    seconds = 0.
    print("Grid ready", spec["branches"], "branches", flush=True)
    for name, powers, identity, case in tasks(samples, spec, times=times):
        path = output / name
        if name not in results:
            if not path.exists() and not verify_only:
                flow, actions, method, elapsed = study.solve(grid, powers, METHOD)
                verify(flow, actions, powers, routing, cuts)
                save(path, identity, flow, actions, method, elapsed)
            flow, actions, row = read(path, identity)
            result = verify(flow, actions, powers, routing, cuts)
            results[name] = {**row, "file": name, "sha256": _sha256(path), **result}
            seconds += row["seconds"]
        row = results[name]
        rows.append({**row, "market_case": case})
        if len(rows) % 8 == 0:
            print(identity["utc_start"], "quarters", len(rows)//2, "distinct solves", len(results),
                  "solver s", round(seconds, 1), flush=True)
    if set(results) != {p.name for p in output.glob("*.npz")}:
        raise ValueError("Unexpected weekly grid files")
    report = {**spec, "distinct_solves": len(results), "seconds": seconds, "solutions": rows}
    if verify_only:
        if report != json.loads(summary.read_bytes()):
            raise ValueError("Previously completed run differs from verified dispatches")
    else:
        with summary.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, indent=2, allow_nan=False)
            f.write("\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--add-crossing", action="store_true")
    parser.add_argument("--verify-only", action="store_true")
    run(**vars(parser.parse_args()))
