"""Compare annual and preceding-week spatial allocation on independent Italian generation."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import terna
from euroenergy.entsoe_evidence import _spans
from euroenergy.history import AS_OBSERVED
from euroenergy.italian_generation import PRODUCTION, REGISTRY, ZONES, _document, production
from euroenergy.italian_independent_actuals import ROOT, jobs, receipts
from euroenergy.italian_replay import SOURCES
from euroenergy.italian_validation_plan import PIN, read_italian_plan
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import _actuals, read_registry


def read_window(root, window, attempts, *, published_only=False):
    span = read_italian_plan()["windows"][window]
    full = pd.date_range(span["calibration_start"], span["end_exclusive"], freq="15min", inclusive="left")
    pending, docs, failures = receipts(root, window, attempts)
    if pending:
        raise ValueError(f"Unresolved documents for {window} {sorted(pending)}")
    expected = jobs(window)
    generation, native, load, proof = {}, {}, {}, {}
    for key in expected:
        folder, row = docs[key]
        kind, zone = key.split("-", 1)
        raw = (folder/(key+".xml")).read_bytes()
        doc = _document(raw, row, expected[key], full)
        if kind == "A75":
            generation[zone], native[zone] = production(doc, zone, full, inspect_gaps=True,
                                                        published_only=published_only)
        else:
            if doc.findtext("{*}TimeSeries/{*}objectAggregation") != "A01":
                raise ValueError("Unexpected load aggregation")
            load[zone] = _actuals(raw, zone, kind, full).load
        proof[folder.name] = _sha256(folder/"source-receipt.json")
    actual, published = pd.concat(generation, axis=1), pd.concat(native, axis=1)
    demand = pd.DataFrame(load)
    if (set(demand) != set(ZONES) or set(generation) != set(ZONES) or not demand.index.equals(full)
            or not np.isfinite(demand).all().all() or demand.min().min() < 0 or demand.sum(axis=1).min() <= 0):
        raise ValueError("Missing or invalid load for the independent Italian analysis")
    return actual, demand, dict(period=span, receipts=proof, failures=failures, load_cells=int(demand.size),
                                series=len(actual.columns), published=int(published.sum().sum()),
                                quarantined_outgoing={z+"/"+k: int(published[z, k].sum()) for z, k in actual
                                                      if k.endswith("-out")},
                                inactive_directions=int((~published & actual.notna()).sum().sum()),
                                gaps_utc={z+"/"+k: _spans(full[actual[z, k].isna()])
                                          for z, k in actual if actual[z, k].isna().any()})


def allocation(series, annual):
    """Both alternatives condition on the same technology total from reporting zones."""
    if (len(series) != 1344 or series.columns.has_duplicates or not set(series).issubset(annual.index)
            or annual.index.has_duplicates or not np.isfinite(annual).all() or annual.min() < 0
            or not np.isclose(annual.sum(), 1., atol=1e-10, rtol=0)
            or not series.index.equals(pd.date_range(series.index[0], periods=1344, freq="15min", tz="UTC"))
            or np.isinf(series).any().any() or series.min().min() < 0):
        raise ValueError("Different allocation clock, geography or units")
    prior = series.iloc[:672]
    study = series.iloc[672:]
    if prior.isna().any().any():
        return {"excluded": "incomplete calibration"}
    peaks = prior.max()
    if peaks.sum() <= 0:
        return {"excluded": "no positive preceding-week production"}
    complete = study.dropna()
    if complete.empty:
        return {"excluded": "no complete study totals"}
    volume = complete.sum(axis=1)
    result = {"reported_zones": list(series), "scored_quarters": len(complete),
              "scored_cells": int(complete.size), "observed_mwh": float(volume.sum()/4)}
    for name, fractions in (("annual", annual), ("prior", peaks.reindex(annual.index, fill_value=0.)/peaks.sum())):
        projected = pd.DataFrame(np.outer(volume, fractions), index=complete.index, columns=annual.index)
        if not np.allclose(projected.sum(axis=1), volume, atol=1e-6, rtol=0):
            raise ValueError("National generation changed during allocation")
        errors = (projected[complete.columns]-complete).abs()
        omitted = projected.columns.difference(complete.columns)
        result[name] = {"mae_mw": float(errors.to_numpy().mean()), "absolute_error_mwh": float(errors.to_numpy().sum()/4),
                        "outside_reported_zones_mwh": float(projected[omitted].to_numpy().sum()/4),
                        "mae_by_zone_mw": errors.mean().to_dict()}
    return result


def compare(actual, shares):
    detail = {}
    for code, fuel in PRODUCTION.items():
        if fuel in AS_OBSERVED or code == "B09":
            continue
        if code+"-out" in actual.columns.get_level_values(1):
            detail[code] = {"excluded": "unresolved non-storage direction"}
            continue
        if code not in actual.columns.get_level_values(1):
            detail[code] = {"excluded": "no reported zone"}
            continue
        detail[code] = allocation(actual.xs(code, level=1, axis=1), shares[SOURCES[fuel]])
    eligible = [r for r in detail.values() if "excluded" not in r]
    count = sum(r["scored_cells"] for r in eligible)
    if not count:
        return {"by_psr": detail, "scored_cells": 0, "complete": False,
                "issue": "No eligible allocation panel. See source gaps and exclusions."}
    report = {"by_psr": detail, "scored_cells": count, "observed_mwh": sum(r["observed_mwh"] for r in eligible)}
    for method in ("annual", "prior"):
        report[method] = {"mae_mw": 4*sum(r[method]["absolute_error_mwh"] for r in eligible)/count,
                          "outside_reported_zones_mwh": sum(r[method]["outside_reported_zones_mwh"] for r in eligible)}
    report["complete"] = all(r["scored_quarters"] == 672 for r in eligible) and not any(
        r.get("excluded") in {"incomplete calibration", "no complete study totals",
                              "unresolved non-storage direction"} for r in detail.values())
    return report


def run(output, *, root=ROOT, attempts=1, data=Path("data")):
    plan = read_italian_plan()
    spec, mapping = read_registry(REGISTRY)
    shares, capacity = terna.allocation(data/"raw/terna", spec, "GenerationPlants")
    report = {"schema_version": 1, "plan_sha256": PIN, "forecast_eligible": False, "cases": {},
              "usage": "historical_allocation_only", "province_mapping_sha256": mapping,
              "annual_sha256": capacity["sha256"]}
    for name in plan["windows"]:
        actual, load, evidence = read_window(root, name, attempts)
        total, source = terna.demand(data/"raw/terna", load.index)
        if not total.index.equals(load.index):
            raise ValueError("Inconsistent Italian demand clock")
        gap = (total.div(total.sum(axis=1), axis=0).mul(load.sum(axis=1), axis=0)-load).abs()
        report["cases"][name] = dict(evidence, allocation=compare(actual, shares), total_load=source,
                                    demand_split_mae_mw=float(gap.iloc[672:].to_numpy().mean()))
    report["both_improve"] = all(v["allocation"]["complete"] and
                                  v["allocation"]["annual"]["mae_mw"] > v["allocation"]["prior"]["mae_mw"]
                                  for v in report["cases"].values())
    output.parent.mkdir(exist_ok=True, parents=True)
    with output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--attempts", type=int, default=1)
    run(**vars(parser.parse_args()))
