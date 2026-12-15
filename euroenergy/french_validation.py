"""Independently reaggregate two archived French spatial experiments on RTE's native clock."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.french_archive import DEFAULT, verify
from euroenergy.french_geography import REGIONS, checked_areas
from euroenergy.french_observations import CHANGE, END, START
from euroenergy.french_spatial import CASES, NATIVE, QUARTERS
from euroenergy.nordic_replay import REFERENCE
from euroenergy.source_contract import summarize
from euroenergy.sources import _sha256


def _check_repeat(first, second):
    if first.samefile(second):
        raise ValueError("Choose different result folders")
    matched = {}
    for name in ("geography.json", "municipalities.csv", "bus-areas.csv", "links/candidate-buses.csv",
                 "links/summary.json", "comparison/evidence.json", *(f"comparison/{case}.npz" for case in CASES)):
        matched[name] = _sha256(first / name)
        if _sha256(second / name) != matched[name]:
            raise ValueError(f"Different French output {name}")
    results, elapsed = [], []
    for path in (first, second):
        report = json.loads((path / "comparison/summary.json").read_bytes())
        if set(report["cases"]) != set(CASES):
            raise ValueError("Incomplete French allocation study")
        times = {key: value.pop("allocation_seconds") for key, value in report["cases"].items()}
        if not all(np.isfinite(v) and v > 0 for v in times.values()):
            raise ValueError("Invalid allocation duration")
        elapsed.append(times)
        results.append(report)
    if results[0] != results[1]:
        raise ValueError("French results disagree")
    return results[0], {"identical_files_sha256": matched, "allocation_seconds": elapsed}


def _actual(folder):
    # Rebuild time solely from the reported wall clock, irrespective of CSV row order.
    raw = pd.read_csv(folder / "regional.csv", sep=";", dtype={"code_insee_region": str})
    wall = pd.to_datetime(raw.date + " " + raw.heure, format="%Y-%m-%d %H:%M")
    utc = wall.dt.tz_localize("Europe/Paris", nonexistent="NaT").dt.tz_convert("UTC")
    mask = (utc >= START) & (utc < END)
    selected = raw.loc[mask].copy()
    selected["utc"] = utc[mask]
    if not selected.utc.equals(pd.to_datetime(selected.date_heure, utc=True)):
        raise ValueError("RTE local and delivery clocks disagree")
    by_area = selected.set_index(["utc", "code_insee_region"], verify_integrity=True).sort_index()
    if not by_area.index.equals(pd.MultiIndex.from_product([NATIVE, REGIONS])):
        raise ValueError("Incomplete independent regional clock")
    load = by_area.consommation.to_numpy()
    generation = by_area[["nucleaire", "eolien", "solaire", "thermique", "bioenergies", "hydraulique"]].sum(axis=1)
    net = by_area.ech_physiques.to_numpy()
    gap = generation.to_numpy() + net + by_area.pompage.to_numpy() - load
    return {"load": load, "generation": generation.to_numpy(), "net_import": net}, gap


def _rebuild(path, buses, national, actual, gap, scores):
    with np.load(path, allow_pickle=False) as data:
        if (list(data["bus_ids"]) != list(buses.index)
                or not pd.to_datetime(data["utc_start_ns"], utc=True, unit="ns").equals(QUARTERS)):
            raise ValueError("Different buses or quarter order")
        results, deviation = {}, 0.
        for key in ("load", "generation", "headroom"):
            array = data[key + "_mw"]
            if (array.shape != (len(QUARTERS), len(buses)) or not np.isfinite(array).all() or array.min() < -1e-6):
                raise ValueError("Invalid physical input")
            total = national[key].to_numpy()
            error = float(np.abs(array.sum(axis=1) - total).max())
            outside = buses.region.isna().to_numpy()
            expected = np.outer(total, buses.control_weight.to_numpy()[outside])
            if error > 1e-5 or not np.allclose(array[:, outside], expected, rtol=0, atol=1e-6):
                raise ValueError("National totals or geographically unresolved weights changed")
            deviation = max(deviation, error)
            if key != "headroom":
                combined = pd.DataFrame(array.T, index=buses.index).groupby(buses.region).sum().T
                results[key] = combined.loc[:, list(REGIONS)].to_numpy().reshape(len(NATIVE), 2, -1).mean(axis=1)
    results["net_import"] = results["load"] - results["generation"]
    check = {"worst_national_gap_mw": deviation, "mae_mw": {}, "mae_small_balance_residual_mw": {},
             "mae_without_dst_conflicts_mw": {}, "daily_mae_mw": {}}
    keep = np.repeat(~NATIVE.isin(CHANGE), len(REGIONS))
    for key, values in results.items():
        error = abs(values.ravel() - actual[key])
        mae, clean = float(error.mean()), float(error[keep].mean())
        if (abs(mae - scores[key]["mae"]) > 1e-7
                or abs(clean - scores[key]["without_clock_conflicts_mae_mw"]) > 1e-7):
            raise ValueError("Independent French scores differ")
        check["mae_mw"][key] = mae
        check["mae_without_dst_conflicts_mw"][key] = clean
        check["mae_small_balance_residual_mw"][key] = float(error[abs(gap) <= 5].mean())
        check["daily_mae_mw"][key] = error.reshape(7, -1).mean(axis=1).tolist()
    return check


def audit(first, second, folder=DEFAULT, reference=REFERENCE):
    sources = verify(folder)
    summary, repeated = _check_repeat(first, second)
    buses, _, mapping = checked_areas(folder, first)
    matched = repeated["identical_files_sha256"]
    links = json.loads((first / "links/summary.json").read_bytes())
    records = json.loads((first / "comparison/evidence.json").read_bytes())
    inventory = summarize(records)
    expected = json.loads(Path("docs/benchmarks/march-2026-nordic-domain.json").read_bytes())
    if (links["geography"] != mapping or links["output_sha256"] != matched["links/candidate-buses.csv"]
            or summary["french_assignment_sha256"] != matched["links/summary.json"]
            or summary["replay_sha256"] != expected["march_comparison_sha256"]
            or _sha256(reference / "comparison.json") != summary["replay_sha256"]
            or any(summary["evidence"][k] != v for k, v in inventory.items())
            or len(records) != 216 or any(r["source_sha256"] != sources["regional.csv"]["sha256"] for r in records)):
        raise ValueError("Unverified French source evidence")
    hashes = json.loads((reference / "comparison.json").read_bytes())["results"]["joint"]["sha256"]

    def table(name):
        path = reference / "joint" / name
        if _sha256(path) != hashes[name]:
            raise ValueError("Different market file")
        rows = pd.read_csv(path, parse_dates=["utc_start"])
        return rows.loc[rows.area.eq("FR")].set_index("utc_start").sort_index()

    supply = table("generation_dispatch.csv").groupby(level=0)[["generation_mw", "available_mw"]].sum()
    load = table("zonal_clearing.csv").demand_mw
    if not load.index.equals(QUARTERS) or not supply.index.equals(QUARTERS):
        raise ValueError("Different national replay dates")
    national = {"load": load, "generation": supply.generation_mw, "headroom": supply.available_mw - supply.generation_mw}
    actual, gap = _actual(folder)
    checks = {}
    for case, scores in summary["cases"].items():
        name = f"comparison/{case}.npz"
        if matched[name] != scores["arrays_sha256"]:
            raise ValueError("Unverified French bus array")
        checks[case] = _rebuild(first / name, buses, national, actual, gap, scores)
    return {
        "schema_version": 1, "scope": "retrospective_France_2026_03", "forecast_eligible": False,
        "assignments": links, "comparison": summary, "repeat": repeated, "independent_checks": checks,
        "small_balance_residual_count": int((abs(gap) <= 5).sum()),
        "native_energy_balance_max_mw": float(abs(gap).max()),
        "native_energy_balance_mae_mw": float(abs(gap).mean()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=DEFAULT)
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    for option in ("first", "second", "output"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    report = audit(args.first, args.second, args.folder, args.reference)
    with args.output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print("Verified", len(report["repeat"]["identical_files_sha256"]), "paired exports")
