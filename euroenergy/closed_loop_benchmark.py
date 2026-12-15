"""Isolate the 2026 closed-loop split in paired, full-envelope dispatch windows."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.eraa_hydro import ARCHIVE
from euroenergy.planning_benchmark import opening_input
from euroenergy.planning_evidence import REFERENCE
from euroenergy.planning_identity import REGISTRY
from euroenergy.scenario_audit import audit_scenario_archive
from euroenergy.scenario_run import (
    ARCHIVE_NAME, BALANCE_FIELDS, DATED_STORAGE_FIELDS, INDEX_NAME, MARKET_INPUT_FIELDS, WINDOW_FIELDS, _load_archive_window,
    _read_archive_index, run_chronological_scenario,
)
from euroenergy.sources import _sha256
from euroenergy.tyndp_reference import BASE_WEATHER


START = "2026-12-03T23:00Z"
END = "2026-12-11T23:00Z"
ENVELOPE = {"start": "2026-12-03T23:00:00+00:00", "end_exclusive": "2050-12-31T23:00:00+00:00"}
DE, LU = "DE00:HCL", "LUV1:HCL"
FIELDS = (*WINDOW_FIELDS, *MARKET_INPUT_FIELDS, *DATED_STORAGE_FIELDS, "initial_mwh", "inflow_mw")
INPUTS = {"control": "2fa2a24d0aebbec511de7989c1f47b38b990f50d3b5ba7945c30c94481717b9d",
          "split": "7b76d5455c6421eee1a87de742e5a929e7b6904db98c178bd0abf22e08fb99d7"}


def _controlled_change(control, candidate):
    """Retain the original column order and reject any unrelated scenario differences."""
    expected = {"charge_limit_mw": {LU: 1100.0}, "discharge_limit_mw": {DE: 6322.84, LU: 1300.0},
                "maximum_energy_mwh": {LU: 5000.0}}
    for field, update in expected.items():
        control["profiles"]["2026"][field].update(update)
    control["storage"][LU]["initial_mwh"] = 2500.0
    control["storage"][DE]["discharge_mw"] = max(
        float(np.max(profile["discharge_limit_mw"][DE])) for profile in control["profiles"].values()
    )
    selector = candidate.pop("weather_scenarios")
    if selector != {str(y): w for y, w in BASE_WEATHER.items()} or control != candidate:
        raise ValueError("Rebuilt case differs beyond the reviewed 2026 hydro split")
    return control


def prepare(case, work):
    scenario = case / "continuous-2026-2050-resumed"
    source = case / "continuous-inputs/scenario.json"
    rebuilt = work / "inputs/scenario.json"
    master = json.loads((scenario / "summary.json").read_bytes())
    summary = json.loads((work / "inputs/coverage.json").read_bytes())
    split = summary["annual_inputs"][0]["closed_loop_split"]
    if (master["scenario_sha256"] != REFERENCE or {k: master[k] for k in ENVELOPE} != ENVELOPE
            or split["archive_sha256"] != ARCHIVE or _sha256(rebuilt) != summary["scenario_sha256"]):
        raise ValueError("Unverified control or rebuilt hydro case")
    config = _controlled_change(json.loads(source.read_bytes()), json.loads(rebuilt.read_bytes()))
    config["storage_minimum_envelope_utc"] = ENVELOPE
    opening_input(source, scenario, work / "control.json")
    with (work / "split.json").open("xb") as file:
        file.write((json.dumps(config, separators=(",", ":"), allow_nan=False) + "\n").encode())


def solve(work, label):
    path = work / (label + ".json")
    directory = work / label
    if directory.exists():
        raise FileExistsError(directory)
    if _sha256(path) != INPUTS[label]:
        raise ValueError(f"Unverified {label} experiment")
    run_chronological_scenario(path, directory, START, END, lookahead_hours=48, compact=True, planning_registry=REGISTRY)
    audit_scenario_archive(directory, path, work / (label + "-audit.json"), planning_registry=REGISTRY)


def _read_week(work, label, reference):
    folder = work / label
    summary = json.loads((folder / "summary.json").read_bytes())
    audit = json.loads((work / f"{label}-audit.json").read_bytes())
    if (summary["lookahead_hours"] != 48 or summary["variants"] or summary["storage_minimum_envelope_utc"] != ENVELOPE
            or pd.Timestamp(summary["start"]) != pd.Timestamp(START) or pd.Timestamp(summary["end_exclusive"]) != pd.Timestamp(END)
            or summary["scenario_sha256"] != INPUTS[label] or audit["configuration_sha256"] != INPUTS[label]
            or _sha256(work / (label + ".json")) != INPUTS[label] or audit["index_sha256"] != _sha256(folder / INDEX_NAME)
            or audit["archive_sha256"] != _sha256(folder / ARCHIVE_NAME)
            or audit["quarters"] != 768 or audit["planning_assignment"] != summary["planning_assignment"]):
        raise ValueError("Unexpected scenario window, planning identity or input")
    calendar = _read_archive_index(folder, summary)
    if calendar.intervals.tolist() != [96] * 8 or calendar.window.tolist() != list(range(1, 9)):
        raise ValueError("Expected eight contiguous daily commitments")
    rows = []
    with ZipFile(folder / ARCHIVE_NAME) as archive, ZipFile(reference / ARCHIVE_NAME) as full:
        for i in range(1, 8):
            batch = _load_archive_window(archive, i, FIELDS, True)
            if label == "control":
                original = _load_archive_window(full, i, FIELDS, True)
                for key in FIELDS:
                    np.testing.assert_allclose(batch[key], original[key], atol=1e-6, rtol=0, equal_nan=False)
            if any(not np.isfinite(v).all() or (k != "initial_mwh" and len(v) != 192) for k, v in batch.items()):
                raise ValueError("Incomplete lookahead or invalid numeric value")
            rows.append(batch)
    return ({k: np.concatenate([r[k][:96] for r in rows]) for k in FIELDS if k != "initial_mwh"},
            {"input_sha256": INPUTS[label], "eight_day_runtime_seconds": round(summary["runtime_seconds"], 3),
             "audit": {k: v for k, v in audit.items() if k.startswith("max_")}}, summary["areas"])


def _results(data, areas, stores, link):
    metrics = {k + "_mwh": round(float(data[k].sum()) / 4, 6) for k in ("unserved", "generation")}
    metrics.update({k.removesuffix("_mw") + "_mwh": round(float(data[k].sum()) / 4, 6) for k in BALANCE_FIELDS})
    for name in (DE, LU):
        idx = stores.index(name)
        metrics[name] = {k + "_mwh": round(float(data[k][:, idx].sum()) / 4, 6)
                         for k in ("charge", "discharge", "spill")}
        metrics[name]["ending_mwh"] = round(float(data["energy"][-1, idx]), 6)
        for k in ("charge_limit_mw", "discharge_limit_mw", "maximum_energy_mwh"):
            metrics[name]["opening_" + k] = round(float(data[k][0, idx]), 6)
    metrics["absolute_de00_luv1_exchange_mwh"] = round(float(abs(data["exchange"][:, link]).sum()) / 4, 6)
    metrics["de00_mean_eur_per_mwh"] = round(float(data["price"][:, areas.index("DE00")].mean()), 6)
    return metrics


def compare(case, work):
    archive = case / "continuous-2026-2050-resumed"
    master = json.loads((archive / "summary.json").read_bytes())
    if (master["scenario_sha256"] != REFERENCE or master["start"] != ENVELOPE["start"]
            or master["end_exclusive"] != ENVELOPE["end_exclusive"] or master["variants"]):
        raise ValueError("Wrong continuous control")
    control, baseline, areas = _read_week(work, "control", archive)
    split, revised, new_areas = _read_week(work, "split", archive)
    if areas != new_areas or areas != master["areas"]:
        raise ValueError("Planning area order changed")
    config = json.loads((work / "control.json").read_bytes())
    stores = list(config["storage"])
    link = list(config["market"]["corridors"]).index("DE00--LUV1")
    for field in (*MARKET_INPUT_FIELDS, "inflow_mw"):
        np.testing.assert_array_equal(control[field], split[field])
    fixed = [i for i, key in enumerate(stores) if key not in (DE, LU)]
    for field in DATED_STORAGE_FIELDS:
        np.testing.assert_array_equal(control[field][:, fixed], split[field][:, fixed])
    baseline.update(_results(control, areas, stores, link))
    revised.update(_results(split, areas, stores, link))
    difference = abs(split["price"] - control["price"])
    report = {"schema_version": 1, "source": json.loads((work / "inputs/coverage.json").read_bytes())[
                  "annual_inputs"][0]["closed_loop_split"],
              "original_scenario_sha256": REFERENCE, "start_utc": START, "end_exclusive_utc": "2026-12-10T23:00Z",
              "envelope_utc": ENVELOPE, "quarters": len(difference), "areas": len(areas),
              "matched_lookahead_hours": 48, "original_arrays_checked": 7 * len(FIELDS),
              "control": baseline, "split": revised,
              "mean_absolute_price_change_eur_per_mwh": round(float(difference.mean()), 8),
              "de00_mean_absolute_price_change_eur_per_mwh": round(float(difference[:, areas.index("DE00")].mean()), 8),
              "max_absolute_price_change_eur_per_mwh": round(float(difference.max()), 8)}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("step", choices=("prepare", "control", "split", "compare"))
    args = parser.parse_args()
    if args.step == "prepare":
        prepare(args.case, args.work)
    elif args.step == "compare":
        report = compare(args.case, args.work)
        with (args.work / "comparison.json").open("x", encoding="utf-8") as file:
            file.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
        print(report["quarters"], "quarters checked")
    else:
        solve(args.work, args.step)
