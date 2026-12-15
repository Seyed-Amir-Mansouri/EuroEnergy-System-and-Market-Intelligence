"""Clear seven Italian input cases on the same March European development market."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.french_nuclear_replay import PROOF, TABLES, audit, clear, score
from euroenergy.history import AS_OBSERVED
from euroenergy.italian_generation import CHARGE, CLOCK as FULL, PRODUCTION, ZONES, read
from euroenergy.italian_generation_inventory import coverage
from euroenergy.italian_generation_sources import REGISTRY, ROOT
from euroenergy.italian_market import internal_pairs
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE, inputs, verified_archive
from euroenergy.nordic_validation import _control, _panel
from euroenergy.replay_integrity import _metrics
from euroenergy.routing_inventory import verified
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256
from euroenergy.swiss_restart_replay import read_tables
from euroenergy.zonal_comparison import _price_metrics
from euroenergy.zonal_inputs import read_registry


INVENTORY = Path("docs/benchmarks/source-inventory-italian-generation-2026.json")
INVENTORY_SHA = "0d843f7fa3ea9609d5fc1e5d1a0d2a3f3a28b8b1a9c15c078d4808ccff1e3ca2"
CASES = ("reference", "load", "variable", "geography", "combined", "zonal_peak", "charging")
STUDY = FULL[672:]
KEEP = pd.Series(True, index=CLOCK)
TOL = 1e-6


def observations(root):
    expected = verified(INVENTORY, INVENTORY_SHA)["extension"]
    generation, native, load, evidence = read(root)
    if (not STUDY.equals(CLOCK) or any(expected[k] != v for k, v in evidence.items())
            or digest(coverage(root, generation, native, load, evidence)) != expected["additional_records_sha256"]):
        raise ValueError("Different Italian generation or load archive")
    return generation, load


def allocate(code, actual, reference, *, independent_peaks=False, full=FULL):
    """Use a prior week for dispatchable peaks. Keep realized variable series conditional."""
    study = full[672:]
    if (len(full) != 1344 or not full.equals(pd.date_range(full[0], periods=1344, freq="15min", tz="UTC"))
            or not actual.index.equals(full) or not reference.index.equals(study)
            or not set(actual).issubset(reference) or actual.columns.has_duplicates or reference.columns.has_duplicates):
        raise ValueError("Unexpected calibration window or offer inventory")
    if PRODUCTION[code] in AS_OBSERVED:
        if independent_peaks:
            raise ValueError("Realized production cannot be used as dispatchable capacity")
        values = actual.loc[study]
        if values.isna().any().any():
            raise ValueError("Missing conditional production")
        result = values.reindex(columns=reference.columns, fill_value=0.)
    else:
        prior = actual.loc[full[:672]]
        if prior.isna().any().any():
            raise ValueError("Missing calibration data for dispatchable generation")
        peaks = prior.max().reindex(reference.columns, fill_value=0.)
        if peaks.sum() <= 0 or not np.isfinite(peaks).all() or peaks.min() < 0:
            raise ValueError("No valid preceding-week generation for this technology")
        if independent_peaks:
            result = pd.DataFrame(np.tile(1.1*peaks, (len(study), 1)), index=study, columns=reference.columns)
        else:
            result = pd.DataFrame(np.outer(reference.sum(axis=1), peaks/peaks.sum()),
                                  index=study, columns=reference.columns)
    if (not np.isfinite(result).all().all() or result.min().min() < 0 or
            not independent_peaks and not np.allclose(result.sum(axis=1), reference.sum(axis=1), rtol=0, atol=TOL)):
        raise ValueError("Invalid Italian availability or changed national series")
    return result


def variants(market, generation, load, *, validation_clock=None):
    demand, offers, available, borders, lower, upper = market
    zones = list(ZONES)
    full = FULL if validation_clock is None else validation_clock
    clock = full[672:]
    codes = set(generation.columns.get_level_values(1))
    expected = {k: v for k, v in PRODUCTION.items() if validation_clock is None or k in codes}
    if (set(offers.fuel[offers.country.eq("IT")]) != set(expected.values())
            or not available.columns.equals(offers.index) or not load.index.equals(full)
            or not demand.index.equals(clock) or not available.index.equals(clock)
            or set(load) != set(zones) or not generation.index.equals(full)
            or any(k.endswith("-out") for k in codes)
            or not np.isfinite(load).all().all() or load.min().min() <= 0
            or validation_clock is None and not np.allclose(demand[zones].sum(axis=1), load.loc[clock].sum(axis=1),
                                                             rtol=0, atol=TOL)):
        raise ValueError("Inconsistent Italian market coverage or national demand")
    measured = demand.copy()
    measured[zones] = load.loc[clock, zones]
    if validation_clock is not None:
        measured[zones] = measured[zones].div(measured[zones].sum(axis=1), axis=0).mul(demand[zones].sum(axis=1), axis=0)
        if not np.allclose(measured[zones].sum(axis=1), demand[zones].sum(axis=1), rtol=0, atol=TOL):
            raise ValueError("Changed national demand during independent allocation")
    charged = measured.copy()
    for psr in CHARGE if validation_clock is None else ():
        usage = generation.xs(psr+"-load", level=1, axis=1)
        if not set(usage).issubset(zones) or not np.isfinite(usage).all().all() or usage.min().min() < 0:
            raise ValueError("Invalid storage charging")
        charged[zones] += usage.loc[CLOCK].reindex(columns=zones, fill_value=0.)
    variable, geography, peaks = [available.copy() for _ in range(3)]
    for code, fuel in expected.items():
        local = offers.loc[offers.country.eq("IT") & offers.fuel.eq(fuel)]
        if (local.area.duplicated().any() or local.price.nunique() != 1
                or not local.index.equals(pd.Index(local.area+"/"+fuel)) or not set(local.area).issubset(zones)):
            raise ValueError(f"Unexpected Italian offers for {fuel}")
        if code == "B09":
            if list(local.area) != ["IT-Centre-North"]:
                raise ValueError("Changed geothermal geography")
            continue
        base = available[local.index].set_axis(local.area, axis=1)
        actual = generation.xs(code, level=1, axis=1)
        redistributed = allocate(code, actual, base, full=full)
        geography[local.index] = redistributed.to_numpy()
        if validation_clock is not None:
            continue
        if fuel in AS_OBSERVED:
            variable[local.index] = redistributed.to_numpy()
            peaks[local.index] = redistributed.to_numpy()
        else:
            peaks[local.index] = allocate(code, actual, base, independent_peaks=True).to_numpy()
    if validation_clock is not None:
        return {"reference": market, "geography": (demand, offers, geography, borders, lower, upper),
                "combined": (measured, offers, geography, borders, lower, upper)}
    models = [(demand, available), (measured, available), (demand, variable), (demand, geography),
              (measured, geography), (measured, peaks), (charged, peaks)]
    return {key: (d, offers, a, borders, lower, upper) for key, (d, a) in zip(CASES, models, strict=True)}


def zonal_scores(dispatch, actual):
    """Exclude missing cells. Only inactive paired storage directions are inferred as zero."""
    keep = pd.Series(True, index=actual.index)
    result = {}
    for kind, conditional in (("conditional", True), ("dispatchable", False)):
        columns = [(zone, code) for zone, code in actual if code in PRODUCTION
                   and (PRODUCTION[code] in AS_OBSERVED) == conditional and actual[zone, code].notna().any()]
        observed = actual[columns]
        model = dispatch[[z+"/"+PRODUCTION[k] for z, k in columns]].set_axis(observed.columns, axis=1)
        if not model.index.equals(observed.index) or not np.isfinite(model).all().all():
            raise ValueError("Unmatched Italian dispatch or clock")
        result[kind] = _metrics(model, observed, keep)
        result[kind]["by_psr"] = {
            k: _metrics(model, observed.loc[:, observed.columns.get_level_values(1) == k], keep)
            for k in sorted({k for _, k in columns})}
    return result


def evaluate(solution, model, obs, actual, pairs, *, clock=CLOCK):
    demand, offers, available, *_ = model
    checks = audit(solution, model, available, clock=clock)
    aggregate = score(solution, offers, obs, available, clock=clock)
    metrics = {k: checks[k] for k in ("max_balance_difference_mw", "unserved_mwh", "artificial_supply_mwh",
                                      "artificial_absorption_mwh")}
    metrics.update({k: aggregate[k] for k in ("price_eur_per_mwh", "spread_eur_per_mwh", "generation", "free_exchanges")})
    sim = solution["balance"].pivot(index="utc_start", columns="area", values="simulated_price_eur_per_mwh")
    zones = list(ZONES)
    local = _price_metrics(obs[0][zones], sim[zones], pairs, pd.Series(True, index=clock))
    local.update(zonal_scores(solution["dispatch"], actual.loc[clock]))
    local["demand_mwh"] = float(demand[zones].to_numpy().sum()/4)
    local["dispatchable_ceiling_mw"] = float(
        available.loc[:, offers.country.eq("IT") & ~offers.fuel.isin(AS_OBSERVED)].sum(axis=1).mean())
    metrics["italy"] = local
    return metrics


def save_tables(folder, solution):
    folder.mkdir()
    hashes = {}
    for key in TABLES:
        path = folder/(key+".csv")
        solution[key].to_csv(path, index=key != "balance", index_label="utc_start" if key != "balance" else None)
        hashes[key] = _sha256(path)
    return hashes


def run(output, *, data=Path("data"), reference=REFERENCE, root=ROOT):
    proof = json.loads(PROOF.read_bytes())["march_comparison_sha256"]
    if _sha256(reference/"comparison.json") != proof:
        raise ValueError("Changed the European development market")
    market = inputs(reference)
    generation, load = observations(root)
    models = variants(market, generation, load)
    output.mkdir(parents=True, exist_ok=False)
    report = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_development_only",
              "march_comparison_sha256": proof, "inventory_sha256": INVENTORY_SHA,
              "areas": len(market[0].columns), "corridors": len(market[3]), "quarters": len(CLOCK), "cases": {}}
    for key, model in models.items():
        print(f"Clearing {key}", flush=True)
        solution, elapsed = clear(model, model[2])
        if key == "reference":
            report["control_differences"] = _control(reference/"joint", solution)
        report["cases"][key] = {"solve_seconds": elapsed, "files": save_tables(output/key, solution)}
    obs = _panel(verified_archive(reference, data), reference, json.loads((reference/"comparison.json").read_bytes()))
    pairs = internal_pairs(read_registry(REGISTRY)[0])
    for key, model in models.items():
        entry = report["cases"][key]
        solution = read_tables(output/key, entry["files"])
        entry.update(evaluate(solution, model, obs, generation, pairs))
    (output/"market.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
