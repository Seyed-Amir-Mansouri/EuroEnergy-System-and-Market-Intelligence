"""Run and independently verify the prespecified external grid cases on a complete control week."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import march_sequence_audit as audit
from euroenergy.balkan_exchanges import FIXED, FREE
from euroenergy.external_trade_grid import PAIRS, PLACEMENTS, label, schedules_for_market
from euroenergy.external_trade_grid_audit import LINKS, POLAND, check_positions, compile_dispatch, panel
from euroenergy.external_validation_market import prepare, save
from euroenergy.external_validation_plan import PIN, STUDY
from euroenergy.external_validation_sources import observations
from euroenergy.grid_routing import GridRouting
from euroenergy.march_grid_sequence import write_sequence
from euroenergy.sources import _sha256


def setup(data, reference, window, market, mode, evidence):
    header, cases, clock, model, trade, _, _ = prepare(data, reference, window)
    report = json.loads((market/"replay.json").read_bytes())
    proof = json.loads(evidence.read_bytes())
    if (any(report[k] != v or proof[k] != v for k, v in header.items())
            or proof["replay_sha256"][0] != _sha256(market/"replay.json")
            or proof["matching_market_exports"] != 3*len(cases)
            or set(report["cases"]) != set(cases) or set(proof["cases"]) != set(cases)
            or any(proof["cases"][k]["files"] != report["cases"][k]["files"] for k in cases)):
        raise ValueError("Different or unverified market replay")
    identity = {"purpose": header["usage"], "plan_sha256": PIN, "window": window,
                "comparison_sha256": header["comparison_sha256"], "market_verification_sha256": _sha256(evidence)}
    countries = data/"local"/STUDY/"country-assignments.csv"
    return clock, schedules_for_market(market, mode, reference, model, trade, report, clock, countries, identity)


def meters(data, window, clock):
    incoming, receipt = observations(data, window, 2)
    values = {}
    for pair in PAIRS+FREE+FIXED:
        boundary = pair in PAIRS
        column = label(pair) if boundary else "--".join(pair)
        for a, b in (pair, pair[::-1]):
            doc = receipt["documents"][f"A11-{a}-to-{b}"]
            if doc["native_minutes"] != (15 if column == POLAND else 60) or doc["missing_utc"]:
                raise ValueError(f"Unmatched A11 cadence or coverage on {column}")
        # External cuts measure imports. Bulgarian and Greek cuts measure exports.
        values[column] = incoming["A11", pair] * (1 if boundary else -1)
    frame = pd.DataFrame(values)
    if not frame.index.equals(clock) or not np.isfinite(frame.values).all():
        raise ValueError("Unmatched physical observations")
    return frame, receipt["receipts"]


def scores(rows, observed):
    if not np.isfinite(observed.values).all():
        raise ValueError("Missing or invalid native meter input")
    simulated = panel(rows, clock=observed.index)
    mean, target = simulated.resample("h").mean(), observed.resample("h").mean()
    other = ["--".join(pair) for pair in FREE+FIXED]
    primary = audit.errors(mean[LINKS], target[LINKS])
    if primary["count"] != 1344 or len(observed) != 672:
        raise ValueError("Incomplete primary test")
    return {"external_hourly": primary, "other_balkan_hourly": audit.errors(mean[other], target[other]),
            "poland_quarter_hourly": audit.errors(simulated[[POLAND]], observed[[POLAND]])}


def summarize(first, second, spec, grid, cuts, schedules, clock):
    a, b = audit.pair(first, second, spec, clock=clock)
    rows = a["solutions"]
    routing, compiled = GridRouting(grid), compile_dispatch(grid)
    residuals = []
    for i, (row, powers) in enumerate(zip(rows, schedules, strict=True)):
        audit.check_point(grid, routing, cuts, powers, first/f"{i:03}.npz", row, compiled)
        residuals.append(check_positions(row, grid, powers))
    result = {**spec, "points_digest": a["points_digest"], "identical_points": True, "version": a["version"],
              "solver_seconds": [sum(r["seconds"] for r in run["solutions"]) for run in (a, b)],
              "wall_seconds": [run["wall_seconds"] for run in (a, b)],
              "cold_retries": sum(r["cold_retry"] for r in rows),
              "maxima": {f: {k: max(r[f][k] for r in rows) for k in rows[0][f]}
                         for f in ("certificate", "residuals")}, "max_position_error_mw": max(residuals)}
    for name in ("redispatch", "unserved", "artificial"):
        result["grid_"+name+"_mwh"] = float(sum(row[name+"_mw"] for row in rows)/4)
    return rows, result


def grid_tests(cases):
    control, trial = cases["reference"], cases["terminals"]
    return {"lower_external_mae": trial["external_hourly"]["mae_mw"] < control["external_hourly"]["mae_mw"],
            "unserved_guard": trial["grid_unserved_mwh"] <= control["grid_unserved_mwh"],
            "assistance_guard": trial["grid_artificial_mwh"] <= control["grid_artificial_mwh"]}


def verify(data, reference, window, market, evidence, output, runs):
    report = {"schema_version": 1, "plan_sha256": PIN, "window": window, "forecast_eligible": False, "cases": {}}
    records = {}
    for mode in PLACEMENTS:
        clock, (grid, cuts, schedules, spec) = setup(data, reference, window, market, mode, evidence)
        records[mode], report["cases"][mode] = summarize(runs/mode/"01", runs/mode/"02", spec, grid, cuts,
                                                        schedules, clock)
    observed, report["meter_receipts"] = meters(data, window, clock)
    for mode, rows in records.items():
        report["cases"][mode].update(scores(rows, observed))
    report["decisions"] = grid_tests(report["cases"])
    save(output, report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--window", choices=("winter_trade", "summer_trade"), required=True)
    parser.add_argument("--market", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--mode", choices=PLACEMENTS)
    group.add_argument("--runs", type=Path)
    args = vars(parser.parse_args())
    if args["mode"] is None:
        args.pop("mode")
        verify(**args)
    else:
        args.pop("runs")
        output = args.pop("output")
        clock, inputs = setup(**args)
        write_sequence(output, *inputs, clock=clock)
