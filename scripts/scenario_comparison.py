"""Paired G05 primary decision, regional regressions and physical attribution."""

from contextlib import ExitStack
from math import fsum

import numpy as np
import pandas as pd

from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.hydro_ledger import STEP, TOL, check, require
from scripts.scenario_calibration import YEARS, load
from scripts.scenario_prices import SEASONS, WEIGHTED, performance


def case_scores(path, record):
    """Use the benchmark's annual accumulation order for the primary test."""
    results = {}
    for year in map(str, YEARS):
        annual = load(path/year/"annual.json")
        kpi = load(path/year/"kpi.comparison.json")
        require(annual == record["years"][year] and kpi["window_archive_sha256"] ==
                record["original_files"]["scenario_windows.zip"], "Different case or benchmark")
        results[year] = kpi[WEIGHTED]["mae_eur_per_mwh"]
    return results


def contrast(old, new, year, name, keys, columns):
    def read(path):
        return pd.read_csv(path/year/name).set_index(keys, verify_integrity=True).sort_index()

    a, b = read(old), read(new)
    require(a.index.equals(b.index), "Unequal geography")
    table = pd.DataFrame(index=a.index)
    for k in columns:
        require(a[k].isna().equals(b[k].isna()) or "capture" in k, "Different missingness")
        table["original_"+k], table["stock_"+k] = a[k], b[k]
        table["change_"+k] = b[k]-a[k]
    return table.reset_index()


def attribution(first, second, areas, clock):
    """Account for each shortage change even where different quarters cancel in annual totals."""
    require(first["areas"].tolist() == second["areas"].tolist() == areas and
            np.array_equal(first["utc_seconds"], second["utc_seconds"]) and
            np.array_equal(first["utc_seconds"], clock.asi8//10**9), "Unpaired quarter or zone")
    for field in ("demand", "available_wind", "available_solar"):
        require(np.array_equal(first[field], second[field]), f"Different {field}")
    old, new = first["unserved"], second["unserved"]
    delta = new-old
    row = {}
    residual = delta.copy()
    for label, direction in (("generation", -1), ("response", -1), ("imports", -1),
                             ("discharge", -1), ("charge", 1)):
        effect = direction*(second[label]-first[label])
        residual -= effect
        for sign, mask in (("worse", delta > 0), ("better", delta < 0)):
            row[f"{sign}_{label}_mwh"] = (mask*effect).sum(0)*STEP
    for sign, mask in (("worse", delta > 0), ("better", delta < 0)):
        row[sign+"_mwh"] = (mask*delta).sum(0)*STEP
    worst = check("paired net supply", abs(residual))
    regional = pd.DataFrame(dict(area=areas, **row))
    which = (clock.month % 12)//3
    seasons = []
    for i, label in enumerate(SEASONS):
        use = which == i
        a, b = old[use], new[use]
        seasons.append(pd.DataFrame(dict(season=label, area=areas,
            original_mwh=a.sum(0)*STEP, stock_mwh=b.sum(0)*STEP, change_mwh=(b-a).sum(0)*STEP,
            original_hours=(a > TOL).sum(0)*STEP, stock_hours=(b > TOL).sum(0)*STEP)))
    return regional, pd.concat(seasons, ignore_index=True), worst


def terminal(first, second):
    require(first.index.equals(second.index) and first.index.is_unique and
            first.discharge_efficiency.equals(second.discharge_efficiency), "Changed storage inventory")
    change = second.closing_mwh-first.closing_mwh
    draw = (-change).clip(lower=0)*first.discharge_efficiency
    return pd.DataFrame(dict(original_mwh=first.closing_mwh, stock_mwh=second.closing_mwh,
                             difference_mwh=change, deliverable_depletion_mwh=draw))


def compare(old, new, output):
    results = [load(p/"record.json") for p in (old, new)]
    a, b = results
    require([a["role"], b["role"]] == ["original", "stock"] and
            a["full_lookahead_except_floor_sha256"] == b["full_lookahead_except_floor_sha256"] and
            a["original_files"]["window_index.csv"] == b["original_files"]["window_index.csv"] and
            a["lock"] == b["lock"] and a["years"].keys() == b["years"].keys(), "Different physical cases")
    original, candidate = [case_scores(root, record) for root, record in zip((old, new), results, strict=True)]
    decision = performance(original, candidate)
    decision.update(original=original, stock=candidate, selected="stock" if decision["price_screen_met"] else "original",
                    qualification="pending", independent_run=False)
    geography = a["years"]
    areas = pd.read_csv(old/"2026/areas.csv").area.tolist()
    require(len(set(areas)) == len(areas) == 120, "Missing areas")
    annual, pairs, zones, trace, seasons = [], [], [], [], []
    worst = 0.
    for year in sorted(geography):
        source = geography[year]
        dates = pd.date_range(source["first"], source["end_exclusive"], freq="15min", inclusive="left")
        with ExitStack() as stack:
            datasets = [stack.enter_context(np.load(root/year/"quarters.npz", allow_pickle=False)) for root in (old, new)]
            flow, seasonal, err = attribution(*datasets, areas, dates)
            worst = max(worst, err)
        trace.append(flow.assign(year=year))
        seasons.append(seasonal.assign(year=year))
        annual.append(contrast(old, new, year, "areas.csv", ["area"], [
            "generation_mwh", "response_mwh", "imports_mwh", "charge_mwh", "discharge_mwh", "mean_price",
            "solar_capture_eur_mwh", "wind_capture_eur_mwh", "solar_unused_mwh", "wind_unused_mwh",
            "unserved_mwh", "shortage_hours"]).assign(year=year))
        if int(year) in YEARS:
            zones.append(contrast(old, new, year, "zone_season.csv", ["year", "season", "zone"],
                                  ["mae", "bias", "weighted_mae", "absolute_eur", "unserved_mwh", "shortage_hours"]))
            pairs.append(contrast(old, new, year, "spreads.csv", ["left", "right"],
                                  ["mae", "bias", "model", "reference"]).assign(year=year))
    tables = {name: pd.concat(frames, ignore_index=True) for name, frames in
              (("annual", annual), ("zones", zones), ("spreads", pairs), ("trace", trace), ("seasons", seasons))}
    volumes = tables["annual"].groupby("area").change_unserved_mwh.sum()
    physical = tables["trace"].groupby("area")[["worse_mwh", "better_mwh"]].sum()
    check("regional attribution", abs(volumes-physical.sum(axis=1)).to_numpy())
    require(abs(volumes.sum()-b["totals"]["unserved_mwh"]+a["totals"]["unserved_mwh"]) < .001,
            "Unaccounted regional change")
    closing = terminal(*(pd.read_csv(x/"2050/storage.csv").set_index("store", verify_integrity=True) for x in (old, new)))
    tables["terminal"] = closing.reset_index()
    files = {}
    for name, table in tables.items():
        path = output/(name+".csv")
        table.to_csv(path, index=False, mode="x")
        files[path.name] = _sha256(path)
    report = dict(schema_version=1, decision=decision, paired_max_residual_mw=worst,
                  areas_worse_mwh=volumes[volumes > TOL].to_dict(), areas_better=int((volumes < -TOL).sum()),
                  gross_additional_mwh=float(physical.worse_mwh.sum()), gross_avoided_mwh=-float(physical.better_mwh.sum()),
                  end_stock_change_mwh=fsum(closing.difference_mwh),
                  closing_depletion_mwh=fsum(closing.deliverable_depletion_mwh), exports=files)
    write(output/"comparison.json", report)
    return report
