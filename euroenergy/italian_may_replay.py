"""Run the prespecified Italian geography and demand comparisons on the complete May inputs."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import terna
from euroenergy.entsoe_evidence import _spans
from euroenergy.french_nuclear_replay import clear
from euroenergy.grid_zones import load_grid_with_country_assignments
from euroenergy.italian_allocation_check import read_window
from euroenergy.italian_generation_grid import GRID_PROOF, GRID_SHA, regional_export, solve
from euroenergy.italian_generation_replay import evaluate, save_tables, variants
from euroenergy.italian_market import internal_pairs
from euroenergy.italian_replay import italian_grid
from euroenergy.italian_validation import _cut_scores, _model_exchanges
from euroenergy.italian_validation_plan import ARCHIVE, STUDY, may_inputs
from euroenergy.nordic_replay import inputs, verified_archive
from euroenergy.nordic_validation import _control, _panel
from euroenergy.routing_inventory import verified
from euroenergy.sources import GRID_FILES, _sha256
from euroenergy.swiss_restart_replay import read_tables
from euroenergy.zonal_inputs import read_registry


ALLOCATION = Path("docs/benchmarks/italian-independent-allocation-2026.json")
ALLOCATION_PIN = "955b2f85e489ef12482e8f438d72da3ec6801095f20c93d267a71cc32f9624fc"


def network(data, reference, full, prices):
    country = data/"local"/STUDY
    geo = country/"may"
    source = data/"grid"
    if {k: _sha256(source/k) for k in GRID_FILES} != verified(GRID_PROOF, GRID_SHA)["grid_sha256"]:
        raise ValueError("Changed grid files")
    summary = json.loads((reference/"joint/summary.json").read_bytes())
    original, = [r for r in summary["additional_zonal_reconstructions"] if r["registry"]["country"] == "IT"]
    spec, sha = read_registry(geo/"IT.json")
    stop = full[-1]+pd.Timedelta(minutes=15)
    grid, evidence = load_grid_with_country_assignments(source, country/"country-assignments.csv", full[0], stop)
    grid, assignment = italian_grid(grid, source, geo/"IT-grid", spec, full[672], stop)
    bounds, limits = prices.limits(full[672:], spec)
    if (evidence != summary["bus_country_assignments"] or assignment != original["grid"]
            or limits != original["limits"] or sha != original["registry_sha256"]):
        raise ValueError("May network or Italian offer limits differ from control")
    return grid, internal_pairs(spec), bounds


def schedule_coverage(raw, labels, clock):
    """Audit the whole workbook and require every reading in both weeks."""
    column = terna.MONTHLY["SchedInternalExchg"][-1]
    local = pd.to_datetime(raw.Date)
    utc = local.dt.tz_localize("Europe/Rome").dt.tz_convert("UTC")
    wide = raw.assign(utc=utc).pivot(index="utc", columns="Flow", values=column).sort_index()
    month = pd.date_range("2026-05-01", "2026-06-01", freq="15min", inclusive="left", tz="Europe/Rome")
    full = pd.date_range("2026-05-11", periods=1344, freq="15min", tz="UTC")
    if (not wide.index.equals(month.tz_convert("UTC")) or set(wide) != set(labels)
            or not clock.equals(full[672:]) or np.isinf(wide).any().any()
            or not np.isfinite(wide.loc[full]).all().all()):
        raise ValueError("Invalid Terna schedule coverage in May")
    gaps = {key: _spans(wide.index[wide[key].isna()]) for key in wide if wide[key].isna().any()}
    return wide.loc[clock].rename_axis(index=None, columns=None), gaps


def meters(folder, pairs, clock):
    labels = {a[3:]+" -> "+b[3:]: (a, b) for a, b in pairs}
    data, sources = {}, {}
    for key in ("SchedInternalExchg", "PhysInternalFlow"):
        raw, sources[key] = terna._monthly_data(folder, key, clock)
        if key == "SchedInternalExchg":
            frame, sources[key]["missing_outside_study_utc"] = schedule_coverage(raw, labels, clock)
        else:
            frame = terna._quarters(raw, "Flow", terna.MONTHLY[key][-1], labels, clock)
        data[key] = frame.rename(columns=labels)
    return data, sources


def decision(cases):
    control, price, flows = [cases[k] for k in ("reference", "geography", "combined")]
    result = {}
    for name, row in (("geography", price), ("combined", flows)):
        for run in (control, row):
            if (run["italy"]["price_eur_per_mwh"]["count"] != 4704 or run["grid"]["metered_flow_mw"]["count"] != 4704
                    or run["price_eur_per_mwh"]["count"] != 25536 or run["spread_eur_per_mwh"]["count"] != 11424):
                raise ValueError("Incomplete fixed panel")
        comparison = ("price_eur_per_mwh", "unserved_mwh", "artificial_supply_mwh", "artificial_absorption_mwh")
        differences = {k: (row[k]["mae"]-control[k]["mae"] if k == "price_eur_per_mwh" else row[k]-control[k])
                       for k in comparison}
        if name == "combined":
            differences.update({"regional_"+k: row["grid"][k]-control["grid"][k] for k in ("artificial_mwh", "unserved_mwh")})
        if not np.isfinite(list(differences.values())).all():
            raise ValueError("Nonfinite change in independent validation")
        result[name] = {"guardrail_changes": differences, "guardrails_pass": max(differences.values()) <= 1e-6}
    result["geography"]["primary_improved"] = (
        price["italy"]["price_eur_per_mwh"]["mae"] < control["italy"]["price_eur_per_mwh"]["mae"])
    result["combined"]["primary_improved"] = (
        flows["grid"]["metered_flow_mw"]["mae_mw"] < control["grid"]["metered_flow_mw"]["mae_mw"])
    result["both_weeks_verified"] = False
    return result


def save(path, report):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")


def run(reference, output, *, workers=1, data=Path("data")):
    plan, loader, pin = may_inputs()
    span = plan["windows"]["may"]
    full = pd.date_range(span["calibration_start"], span["end_exclusive"], freq="15min", inclusive="left")
    clock = full[672:]
    prices = loader(data, full, clock[0])
    market = inputs(reference, window="may")
    grid, pairs, bounds = network(data, reference, full, prices)
    generation, load, evidence = read_window(data/ARCHIVE/"actuals", "may", 2)
    expected = verified(ALLOCATION, ALLOCATION_PIN)["cases"]["may"]
    if (any(expected[k] != v for k, v in evidence.items()) or evidence["gaps_utc"]
            or not expected["allocation"]["complete"] or evidence["quarantined_outgoing"]):
        raise ValueError("Incomplete or changed Italian coverage")
    models = variants(market, generation, load, validation_clock=full)
    if list(models) != plan["comparison"]["cases"] or not 1 <= workers <= 3:
        raise ValueError("Unexpected validation cases or worker count")
    comparison = json.loads((reference/"comparison.json").read_bytes())
    archive = verified_archive(reference, data, window="may")
    report = {"schema_version": 1, "plan_sha256": pin, "forecast_eligible": False, "window": span,
              "usage": "independent_historical_replay", "quarters": len(clock), "grid_proof_sha256": GRID_SHA,
              "allocation_sha256": ALLOCATION_PIN, "workers": workers, "comparison_sha256": _sha256(reference/"comparison.json"),
              "areas": len(market[0].columns), "corridors": len(market[3]), "cases": {}}
    output.mkdir(parents=True, exist_ok=False)
    for name, model in models.items():
        print(f"Clearing May {name}", flush=True)
        solution, elapsed = clear(model, model[2], clock=clock)
        if name == "reference":
            report["control_differences"] = _control(reference/"joint", solution)
        report["cases"][name] = {"files": save_tables(output/name, solution), "solve_seconds": elapsed}
    save(output/"cleared.json", report)
    panel = _panel(archive, reference, comparison, clock=clock)
    tasks, trades, simulated = {}, {}, {}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for name, model in models.items():
            entry = report["cases"][name]
            solution = read_tables(output/name, entry["files"])
            entry.update(evaluate(solution, model, panel, generation, pairs, clock=clock))
            folder = output/name/"regional"
            regional_export(folder, model, solution)
            trades[name], _ = _model_exchanges(folder, clock, pairs, bounds, True)
            tasks[name] = pool.submit(solve, folder, grid, pairs, trades[name], clock=clock)
            print(f"Submitted May {name} grid", flush=True)
        for name, task in tasks.items():
            simulated[name], report["cases"][name]["grid"] = task.result()
    observed, report["validation_sources"] = meters(data/"raw/terna", pairs, clock)
    for name, entry in report["cases"].items():
        entry["grid"]["metered_flow_mw"] = _cut_scores(observed["PhysInternalFlow"], simulated[name], pairs)
        entry["grid"]["internal_schedule_mw"] = _cut_scores(observed["SchedInternalExchg"], trades[name], pairs)
    report["decision"] = decision(report["cases"])
    save(output/"validation.json", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=1)
    run(**vars(parser.parse_args()))
