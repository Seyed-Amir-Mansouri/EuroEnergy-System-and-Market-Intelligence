"""Matched French regional disaggregation of audited March dispatch, with held-back native observations."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from euroenergy.french_archive import DEFAULT
from euroenergy.french_bus_candidates import REFERENCE as CONNECTIONS
from euroenergy.french_geography import REGIONS, checked_areas
from euroenergy.french_observations import BALANCE, BEGIN, CHANGE, END, LOAD, START, read
from euroenergy.nordic_replay import REFERENCE
from euroenergy.sources import _sha256
from euroenergy.zonal_comparison import _scores


QUARTERS = pd.date_range(START, END, freq="15min", inclusive="left")
NATIVE = QUARTERS[::2]
FUELS = {
    "thermique": ["Fossil gas", "Fossil oil"],
    "nucleaire": ["Nuclear"],
    "eolien": ["Wind onshore", "Wind offshore"],
    "solaire": ["Solar"],
    "hydraulique": ["Hydro Run-of-River", "Hydro water reservoir", "Hydro pumped storage"],
    "bioenergies": ["Biomass", "Waste"],
}
CASES = ("equal_sites", "prior_load", "prior_load_shape", "prior_load_and_generation", "register_nuclear",
         "profile_and_generation")


def _market(reference):
    root = reference / "joint"
    report = json.loads(Path("docs/benchmarks/march-2026-nordic-domain.json").read_bytes())
    proof = reference / "comparison.json"
    if _sha256(proof) != report["march_comparison_sha256"]:
        raise ValueError("Expected the audited 47-area market")
    files = json.loads(proof.read_bytes())["results"]["joint"]["sha256"]

    return market_values(root, files, QUARTERS, report["march_comparison_sha256"])


def market_values(root, files, quarters, fingerprint):
    def table(name):
        path = root / name
        if _sha256(path) != files[name]:
            raise ValueError(f"Unverified replay file {name}")
        rows = pd.read_csv(path, parse_dates=["utc_start"])
        return rows.loc[rows.area.eq("FR")]

    prices = table("zonal_clearing.csv").set_index("utc_start", verify_integrity=True).sort_index()
    dispatch = table("generation_dispatch.csv")
    if (not prices.index.equals(quarters) or dispatch.duplicated(["utc_start", "offer"]).any()
            or not dispatch.country.eq("FR").all() or dispatch.groupby("offer").size().ne(len(quarters)).any()
            or not np.allclose(prices[["unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw"]],
                               0, atol=1e-6, rtol=0)):
        raise ValueError("Missing or altered French market inputs")
    values = dispatch.groupby(["utc_start", "fuel"])[["generation_mw", "available_mw"]].sum().unstack()
    groups = {f for fuels in FUELS.values() for f in fuels}
    if (not values.index.equals(quarters) or set(values.generation_mw) != groups | {"Battery"}
            or values.generation_mw.Battery.abs().max() > 1e-6 or not np.isfinite(values.values).all()):
        raise ValueError("Different French fuel inventory")
    # Keep any unused, non-dispatched battery headroom on the existing weights.
    def group(df):
        return pd.DataFrame({k: df[v].sum(axis=1) for k, v in FUELS.items()} | {"battery": df.Battery})

    supply = group(values.generation_mw)
    reserve = group(values.available_mw) - supply
    if reserve.min().min() < -1e-6 or supply.min().min() < -1e-6:
        raise ValueError("Infeasible dispatch")
    return prices.demand_mw, supply, reserve.clip(lower=0), fingerprint


def _calibration(prior, target=QUARTERS):
    if (len(target) not in (336, 672) or target.tz is None or str(target.tz) != "UTC"
            or target[0] != target[0].normalize() or target[0].weekday() != 0
            or not target.equals(pd.date_range(target[0], periods=len(target),
                                               freq="30min" if len(target) == 336 else "15min"))):
        raise ValueError("Expected one complete UTC week starting Monday")
    times = pd.date_range(target[0] - pd.Timedelta(days=7), target[0], freq="30min", inclusive="left")
    if (not prior.index.equals(pd.MultiIndex.from_product([times, REGIONS]))
            or not np.isfinite(prior.values).all() or set(prior) != {LOAD, *FUELS}):
        raise ValueError("Only the complete preceding week may determine spatial weights")
    totals = prior.groupby(level=1).sum().loc[list(REGIONS)]
    if totals.sum().min() <= 0 or totals.min().min() < 0:
        raise ValueError("Missing regional measurements for calibration")
    flat = totals / totals.sum()
    load = prior[LOAD].unstack()
    # Use UTC clock buckets to avoid inventing a Paris 02:00 sample on 29 March.
    def keys(index):
        return pd.MultiIndex.from_arrays([index.weekday >= 5, index.hour, index.minute // 30])

    shape = load.groupby(keys(times)).mean()
    profiled = shape.reindex(keys(target))
    if not np.isfinite(profiled.values).all() or profiled.sum(axis=1).min() <= 0:
        raise ValueError("Incomplete weekday or weekend calibration profile")
    return flat, profiled.div(profiled.sum(axis=1), axis=0).to_numpy()


def _nuclear(buses, matrix, assets):
    rows = assets.loc[assets.category.eq("Nucléaire")]
    if (rows.empty or rows.asset_eic.duplicated().any() or not rows.region.isin(REGIONS).all()
            or not np.isfinite(rows.installed_mw).all() or rows.installed_mw.le(0).any()
            or rows.confirmed_injection_bus.any() or rows.forecast_eligible.any()):
        raise ValueError("Unexpected nuclear cohort")
    placed = rows.loc[rows.candidate_bus.notna()]
    if (not placed.bus_evidence.eq("geographic_candidate").all()
            or not placed.candidate_bus.map(buses.region).eq(placed.region).fillna(False).all()
            or not placed.candidate_bus.map(buses.voltage).eq(placed.voltage).all()):
        raise ValueError("Incompatible nuclear candidate region or voltage")
    by_region = rows[rows.candidate_bus.isna()].groupby("region").installed_mw.sum()
    by_bus = placed.groupby("candidate_bus").installed_mw.sum()
    distribution = by_region.reindex(REGIONS, fill_value=0.).to_numpy() @ matrix
    distribution += by_bus.reindex(buses.index, fill_value=0.).to_numpy()
    return distribution / rows.installed_mw.sum()


def allocate(buses, assets, market, prior, *, cases=CASES):
    """Yield per-bus load, supply and reserve while retaining every national total."""
    load, generation, reserve = market
    if (not cases or len(set(cases)) != len(cases) or set(cases) - set(CASES)
            or not load.index.equals(generation.index) or not load.index.equals(reserve.index)
            or list(generation) != list(reserve)):
        raise ValueError("Mismatched market inputs or allocation cases")
    flat, profiled = _calibration(prior, load.index)
    weights = buses.control_weight.to_numpy()
    region = pd.get_dummies(buses.region, dtype=float).reindex(columns=REGIONS, fill_value=0).to_numpy()
    within = region.T * weights
    if (not np.isfinite(weights).all() or weights.min() < 0 or within.sum(axis=1).min() <= 0
            or abs(weights.sum() - 1) > 1e-10):
        raise ValueError("Incomplete French bus weights")
    within /= within.sum(axis=1, keepdims=True)
    unknown = weights * buses.region.isna().to_numpy()
    assigned = 1 - unknown.sum()
    if "register_nuclear" in cases:
        nuclear = _nuclear(buses, within, assets)
    for name in cases:
        started = perf_counter()
        if name == "equal_sites":
            w = weights
        elif name in ("prior_load_shape", "profile_and_generation"):
            w = unknown + assigned * (profiled @ within)
        else:
            w = unknown + assigned * (flat[LOAD].to_numpy() @ within)
        demand = load.to_numpy()[:, None] * w
        locations = []
        for field in generation:
            if name in ("equal_sites", "prior_load", "prior_load_shape") or field == "battery":
                locations.append(weights)
            elif name == "register_nuclear" and field == "nucleaire":
                locations.append(unknown + assigned * nuclear)
            else:
                locations.append(unknown + assigned * (flat[field].to_numpy() @ within))
        supply, headroom = (frame.to_numpy() @ np.array(locations) for frame in (generation, reserve))
        outputs = (demand, supply, headroom)
        deviation = 0.
        for value, expected in zip(outputs, (load, generation.sum(axis=1), reserve.sum(axis=1)), strict=True):
            gap = np.abs(value.sum(axis=1) - expected.to_numpy()).max()
            if not np.isfinite(value).all() or value.min() < -1e-6 or gap > 1e-5:
                raise ValueError("Disaggregation changed a French market total")
            deviation = max(deviation, float(gap))
        yield name, outputs, region, deviation, perf_counter() - started


def _metrics(model, observed):
    if (not model.index.equals(NATIVE) or not model.index.equals(observed.index)
            or list(model) != list(REGIONS) or list(observed) != list(REGIONS)):
        raise ValueError("Compare the full native half-hour panel")
    keep = ~NATIVE.isin(CHANGE)
    by_region = {code: _scores(observed[code], model[code])["mae"] for code in REGIONS}
    return {**_scores(observed.stack(), model.stack()), "regional_mae_mw": by_region,
            "without_clock_conflicts_mae_mw": _scores(observed[keep].stack(), model[keep].stack())["mae"]}


def _validate(quarterly, observed):
    if not quarterly.index.equals(QUARTERS) or not np.isfinite(quarterly.values).all():
        raise ValueError("Expected 672 model quarters")
    half_hours = quarterly.groupby(quarterly.index.floor("30min")).mean()
    demand = observed[LOAD].unstack()
    gross = observed[list(FUELS)].sum(axis=1).unstack()
    net = observed[BALANCE].unstack()
    return {
        "load": _metrics(half_hours.load, demand),
        "generation": _metrics(half_hours.supply, gross),
        "net_import": _metrics(half_hours.load - half_hours.supply, net),
        "including_reported_pumping_load": _metrics(half_hours.load, demand - observed.pompage.unstack()),
    }


def run(folder, areas, links, reference, output):
    buses, _, geo = checked_areas(folder, areas)
    path = links / "candidate-buses.csv"
    audit = json.loads((links / "summary.json").read_bytes())
    if (audit["geography"] != geo or audit["output_sha256"] != _sha256(path)
            or audit["register_audit_sha256"] != _sha256(CONNECTIONS) or audit["forecast_eligible"] is not False):
        raise ValueError("Different French mapping evidence")
    assets = pd.read_csv(path, dtype={"asset_eic": "string", "region": "string", "candidate_bus": "string"})
    load, gen, reserve, replay = _market(reference)
    observed, records, evidence = read(folder)
    prior = observed.loc[observed.index.get_level_values(0) < START, [LOAD, *FUELS]]
    output.mkdir(parents=True, exist_ok=False)
    (output / "evidence.json").write_text(json.dumps(records, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    summary = {
        "schema_version": 1, "purpose": "historical_development_only", "forecast_eligible": False,
        "calibration_start": BEGIN.isoformat(), "start": START.isoformat(), "end_exclusive": END.isoformat(),
        "native_minutes": 30, "quarters": len(QUARTERS), "region_half_hours": len(NATIVE) * len(REGIONS),
        "french_assignment_sha256": _sha256(links / "summary.json"), "replay_sha256": replay,
        "archive_receipt_sha256": geo["receipt_sha256"], "evidence": evidence,
        "demand_mwh": float(load.sum()/4), "generation_mwh": float(gen.sum().sum()/4),
        "cases": {},
    }
    tables = {}
    for case, values, region, gap, seconds in allocate(buses, assets, (load, gen, reserve), prior):
        model = pd.concat({
            key: pd.DataFrame(array @ region, index=QUARTERS, columns=REGIONS)
            for key, array in zip(("load", "supply", "reserve"), values, strict=True)
        }, axis=1)
        file = output / (case + ".npz")
        np.savez_compressed(file, bus_ids=np.asarray(buses.index, dtype=str), utc_start_ns=QUARTERS.as_unit("ns").asi8,
                            load_mw=values[0], generation_mw=values[1], headroom_mw=values[2])
        unresolved = buses.region.isna().to_numpy()
        summary["cases"][case] = {
            "max_national_change_mw": gap, "allocation_seconds": seconds, "arrays_sha256": _sha256(file),
            "unassigned_load_mwh": float(values[0][:, unresolved].sum()/4),
            "unassigned_generation_mwh": float(values[1][:, unresolved].sum()/4),
        }
        tables[case] = model
    # Compare only after all allocations have been written.
    actual = observed.loc[observed.index.get_level_values(0) >= START]
    for case, model in tables.items():
        scores = _validate(model, actual)
        summary["cases"][case].update(scores)
        print(case, *(round(score["mae"], 2) for score in scores.values()), flush=True)
    (output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=DEFAULT)
    parser.add_argument("--areas", type=Path, required=True)
    parser.add_argument("--links", type=Path, required=True)
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
