"""Evaluate the frozen European reconstructions against separate physical measurements."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import terna
from euroenergy.grid_zones import load_grid_with_country_assignments
from euroenergy.independent_panel import PLAN, load_panel
from euroenergy.italian_market import internal_pairs
from euroenergy.italian_replay import italian_grid
from euroenergy.italian_validation import _flow_run, _model_exchanges, _paths, solve_cuts
from euroenergy.settlement_replay import great_belt_observations
from euroenergy.sources import GRID_FILES, _sha256
from euroenergy.svk_meter import read_svk_meters
from euroenergy.validation_plan import PLAN_SHA256, check_cases, read_plan
from euroenergy.zonal_comparison import _scores
from euroenergy.zonal_flow import _meter_and_schedule, _regional_inputs, regional_market_grid
from euroenergy.zonal_inputs import STEP, read_registry
from euroenergy.zonal_replay import _assign_grid


METER_PLAN = Path("data/independent-meter-2026.json")
METER_SHA = "099a059e024493a7739abd5c069590f005032eb58f03b8bad37aeb94ba7ecb86"


def _design():
    raw = METER_PLAN.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != METER_SHA:
        raise ValueError("Meter settings differ from the frozen design")
    return json.loads(raw)


def _models(directory, plan, window):
    comparison = json.loads((directory / "comparison.json").read_bytes())
    folders = [directory / case for case in (plan["reference"], *[c for c in plan["cases"] if c != plan["reference"]])]
    summaries = []
    for folder in folders:
        hashes = comparison["results"][folder.name]["sha256"]
        for file in ("summary.json", "border_exchanges.csv", "zonal_clearing.csv", "generation_dispatch.csv"):
            if _sha256(folder / file) != hashes[file]:
                raise ValueError(f"{folder.name} {file} changed after comparison")
        summaries.append(json.loads((folder / "summary.json").read_bytes()))
    if (comparison["frozen_plan"]["sha256"] != PLAN_SHA256 or comparison["frozen_plan"]["window"] != window
            or check_cases(plan, folders, summaries) != window):
        raise ValueError("Market comparison differs from the frozen design")
    return dict(zip((f.name for f in folders), summaries, strict=True)), comparison


def _meters(root, nordic, country, pairs, times):
    if country == "IT":
        labels = {a[3:] + " -> " + b[3:]: (a, b) for a, b in pairs}
        frame, source = terna._monthly_data(root / "raw/terna", "PhysInternalFlow", times)
        meters = terna._quarters(frame, "Flow", "Physical Internal Flow", labels, times).rename(columns=labels)
    elif country == "NO":
        folder = nordic / "no-meters"
        if (nordic / "no-meters-retry-1").is_dir():
            folder = nordic / "no-meters-retry-1"
        measured, _ = _meter_and_schedule(folder, *pairs[0], times)
        meters = pd.DataFrame({pairs[0]: measured})
        source = {"receipt_sha256": _sha256(folder / "source-receipt.json"), "capture": folder.name}
    elif country == "SE":
        folder = nordic / "se-meters"
        values = read_svk_meters(folder, times)
        meters = pd.DataFrame({pair: values["--".join(pair)] for pair in pairs})
        source = {"receipt_sha256": _sha256(folder / "source-receipt.json")}
    else:
        meters, source = great_belt_observations(nordic / "energinet", times)
    return meters, source


def _score(meters, models, clean, hourly):
    times = clean.index
    if hourly:
        clean = clean.resample("h").sum().eq(4)
    if not clean.index.equals(meters.index) or meters.columns.has_duplicates:
        raise ValueError("Different native meter clock or duplicate cuts")
    result = {}
    for key in meters:
        observed = meters[key]
        valid = observed.notna()
        label = "DK1--DK2-" + key.removesuffix("_mw") if hourly else "--".join(key)
        item = {"missing_utc": [t.isoformat() for t in meters.index[~valid]], "runs": {}}
        for name, flows in models.items():
            if not flows.index.equals(times) or not np.isfinite(flows.to_numpy()).all():
                raise ValueError("Incomplete regional trace")
            predicted = flows.iloc[:, 0].resample("h").mean() if hourly else flows[key]
            item["runs"][name] = {
                k: _scores(observed.loc[mask], predicted.loc[mask]) if mask.any() else None
                for k, mask in (("all", valid), ("common_without_diagnostics", valid & clean))
            }
        result[label] = item
    return result


def run(root, output, window, country):
    design = _design()
    plan = read_plan(PLAN)
    if window not in design["windows"] or design["replay_plan_sha256"] != PLAN_SHA256:
        raise ValueError("Unexpected validation period or replay design")
    directory = output / window
    destination = directory / "meters" / country
    if destination.exists():
        raise FileExistsError(destination)
    summaries, comparison = _models(directory, plan, window)
    w = plan["windows"][window]
    first, start, end = [pd.Timestamp(w[k]) for k in ("calibration_start", "start", "end_exclusive")]
    times = pd.date_range(start, end, freq=STEP, inclusive="left")
    clean = ~times.isin(pd.to_datetime(comparison["diagnostic_union_utc"], utc=True))
    clean = pd.Series(clean, index=times)
    geography = root / "local/independent-2026"
    g, grid_dir = geography / window, root / "grid"
    spec, registry_hash = read_registry(g / f"{country}.json")
    grid, correction = load_grid_with_country_assignments(grid_dir, geography / "country-assignments.csv", first, end)
    italian = country == "IT"
    zonal, evidence = (italian_grid if italian else _assign_grid)(grid, grid_dir, g / f"{country}-grid", spec, start, end)
    config = design["meters"][country]
    pairs = ([tuple(pair) for pair in plan["internal_spreads"] if pair[0].startswith("IT-")]
             if italian else list(map(tuple, config["pairs"])))
    if italian:
        if pairs != internal_pairs(spec):
            raise ValueError("Different Italian cut inventory")
        bounds, limits = load_panel(root, pd.date_range(first, end, freq=STEP, inclusive="left"), start).limits(times, spec)
    checks, modeled, diagnostics = {}, {}, {}
    for case in design["cases"]:
        folder = directory / case
        summary = summaries[case]
        splits = [summary["zonal_reconstruction"]] if "zonal_reconstruction" in summary else []
        splits += summary.get("additional_zonal_reconstructions", [])
        local = next((s for s in splits if s["registry"]["country"] == country), None)
        if (summary["bus_country_assignments"] != correction or
                (local and (local["grid"] != evidence or local["registry_sha256"] != registry_hash
                            or (italian and local["limits"] != limits)))):
            raise ValueError("Grid or market evidence changed after clearing")
        print(window, country, case, flush=True)
        if italian:
            schedules, _ = _model_exchanges(folder, times, pairs, bounds, bool(local))
            modeled[case], diagnostics[case], checks[case] = _flow_run(folder, zonal, pairs, times, bool(local))
            if local:
                key = case + "-scheduled-dc"
                modeled[key], diagnostics[key], checks[key] = _flow_run(folder, zonal, pairs, times, True, hvdc=schedules)
        else:
            market_grid = regional_market_grid(grid, zonal, local, splits)
            inputs = _regional_inputs(folder, market_grid, country, spec["zones"] if local else [country],
                                      times, preserve_net=True)
            modeled[case], diagnostics[case], checks[case] = solve_cuts(*inputs, _paths(zonal, pairs), times)
    for diag in diagnostics.values():
        clean &= diag[["artificial_mw", "unserved_mw"]].max(axis=1).le(1e-5)
    # No measured flow enters the solve. Use the same observed intervals and
    # union of diagnostics across all cases, including scheduled DC runs.
    meters, source = _meters(root, root / "raw/nordic-independent" / window, country, pairs, times)
    scores = _score(meters, modeled, clean, country == "DK")
    traces = pd.concat({key: pd.concat([frame.set_axis(["--".join(p) for p in frame], axis=1),
                                       diagnostics[key]], axis=1) for key, frame in modeled.items()})
    traces.index.names = ["case", "utc_start"]
    destination.mkdir(parents=True)
    traces.to_csv(destination / "traces.csv")
    report = {
        "schema_version": 1, "window": window, "country": country, "plan_sha256": METER_SHA,
        "comparison_sha256": _sha256(directory / "comparison.json"), "registry_sha256": registry_hash,
        "grid_sha256": {name: _sha256(grid_dir / name) for name in GRID_FILES},
        "traces_sha256": _sha256(destination / "traces.csv"),
        "start": start.isoformat(), "end_exclusive": end.isoformat(), "quarters": len(times),
        "common_clean_quarters": int(clean.sum()), "source": config["source"], "meter_evidence": source,
        "native_minutes": config["native_minutes"], "runs": checks, "scores_mw": scores,
    }
    with (destination / "report.json").open("x", encoding="utf-8") as file:
        file.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, default=Path("outputs/data-foundation/independent-2026"))
    parser.add_argument("--window", choices=("july", "november"), required=True)
    parser.add_argument("--country", choices=("DK", "SE", "NO", "IT"), required=True)
    args = parser.parse_args()
    run(args.root, args.output, args.window, args.country)
    print(f"{args.window} {args.country} verified")
