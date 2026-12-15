"""Check repeated solutions and independently score the exported Italian market and grid traces."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import terna
from euroenergy.french_nuclear_replay import TABLES
from euroenergy.italian_generation_grid import GRID_PROOF, GRID_SHA
from euroenergy.italian_generation_replay import CASES, INVENTORY_SHA
from euroenergy.italian_generation_sources import REGISTRY
from euroenergy.italian_market import ZONES, internal_pairs
from euroenergy.nordic_archive import CLOCK
from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import read_registry


def repeated(first, second):
    if first.resolve() == second.resolve():
        raise ValueError("Provide two separate European market runs")
    models = [json.loads((folder/"market.json").read_bytes()) for folder in (first, second)]
    times = {}
    for key in CASES:
        left, right = [row["cases"][key] for row in models]
        times[key] = [left.pop("solve_seconds"), right.pop("solve_seconds")]
        if not np.isfinite(times[key]).all() or min(times[key]) <= 0 or set(left["files"]) != set(TABLES):
            raise ValueError("Invalid runtime or market file set")
        for table in TABLES:
            if any(_sha256(folder/key/(table+".csv")) != left["files"][table] for folder in (first, second)):
                raise ValueError(f"Different repeated solution for {key} {table}")
    if (models[0] != models[1] or tuple(models[0]["cases"]) != CASES
            or models[0]["inventory_sha256"] != INVENTORY_SHA or models[0]["forecast_eligible"] is not False):
        raise ValueError("Market scores or evidence differ")
    return times


def verify_errors(expected, actual, model, pairs, *, clock=CLOCK):
    if (not actual.index.equals(clock) or not model.index.equals(clock)
            or set(actual) != set(pairs) or set(model) != set(pairs)):
        raise ValueError("Different metered geography or time axis")
    errors = []
    for pair in pairs:
        delta = model[pair].to_numpy()-actual[pair].to_numpy()
        errors.append(delta)
        stats = expected["by_cut"]["--".join(pair)]
        if (stats["count"] != len(clock) or not np.isfinite(delta).all() or not np.allclose(
                [np.abs(delta).mean(), delta.mean(), np.sqrt(np.mean(delta**2))],
                [stats["mae"], stats["bias"], stats["rmse"]], atol=1e-6, rtol=0)):
            raise ValueError("Different signed Italian error statistics")
    if (expected["count"] != np.size(errors)
            or abs(np.abs(errors).mean()-expected["mae_mw"]) > 1e-6):
        raise ValueError("Different pooled Italian score")


def verify_grid_exports(grid, market, checks, observations, pairs, clock):
    files = {}
    for name in ("flows", "diagnostics"):
        path = grid/(name+".csv")
        if _sha256(path) != checks[name+"_sha256"]:
            raise ValueError("Changed Italian grid export")
        files[name] = pd.read_csv(path, parse_dates=["utc_start"], index_col="utc_start")
    flows, diagnostics = files["flows"], files["diagnostics"]
    if (list(flows) != list(map(str, pairs)) or not diagnostics.index.equals(clock)
            or not np.isfinite(diagnostics).all().all() or diagnostics.residual_mw.max() > 1e-4
            or diagnostics.net_deviation_mw.max() > 1e-4):
        raise ValueError("Unexpected Italian grid diagnostics")
    for name, field in (("redispatch_mw", "redispatch_up_plus_down_mwh"), ("artificial_mw", "artificial_mwh"),
                        ("unserved_mw", "unserved_mwh"), ("rerouted_border_mw", "rerouted_border_mwh")):
        if abs(diagnostics[name].sum()/4-checks[field]) > 1e-5:
            raise ValueError("Different Italian grid energy totals")
    flows.columns = pd.MultiIndex.from_tuples(pairs)
    transfers = pd.read_csv(market/"transfers.csv", parse_dates=["utc_start"], index_col="utc_start")
    signed = pd.DataFrame({(a, b): transfers[a+"--"+b] if a+"--"+b in transfers else -transfers[b+"--"+a]
                           for a, b in pairs})
    verify_errors(checks["metered_flow_mw"], observations["PhysInternalFlow"], flows, pairs, clock=clock)
    verify_errors(checks["internal_schedule_mw"], observations["SchedInternalExchg"], signed, pairs, clock=clock)


def verify(first, second, grid, data=Path("data")):
    times = repeated(first, second)
    proof = verified(GRID_PROOF, GRID_SHA)
    report = json.loads((grid/"validation.json").read_bytes())
    original = json.loads((first/"market.json").read_bytes())
    if (report["market_sha256"] != _sha256(first/"market.json") or report["grid_proof_sha256"] != GRID_SHA
            or report["forecast_eligible"] is not False or tuple(report["cases"]) != CASES
            or any(report[k] != v for k, v in original.items() if k != "cases")):
        raise ValueError("Unmatched grid and market studies")
    pairs = internal_pairs(read_registry(REGISTRY)[0])
    observations, receipts = terna.comparison_data(data/"raw/terna", pairs, CLOCK)
    for name in ("SchedInternalExchg", "PhysInternalFlow"):
        if receipts[name] != proof["validation_sources"][name]:
            raise ValueError("Terna source changed")
    for key, entry in report["cases"].items():
        if {k: v for k, v in entry.items() if k != "grid"} != original["cases"][key]:
            raise ValueError("Changes to market metrics after clearing")
        verify_grid_exports(grid/key, first/key, entry["grid"], observations, pairs, CLOCK)
    print(f"{len(CASES)*len(TABLES)} identical market files")
    print(f"{len(CASES)*len(pairs)*len(CLOCK)} schedule and as many physical flow observations")
    print(f"Market runtimes in seconds {times}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first", type=Path, required=True)
    parser.add_argument("--second", type=Path, required=True)
    parser.add_argument("--grid", type=Path, required=True)
    verify(**vars(parser.parse_args()))
