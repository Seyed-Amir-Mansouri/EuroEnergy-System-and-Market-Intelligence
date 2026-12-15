"""Rebuild paired European dispatch and regional grid errors from captured sources and frozen exports."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.european_evidence import CASES, MEASURES, SAMPLES
from euroenergy.history import AS_OBSERVED, _load_exchanges
from euroenergy.physical_registry import MARCH
from euroenergy.planning_window_audit import ORIGINAL
from euroenergy.replay_archive import verify_replay_sources
from euroenergy.replay_integrity import _check_dispatch, _observations
from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256, market_folder
from scripts.run_independent_meters import _design, _meters


BENCHMARKS = Path("docs/benchmarks")
MARKET_SHA = "721b78c624100ae9fdefc4778c0dc2f8c24521cc82ffceb9f4570b1a568141c6"
GRID_SHA = "f63ada02394762fddadb13c4c4bad803fa69fef127aafa102d9f4094a72520ae"
LABELS = ("national", "joint")


def paired(observed, models, keys, keep):
    """Align both estimates to the same observation mask. Missing values never become zero."""
    if (len(models) != 2 or not observed.index.equals(keep.index) or observed.index.has_duplicates
            or not observed.columns.is_unique or len(keys) != observed.shape[1] or keep.dtype != bool
            or any(not model.index.equals(observed.index) or not model.columns.equals(observed.columns)
                   for model in models)):
        raise ValueError("Mismatched paired observations")
    actual = observed.loc[keep].to_numpy(dtype=float)
    residual = np.stack([model.loc[keep].to_numpy(dtype=float)-actual for model in models])
    valid = ~np.isnan(actual)
    if not valid.any() or not np.isfinite(residual[:, valid]).all():
        raise ValueError("Missing or non-finite matched values")
    parts = {}
    for key in sorted(set(keys)):
        cols = np.asarray(keys) == key
        sample = residual[:, :, cols][:, valid[:, cols]]
        if sample.shape[1]:
            parts[key] = dict(count=sample.shape[1], **{name: dict(
                mae_mw=float(np.abs(values).mean()), bias_mw=float(values.mean()))
                for name, values in zip(LABELS, sample, strict=True)})
    return parts


def pool(rows):
    n = sum(row["count"] for row in rows)
    if not n or any(row["count"] <= 0 for row in rows):
        raise ValueError("No matching observations to pool")
    result = {"count": n}
    for model in LABELS:
        result[model] = {field: sum(row["count"]*row[model][field] for row in rows)/n
                         for field in ("mae_mw", "bias_mw")}
    result["mae_change_mw"] = result["joint"]["mae_mw"]-result["national"]["mae_mw"]
    return result


def group(parts):
    labels = sorted(set().union(*parts))
    return {key: pool([row[key] for row in parts if key in row]) for key in labels}


def reconcile(result, references):
    for model, record in zip(LABELS, references, strict=True):
        if (result["count"] != record["count"] or any(
                not np.isclose(result[model][k+"_mw"], record.get(k+"_mw", record.get(k)), atol=1e-7, rtol=0)
                for k in ("mae", "bias"))):
            raise ValueError("Rebuilt dispatch or meter scores differ from the frozen study")


def dispatch(root, folder, report, times, clean):
    panel = report["dispatch_panel"]
    fuels = pd.MultiIndex.from_tuples(list(map(tuple, panel["country_fuels"])))
    links = pd.MultiIndex.from_tuples(list(map(tuple, panel["commercial_corridors"])))
    if len(links) != 27 or sorted(AS_OBSERVED) != panel["excluded_realised_proxy_fuels"]:
        raise ValueError("Unexpected commercial or generation comparison")
    generation, transfer, observations = [], [], []
    for case in CASES:
        path = folder/case
        record = report["results"][case]
        for name in ("summary.json", "coverage.csv", "base_sources.json", "zonal_clearing.csv",
                     "generation_dispatch.csv", "border_exchanges.csv"):
            if _sha256(path/name) != record["sha256"][name]:
                raise ValueError(f"Different {case} dispatch file {name}")
        summary = json.loads((path/"summary.json").read_bytes())
        energy, gen, sent, received = _check_dispatch(path, summary, times)
        if any(not np.isclose(v, record["energy_balance"][k], atol=1e-6, rtol=0) for k, v in energy.items()):
            raise ValueError("Changed physical balance or coverage")
        generation.append(gen.loc[:, fuels])
        transfer.append(sent.loc[:, links])
        observations.append(received.loc[:, links])
    start, end = [pd.Timestamp(summary[k]).strftime("%Y-%m-%dT%H:%MZ")
                  for k in ("calibration_start", "input_archive_end_exclusive")]
    archive = market_folder(root, start, end)
    inventory = verify_replay_sources(root, start, end, separate_prices="frozen_plan" in report)
    if (inventory != json.loads((path/"base_sources.json").read_bytes())
            or inventory["manifest_sha256"] != summary["market_input_manifest_sha256"]):
        raise ValueError("Changed source inventory")
    coverage = pd.read_csv(path/"coverage.csv")
    countries = coverage.loc[coverage.market_status.eq("modelled"), "country"]
    actual = _observations(archive, set(fuels.get_level_values(0)), times).loc[:, fuels]
    raw = _load_exchanges(archive, times, countries)
    trade = pd.DataFrame({p: raw["--".join(p)] for p in links}, index=times)
    if any(not np.allclose(t, trade, equal_nan=True, atol=1e-6, rtol=0) for t in observations):
        raise ValueError("Reported exchanges differ from source series")
    parts = {}
    for sample, keep in zip(SAMPLES, (pd.Series(True, index=times), clean), strict=True):
        produced = paired(actual, generation, list(fuels.get_level_values(1)), keep)
        free = paired(trade, transfer, ["--".join(p) for p in links], keep)
        non_proxy = {k: v for k, v in produced.items() if k not in AS_OBSERVED}
        parts[sample] = dict(zip(MEASURES[2:], (produced, non_proxy, free), strict=True))
        for key, fields in parts[sample].items():
            reconcile(pool(fields.values()), [report["results"][case][sample][key] for case in CASES])
    return parts, inventory["manifest_sha256"]


def meters(root, folder, window, comparison, frozen, times, clean):
    design = _design()
    result = {k: {} for k in SAMPLES}
    if frozen["comparison_sha256"] != _sha256(folder/"comparison.json"):
        raise ValueError("Unmatched physical and market studies")
    for country, settings in design["meters"].items():
        path = folder/"meters"/country
        record = frozen["meters"][country]
        if (_sha256(path/"report.json") != record["report_sha256"]
                or _sha256(path/"traces.csv") != record["traces_sha256"]):
            raise ValueError("Different regional grid archive")
        pairs = (list(map(tuple, settings["pairs"])) if country != "IT" else
                 [tuple(p) for p in comparison["domestic_spreads"] if p[0].startswith("IT-")])
        observed, evidence = _meters(root, root/"raw/nordic-independent"/window, country, pairs, times)
        if evidence != record["meter_evidence"] or observed.isna().any().any():
            raise ValueError("Missing or different source measurements")
        traces = pd.read_csv(path/"traces.csv", parse_dates=["utc_start"]).set_index(
            ["case", "utc_start"], verify_integrity=True)
        if set(traces.index.get_level_values(0)) != set(record["runs"]):
            raise ValueError("Unmatched regional cases")
        valid = clean.copy()
        for case in record["runs"]:
            run = traces.loc[case]
            if not run.index.equals(times) or not np.isfinite(run.to_numpy()).all():
                raise ValueError("Incomplete physical grid series")
            valid &= run[["artificial_mw", "unserved_mw"]].max(axis=1).le(1e-5)
        if valid.sum() != record["common_clean_quarters"]:
            raise ValueError("Unexpected grid diagnostics")
        if country == "DK":
            valid = valid.resample("h").sum().eq(4)
            measured = observed.rename(columns=lambda s: "DK1--DK2-"+s.removesuffix("_mw"))
            models = [pd.DataFrame({k: traces.loc[case]["DK1--DK2"].resample("h").mean()
                                    for k in measured}) for case in CASES]
        else:
            labels = ["--".join(p) for p in pairs]
            measured = observed.loc[:, pairs].set_axis(labels, axis=1)
            models = [traces.loc[case][labels] for case in CASES]
        for sample, keep in zip(SAMPLES, (pd.Series(True, index=valid.index), valid), strict=True):
            scores = paired(measured, models, list(measured.columns), keep)
            if set(scores) != set(record["scores_mw"]):
                raise ValueError("Different signed grid cuts")
            for key, row in scores.items():
                reference = record["scores_mw"][key]["runs"]
                reconcile(row, [reference[case][sample] for case in CASES])
            result[sample][country] = scores
    return result


def combined(markets):
    totals = {}
    for sample in SAMPLES:
        totals[sample] = {}
        for metric in MEASURES[2:]:
            grouped = group([row[sample][metric] for row in markets])
            totals[sample][metric] = dict(pool(grouped.values()), by_group=grouped)
    return totals


def run(root, base):
    market = verified(BENCHMARKS/"european-evidence-2026.json", MARKET_SHA)
    grid = verified(BENCHMARKS/"independent-replay-2026.json", GRID_SHA)
    grid_windows = grid["independent_windows"]
    if set(grid_windows) != set(_design()["windows"]):
        raise ValueError("Different meter weeks")
    markets, physical, sources = {}, {}, {}
    for window, (location, fingerprint) in {"march": ("market-geography/audited-march-2026", MARCH), **ORIGINAL}.items():
        print(window, flush=True)
        folder = base/location if window == "march" else base/location/window
        path = folder/"comparison.json"
        if window == "march" and _sha256(path) != fingerprint:
            raise ValueError("Different development comparison")
        comparison = json.loads(path.read_bytes()) if window == "march" else verified(path, fingerprint)
        reference = market["windows"][window]
        times = pd.date_range(comparison["start"], comparison["end_exclusive"], freq="15min", inclusive="left")
        clean = pd.Series(~times.isin(pd.to_datetime(comparison["diagnostic_union_utc"], utc=True)), index=times)
        if (len(times) != 672 or clean.sum() != reference["common_quarters"]
                or reference["comparison_sha256"] != fingerprint):
            raise ValueError("Different weekly sample")
        parts, manifest = dispatch(root, folder, comparison, times, clean)
        markets[window] = parts
        sources[window] = dict(manifest_sha256=manifest, comparison_sha256=fingerprint,
                               start=comparison["start"], end_exclusive=comparison["end_exclusive"])
        if window in grid_windows:
            physical[window] = meters(root, folder, window, comparison, grid_windows[window], times, clean)
    independent = combined([markets[k] for k in ORIGINAL])
    for sample in SAMPLES:
        for name, rebuilt in independent[sample].items():
            expected = market["independent"][sample][name]
            if (rebuilt["count"] != expected["count"] or any(
                    abs(rebuilt[key]["mae_mw"]-expected[key]) > 1e-7 for key in LABELS)):
                raise ValueError("Pooled errors differ from reviewed European results")
    scores = {}
    for sample in SAMPLES:
        scores[sample] = {}
        for country, settings in _design()["meters"].items():
            pairs = group([r[sample][country] for r in physical.values()])
            scores[sample][country] = dict(native_minutes=settings["native_minutes"], by_cut=pairs)
            if country != "DK":
                scores[sample][country]["all_cuts"] = pool(pairs.values())
    return dict(schema_version=1, purpose="historical_reconstruction", forecast_eligible=False,
                market_evidence_sha256=MARKET_SHA, meter_evidence_sha256=GRID_SHA, sources=sources,
                generation_group="fuel", free_exchange_group="origin--destination", bias="model minus observation",
                physical_weeks=list(physical), market_weeks=list(ORIGINAL), development=combined([markets["march"]]),
                independent=independent, physical_meters=scores)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--base", type=Path, default=Path("outputs/data-foundation"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.root, args.base)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(result, out, sort_keys=True, indent=2, allow_nan=False)
        out.write("\n")
