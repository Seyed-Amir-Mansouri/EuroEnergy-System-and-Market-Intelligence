"""Decompose the frozen historical price errors. This command never loads a fresh trial."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.clearing import VALUE_OF_LOST_LOAD
from euroenergy.european_evidence import CASES, SAMPLES
from euroenergy.planning_window_audit import ORIGINAL
from euroenergy.routing_inventory import verified
from euroenergy.scorecard import OBSERVED
from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.register_validation import design
from scripts.validation_controls import development_window
from scripts.verify_foundation import BENCH, require


SIMULATED = "simulated_price_eur_per_mwh"


def metrics(actual, model):
    require(actual.shape == model.shape and actual.size > 0 and np.isfinite(actual).all()
            and np.isfinite(model).all(), "Incomplete paired prices")
    residual = model-actual
    return dict(count=int(actual.size), mae=float(np.abs(residual).mean()), bias=float(residual.mean()))


def price_errors(actual, model):
    summary = metrics(actual, model)
    total = np.abs(model-actual).sum()
    groups = {}
    for key, observed, predicted in (("negative", actual < 0, model < 0),
                                     ("above_160", actual > 160, model > 160)):
        part = metrics(actual[observed], model[observed]) if observed.any() else None
        contribution = np.abs(model[observed]-actual[observed]).sum()
        groups[key] = dict(observed=int(observed.sum()), predicted=int(predicted.sum()),
                           hits=int((observed & predicted).sum()), misses=int((observed & ~predicted).sum()),
                           false_alarms=int((~observed & predicted).sum()), conditional=part,
                           absolute_error_share=float(contribution/total) if total else None)
    # A shortage penalty can propagate across a coupled market. It does not imply
    # unserved energy in every high-priced area or a correctly sized price spike.
    penalty = np.isclose(model, VALUE_OF_LOST_LOAD, atol=1e-8, rtol=0)
    groups["above_160"]["at_shortage_penalty"] = int(penalty.sum())
    groups["above_160"]["hits_below_penalty"] = int(
        ((actual > 160) & (model > 160) & (model < VALUE_OF_LOST_LOAD) & ~penalty).sum())
    middle = (actual >= 0) & (actual <= 160)
    groups["zero_to_160_inclusive"] = metrics(actual[middle], model[middle]) if middle.any() else None
    return dict(**summary, **groups)


def panel(path, expected, zones, clock):
    file = path/"price_comparison.csv"
    require(_sha256(file) == expected, "Changed price export")
    frame = pd.read_csv(file, parse_dates=["utc_start"])
    rows = frame[frame.observed_zone.isin(zones)].set_index(["utc_start", "observed_zone"], verify_integrity=True)
    desired = pd.MultiIndex.from_product([clock, zones])
    require(len(rows) == len(desired) and desired.isin(rows.index).all() and rows.native_minutes.eq(15).all()
            and rows.diagnostic_interval.dtype == bool, "Invalid native comparison panel")
    data = rows.reindex(desired)
    actual, modeled, flags = [data[k].to_numpy().reshape(len(clock), len(zones))
                              for k in (OBSERVED, SIMULATED, "diagnostic_interval")]
    require((flags == flags[:, :1]).all(), "Inconsistent diagnostic timestamps")
    return actual, modeled, flags[:, 0]


def describe(zones, pairs, actual, model):
    left, right = zip(*[(zones.index(a), zones.index(b)) for a, b in pairs], strict=True)
    observed = actual[:, left]-actual[:, right]
    simulated = model[:, left]-model[:, right]
    return dict(prices=price_errors(actual, model), spreads=metrics(observed, simulated),
                by_zone={zone: price_errors(actual[:, i], model[:, i]) for i, zone in enumerate(zones)},
                by_border={"--".join(pair): metrics(observed[:, i], simulated[:, i])
                           for i, pair in enumerate(pairs)})


def run(base):
    spec = design()
    pinned = verified(BENCH/"validation-baseline-v1.json", spec["baseline_sha256"])
    require(set(pinned["regression_weeks"]) == set(ORIGINAL), "Changed regression sample")
    folders = {"march": base/"market-geography/audited-march-2026",
               **{k: base/path/k for k, (path, _) in ORIGINAL.items()}}
    rows, windows = {}, {}
    labels = None
    for name, folder in folders.items():
        w = pinned["windows"][name]
        start, stop = development_window(w["start"], w["end_exclusive"], spec)
        clock = pd.date_range(start, stop, freq="15min", inclusive="left")
        path = folder/"comparison.json"
        if name == "march":
            require(_sha256(path) == w["comparison_sha256"], "Changed original March report")
            source = json.loads(path.read_bytes())
        else:
            source = verified(path, w["comparison_sha256"])
        zones, pairs = source["observed_zones"], source["domestic_spreads"]
        if labels is None:
            labels = zones, pairs
        require(labels == (zones, pairs) and len(zones) == 38 and len(pairs) == 17 and len(clock) == 672,
                "Unexpected time or geography")
        # Freeze the original union, including the third sensitivity model's flags.
        excluded = pd.to_datetime(source["diagnostic_union_utc"], utc=True)
        clean = ~clock.isin(excluded)
        require(int((~clean).sum()) == w["diagnostic_quarters"], "Changed diagnostic union")
        windows[name] = {}
        matched = None
        for case in CASES:
            original = source["results"][case]
            actual, model, diagnostic = panel(folder/case, original["sha256"]["price_comparison.csv"], zones, clock)
            require((matched is None or np.array_equal(matched, actual)) and not (diagnostic & clean).any(),
                    "Different labels or exclusions")
            matched = actual
            rows[name, case] = (actual, model, clean)
            windows[name][case] = {}
            for sample, keep in zip(SAMPLES, (np.ones_like(clean), clean), strict=True):
                result = describe(zones, pairs, actual[keep], model[keep])
                for key, field in (("prices", "price_eur_per_mwh"), ("spreads", "spread_eur_per_mwh")):
                    reference = original[sample][field]
                    require(all(abs(reference[m]-v) < 1e-8 for m, v in result[key].items()
                                if m in ("mae", "bias", "count")), "Weekly metrics differ from frozen study")
                windows[name][case][sample] = result
    pooled = {}
    for case in CASES:
        actual, model, clean = [np.concatenate(v) for v in zip(*(rows[k, case] for k in ORIGINAL), strict=True)]
        pooled[case] = {}
        for sample, keep in zip(SAMPLES, (np.ones_like(clean), clean), strict=True):
            result = describe(zones, pairs, actual[keep], model[keep])
            for key, field in (("prices", "price_eur_per_mwh"), ("spreads", "spread_eur_per_mwh")):
                ref = pinned["regression"][sample][field]
                require(result[key]["count"] == ref["count"] and
                        abs(result[key]["mae"]-ref[case.removesuffix("-eur")]) < 1e-8, "Changed pooled scores")
            pooled[case][sample] = result
    return dict(schema_version=1, use="historical_diagnostics_only", baseline_sha256=spec["baseline_sha256"],
                shortage_penalty_eur_per_mwh=VALUE_OF_LOST_LOAD,
                price_unit="EUR/MWh", bias="model minus observation", spread="first zone minus second",
                weeks=windows, regression=pooled)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=Path("outputs/data-foundation"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.base)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    write(args.output, result)
    for name, row in result["regression"].items():
        print(name, row["all"]["prices"])
