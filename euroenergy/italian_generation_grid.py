"""Replay each Italian market case through the same constrained regional network."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import terna
from euroenergy.french_nuclear_replay import PROOF, audit
from euroenergy.grid_zones import load_grid_with_country_assignments
from euroenergy.italian_generation_replay import CASES, FULL, INVENTORY_SHA, observations, variants
from euroenergy.italian_generation_sources import REGISTRY, ROOT
from euroenergy.italian_market import ZONES, internal_pairs, transfer_limits
from euroenergy.italian_replay import italian_grid
from euroenergy.italian_validation import _cut_scores, _flow_run, _model_exchanges
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE, inputs
from euroenergy.routing_inventory import verified
from euroenergy.sources import GRID_FILES, _sha256
from euroenergy.swiss_restart_replay import read_tables
from euroenergy.zonal_inputs import read_registry


GEOGRAPHY = REFERENCE.parent/"it-march-2026/crosswalk"
COUNTRIES = Path("data/raw/pilot-market-geography/norway-march-2026/fingrid-utsjoki/replay-country-assignments.csv")
GRID_PROOF = Path("docs/benchmarks/march-2026-italian-grid.json")
GRID_SHA = "6169e5ca55835596b94092a5dc410a23e5552d3ea07dde358c201a8b467cf97a"


def network(data, reference, crosswalk, countries, proof):
    grid_dir = data/"grid"
    if {name: _sha256(grid_dir/name) for name in GRID_FILES} != proof["grid_sha256"]:
        raise ValueError("Italian network files changed")
    summary = json.loads((reference/"joint/summary.json").read_bytes())
    spec, sha = read_registry(REGISTRY)
    original, = [r for r in summary["additional_zonal_reconstructions"] if r["registry"]["country"] == "IT"]
    end = CLOCK[-1]+pd.Timedelta(minutes=15)
    grid, evidence = load_grid_with_country_assignments(grid_dir, countries, FULL[0], end)
    grid, assignment = italian_grid(grid, grid_dir, crosswalk, spec, CLOCK[0], end)
    bounds, limits = transfer_limits(data, CLOCK, spec)
    if (evidence != summary["bus_country_assignments"] or assignment != original["grid"]
            or limits != original["limits"] or sha != original["registry_sha256"]):
        raise ValueError("Different grid assignments, registry or commercial limits")
    return grid, internal_pairs(spec), bounds


def regional_export(folder, model, solution):
    """Keep the original border sign and write only the regional solver's required fields."""
    _, offers, available, borders, lower, upper = model
    clock = available.index
    folder.mkdir()
    solution["balance"].loc[lambda f: f.area.isin(ZONES)].to_csv(folder/"zonal_clearing.csv", index=False)
    supply = {}
    for key, frame in (("generation_mw", solution["dispatch"]), ("available_mw", available)):
        supply[key] = frame.T.groupby(offers.area).sum().T[list(ZONES)].to_numpy().ravel()
    generation = pd.DataFrame(supply, index=pd.MultiIndex.from_product([clock, ZONES], names=["utc_start", "area"]))
    generation.to_csv(folder/"generation_dispatch.csv")
    selected = borders.loc[borders.origin.isin(ZONES) | borders.destination.isin(ZONES)]
    ids = selected.index
    values = {"simulated_exchange_mw": solution["transfers"], "lower_mw": lower, "upper_mw": upper}
    frame = pd.DataFrame({k: v[ids].to_numpy().ravel() for k, v in values.items()},
                         index=pd.MultiIndex.from_product([clock, ids], names=["utc_start", "border"]))
    frame.join(selected, on="border", validate="many_to_one").to_csv(folder/"border_exchanges.csv")


def solve(folder, grid, pairs, scheduled, *, clock=CLOCK):
    flows, diagnostics, checks = _flow_run(folder, grid, pairs, clock, True, hvdc=scheduled)
    if not flows.index.equals(clock) or not np.isfinite(flows).all().all() or len(checks["fixed_hvdc"]) != 2:
        raise ValueError("Expected complete metering traces and two modeled HVDC setpoints")
    for name, frame in (("flows", flows), ("diagnostics", diagnostics)):
        path = folder/(name+".csv")
        frame.to_csv(path, index_label="utc_start")
        checks[name+"_sha256"] = _sha256(path)
    return flows, checks


def run(market, output, *, workers=1, data=Path("data"), reference=REFERENCE, root=ROOT,
        countries=COUNTRIES, crosswalk=GEOGRAPHY):
    proof = verified(GRID_PROOF, GRID_SHA)
    expected = json.loads(PROOF.read_bytes())["march_comparison_sha256"]
    report = json.loads((market/"market.json").read_bytes())
    if (report["march_comparison_sha256"] != expected or _sha256(reference/"comparison.json") != expected
            or report["inventory_sha256"] != INVENTORY_SHA or tuple(report["cases"]) != CASES
            or report["forecast_eligible"] is not False or not 1 <= workers <= len(CASES)):
        raise ValueError("Invalid Italian market evidence or worker count")
    base = inputs(reference)
    models = variants(base, *observations(root))
    grid, pairs, bounds = network(data, reference, crosswalk, countries, proof)
    output.mkdir(parents=True, exist_ok=False)
    tasks, trades, modeled = {}, {}, {}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for key, model in models.items():
            entry = report["cases"][key]
            solution = read_tables(market/key, entry["files"])
            checks = audit(solution, model, model[2])
            if any(entry[k] != v for k, v in checks.items() if k in entry):
                raise ValueError("Inconsistent market diagnostics")
            folder = output/key
            regional_export(folder, model, solution)
            trades[key], _ = _model_exchanges(folder, CLOCK, pairs, bounds, True)
            print(f"Submitting {key}", flush=True)
            tasks[key] = pool.submit(solve, folder, grid, pairs, trades[key])
        for key, task in tasks.items():
            modeled[key], checks = task.result()
            report["cases"][key]["grid"] = checks
            print(f"Verified {key}", flush=True)
    observed, receipts = terna.comparison_data(data/"raw/terna", pairs, CLOCK)
    for name in ("SchedInternalExchg", "PhysInternalFlow"):
        if receipts[name] != proof["validation_sources"][name]:
            raise ValueError(f"Different validation source for {name}")
    physical, schedules = observed["PhysInternalFlow"], observed["SchedInternalExchg"]
    report.update(grid_proof_sha256=GRID_SHA, market_sha256=_sha256(market/"market.json"),
                  scheduled_vs_meter_mw=_cut_scores(physical, schedules, pairs), workers=workers)
    for key, entry in report["cases"].items():
        entry["grid"]["metered_flow_mw"] = _cut_scores(physical, modeled[key], pairs)
        entry["grid"]["internal_schedule_mw"] = _cut_scores(schedules, trades[key], pairs)
    (output/"validation.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--crosswalk", type=Path, default=GEOGRAPHY)
    parser.add_argument("--countries", type=Path, default=COUNTRIES)
    parser.add_argument("--workers", type=int, default=1)
    run(**vars(parser.parse_args()))
