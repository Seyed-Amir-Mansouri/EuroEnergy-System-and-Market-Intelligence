"""Paired March replay of operational offer limits derived from dated outage restrictions."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.french_nuclear_replay import clear
from euroenergy.history import AS_OBSERVED
from euroenergy.italian_generation_replay import (
    FULL, KEEP, PRODUCTION, REGISTRY, ROOT, evaluate, observations, save_tables, variants,
)
from euroenergy.italian_market import internal_pairs
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE, inputs, verified_archive
from euroenergy.nordic_validation import _panel
from euroenergy.replay_integrity import _metrics
from euroenergy.routing_inventory import verified
from euroenergy.sources import PRICE_ZONES, _sha256
from euroenergy.swiss_restart_replay import read_tables
from euroenergy.zonal_comparison import _price_metrics
from euroenergy.zonal_inputs import read_registry, read_zonal_archive
from euroenergy.zonal_offer_limits import PRIOR, limits
from euroenergy.zonal_replay import FUELS


LIMITS = Path("docs/benchmarks/march-2026-zonal-offer-limits.json")
BASE = Path("docs/benchmarks/march-2026-italian-generation.json")
LIMITS_PIN = "1cd46875a607625615d175d723891d66bc471423b3efe098aac64d60a8c3bc93"
BASE_PIN = "ff1b7f5884ad4287ec00f537b047432dd44cbd5efcd2dcda30e8af3b37569502"
PLAN = {"reference": ("reference", ()), "norway": ("reference", ("NO",)),
        "zonal_peak": ("zonal_peak", ()), "zonal_peak_no": ("zonal_peak", ("NO",)),
        "zonal_peak_it": ("zonal_peak", ("IT",)), "zonal_peak_both": ("zonal_peak", ("NO", "IT")),
        "charging": ("charging", ()), "charging_both": ("charging", ("NO", "IT"))}


def read_profiles(folder):
    benchmark = verified(LIMITS, LIMITS_PIN)
    path = folder/"restrictions.csv"
    if (json.loads((folder/"profiles.json").read_bytes()) != benchmark
            or _sha256(path) != benchmark["profiles_sha256"]):
        raise ValueError("Unverified restriction profiles")
    frame = pd.read_csv(path, index_col="utc_start", parse_dates=["utc_start"], float_precision="round_trip")
    if (not frame.index.equals(FULL) or frame.columns.has_duplicates or not np.isfinite(frame).all().all()
            or frame.min().min() < 0):
        raise ValueError("Incomplete outage evidence")
    return frame


def actuals(reference, data, italian):
    registry = data/"norway-market-march-2026.json"
    folder = data/"raw/entsoe/norway-20260316-20260330"
    measured, _, receipt = read_zonal_archive(registry, folder, FULL)
    expected = json.loads((reference/"joint/summary.json").read_bytes())["zonal_reconstruction"]
    if any(v != expected[k] for k, v in receipt.items()):
        raise ValueError("Different Norwegian observations")
    values = {z+"/"+k: table[k] for z, table in measured.items() for k in table if k in FUELS}
    values.update({z+"/"+PRODUCTION[k]: italian[z, k] for z, k in italian if k in PRODUCTION})
    pairs = [(a, b) for a, b in receipt["registry"]["borders"] if a in measured and b in measured]
    if len(pairs) != 6 or set(measured) != set(PRICE_ZONES["NO"]):
        raise ValueError("Expected five Norwegian zones and six domestic borders")
    return pd.DataFrame(values, index=FULL), pairs


def corrections(profiles, measured, model):
    _, offers, original, *_ = model
    changes = {"NO": {}, "IT": {}}
    excluded, detail = {}, {}
    for key in profiles:
        zone, psr = key.split("/")
        country = zone[:2]
        if country not in changes:
            excluded[key] = "outside Norway and Italy"
            continue
        fuel = (PRODUCTION if country == "IT" else FUELS)[psr]
        offer = key if country == "NO" else zone+"/"+fuel
        if fuel in AS_OBSERVED:
            excluded[key] = "conditional production"
        elif offer not in original or offer not in measured:
            excluded[key] = "no matching production or offer"
        elif measured.loc[PRIOR, offer].isna().any() or measured.loc[PRIOR, offer].max() <= 0.:
            excluded[key] = "incomplete or zero calibration"
        else:
            corrected, evidence = limits(measured.loc[PRIOR, offer], profiles[key])
            if (offers.at[offer, "fuel"] != fuel or offers.at[offer, "area"] != zone
                    or offers.at[offer, "country"] != country or offer in changes[country]
                    or not np.allclose(original[offer], evidence["prior_peak_with_margin_mw"], rtol=0, atol=1e-6)):
                raise ValueError("Outage correction requires the same geography and prior zonal peak method")
            changes[country][offer] = corrected
            detail[key] = dict(evidence, offer=offer)
    return changes, {"applied": detail, "excluded": excluded}


def adjust(variant, regions, changes, baseline):
    demand, offers, available, borders, lower, upper = variant
    revised = available.copy()
    for country in regions:
        if not changes[country]:
            raise ValueError("Empty restriction sensitivity")
        for key, values in changes[country].items():
            if not available[key].equals(baseline[key]) or not values.index.equals(available.index):
                raise ValueError("Different control or time coverage for an affected offer")
            revised[key] = values
    return demand, offers, revised, borders, lower, upper


def score_profile(model, solution, measured, changes):
    results = {}
    for country, corrections_by_offer in changes.items():
        keys = sorted(corrections_by_offer)
        observed = measured.loc[CLOCK, keys]
        if not np.isfinite(observed).all().all():
            raise ValueError("Missing validation output on affected offers")
        excess = (observed-model[2][keys]).clip(lower=0.)
        results[country] = {"dispatch": _metrics(solution["dispatch"], observed, KEEP),
                            "above_ceiling_mwh": float(excess.to_numpy().sum()/4),
                            "above_ceiling_cells": int((excess > 1e-6).to_numpy().sum()),
                            "above_ceiling_mwh_by_offer": (excess.sum()/4).to_dict()}
    return results


def run(folder, output, data=Path("data"), reference=REFERENCE):
    baseline = verified(BASE, BASE_PIN)
    if _sha256(reference/"comparison.json") != baseline["march_comparison_sha256"]:
        raise ValueError("Changed European benchmark")
    generation, load = observations(ROOT)
    markets = variants(inputs(reference), generation, load)
    measured, pairs = actuals(reference, data, generation)
    changes, evidence = corrections(read_profiles(folder), measured, markets["zonal_peak"])
    models = {k: adjust(markets[base], regions, changes, markets["zonal_peak"][2])
              for k, (base, regions) in PLAN.items()}
    report = {"schema_version": 1, "purpose": "historical_development_only", "forecast_eligible": False,
              "quarters": len(CLOCK), "reference_sha256": BASE_PIN, "restriction_sha256": LIMITS_PIN,
              "corrections": evidence, "cases": {}}
    output.mkdir(parents=True, exist_ok=False)
    for name, model in models.items():
        print(f"Clearing {name}", flush=True)
        solution, elapsed = clear(model, model[2])
        hashes = save_tables(output/name, solution)
        if name in baseline["cases"] and hashes != baseline["cases"][name]["files"]:
            raise ValueError("Reference market failed to reproduce")
        report["cases"][name] = {"files": hashes, "solve_seconds": elapsed}
    panel = _panel(verified_archive(reference, data), reference, json.loads((reference/"comparison.json").read_bytes()))
    zones = list(PRICE_ZONES["NO"])
    italian_pairs = internal_pairs(read_registry(REGISTRY)[0])
    for name, model in models.items():
        entry = report["cases"][name]
        solution = read_tables(output/name, entry["files"])
        metrics = evaluate(solution, model, panel, generation, italian_pairs)
        if name in baseline["cases"] and any(baseline["cases"][name][k] != v for k, v in metrics.items()):
            raise ValueError("Reference metrics changed")
        simulated = solution["balance"].pivot(index="utc_start", columns="area", values="simulated_price_eur_per_mwh")
        norwegian = _price_metrics(panel[0][zones], simulated[zones], pairs, KEEP)
        entry.update(metrics, norway=norwegian, affected_offers=score_profile(model, solution, measured, changes))
    (output/"scores.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
