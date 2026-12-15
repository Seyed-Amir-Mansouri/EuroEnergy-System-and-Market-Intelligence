"""Audit constrained June noon flows on two networks for the partial historical market only."""

import argparse
import json
from pathlib import Path

from euroenergy import balkan_grid as study
from euroenergy import balkan_grid_audit as audit
from euroenergy import balkan_grid_week as replay
from euroenergy import balkan_grid_week_audit as scores
from euroenergy import routing_borders
from euroenergy.balkan_topology import extend
from euroenergy.french_grid import _network
from euroenergy.nordic_replay import _reference_study
from euroenergy.routing_diagnostic import check_partial
from euroenergy.routing_plan import GEOGRAPHY, PLAN_DIGEST, read_routing_plan
from euroenergy.sources import _sha256


MARKET_SHA = "a5431452d5816f93c8d7d9b29e67e9d0459163a78a7c9e59249d8c95af091960"
GRID_SHA = "a66d09c8303a94b21af1b33436ffeedc7c5db54784d03080a5e2c043b6a52e16"
CLOCK, _ = _reference_study("june")
NOON = CLOCK[CLOCK.hour == 12]
HOURS = NOON[::4]


def inputs(reference, runs):
    manifest = runs / "partial-diagnostic.json"
    folder = reference / "joint"
    if _sha256(manifest) != MARKET_SHA or _sha256(folder / "grid_branches.csv") != GRID_SHA:
        raise ValueError("Require the reproduced partial June market and original network")
    report = json.loads(manifest.read_bytes())
    for name in ("summary.json", "generation_dispatch.csv", "zonal_clearing.csv"):
        if report["controls"]["joint"]["sha256"][name] != _sha256(folder/name):
            raise ValueError("Changed original June dispatch")
    summary = json.loads((folder/"summary.json").read_bytes())
    check_partial(read_routing_plan(), "joint", summary)
    countries = Path("data/local") / GEOGRAPHY / "country-assignments.csv"
    grid = _network(summary, CLOCK, countries=countries, area_count=45)
    grid, _, samples, _, _ = study.samples_from_market(folder, runs, report, grid, CLOCK, NOON, 45)
    return grid, samples


def network(grid, samples, output, extended, verify_only):
    spec = {"schema_version": 1, "forecast_eligible": False, "purpose": "partial_geography_diagnostic_only",
            "qualifies_for_replication": False, "source_plan_sha256": PLAN_DIGEST, "requested": replay.METHOD,
            "market_sha256": MARKET_SHA, "grid_sha256": GRID_SHA, "hours_utc": [h.isoformat() for h in HOURS],
            "quarters": len(NOON), "quarter_minutes": 15, "cases": list(study.CASES), "added_crossing": extended}
    if extended:
        grid, spec["extension"] = extend(grid)
    cuts = study.boundaries(grid)
    spec.update(buses=len(grid.buses), branches=len(grid.branches),
                crossings={k: int(abs(v).sum()) for k, v in cuts.items()})
    return replay.solve_samples(grid, cuts, samples, spec, NOON, output, verify_only)


def compare(reports, meters):
    out = {"schema_version": 1, "forecast_eligible": False, "purpose": "partial_geography_diagnostic_only",
           "qualifies_for_replication": False, "source_plan_sha256": PLAN_DIGEST, "market_sha256": MARKET_SHA,
           "grid_sha256": GRID_SHA, "hours_utc": [h.isoformat() for h in HOURS], "quarters_per_case": len(NOON),
           "meter_mw": meters.to_dict("list"), "solutions": {}, "market_changes": {}, "topology_changes": {}}
    models = {}
    first = reports["original"]["solutions"]
    second = reports["extended"]["solutions"]
    for a, b in zip(first, second, strict=True):
        if any(a[k] != b[k] for k in ("market_case", "case", "utc_start", "inputs_sha256")):
            raise ValueError("Changing the network altered the market inputs")
    for name, result in reports.items():
        stats = {k: result[k] for k in ("buses", "branches", "crossings", "distinct_solves", "seconds", "requested")}
        if name == "extended":
            stats["extension"] = result["extension"]
        for case in study.CASES:
            frame, metrics = scores.panel(result, case, times=NOON)
            models[name, case] = frame
            stats[case] = {**metrics, **audit.errors(frame, meters, hours=HOURS)}
        out["solutions"][name] = stats
        out["market_changes"][name] = scores.effect(models[name, "reference"], models[name, "both"],
                                                   meters, hours=HOURS)
    for case in study.CASES:
        out["topology_changes"][case] = scores.effect(models["original", case], models["extended", case],
                                                     meters, hours=HOURS)
    return out


def run(reference, runs, grid_root, case, output=None):
    if (case == "audit") != (output is not None):
        raise ValueError("Provide the report path only for the paired audit")
    grid, samples = inputs(reference, runs)
    if case != "audit":
        network(grid, samples, grid_root/case, case == "extended", False)
        return
    results = {name: network(grid, samples, grid_root/name, name == "extended", True)
               for name in ("original", "extended")}
    evidence = routing_borders.inventory()["june"]["observations"]
    targets = routing_borders.measurements(Path("data"), "june", evidence)
    report = compare(results, audit.observed(targets, clock=CLOCK, hours=HOURS))
    report["meter_receipt_sha256"] = evidence["receipt_sha256"]
    report["summary_sha256"] = {name: _sha256(grid_root/name/"summary.json") for name in results}
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("reference", "runs", "grid-root"):
        parser.add_argument("--"+key, type=Path, required=True)
    parser.add_argument("--case", choices=("original", "extended", "audit"), required=True)
    parser.add_argument("--output", type=Path)
    run(**vars(parser.parse_args()))
