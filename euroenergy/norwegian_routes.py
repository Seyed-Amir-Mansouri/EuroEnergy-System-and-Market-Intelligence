"""Reconcile Nordic market routes with the Norwegian regional grid, without using meters."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd
import scipy

from euroenergy.grid import physical_dispatch
from euroenergy.nordic_meters import DC, EXTERNAL, GB, cuts
from euroenergy.nordic_replay import REFERENCE, inputs, original_dispatch
from euroenergy.nordic_validation import _results
from euroenergy.norwegian_spatial import HYDRO, STUDY, ZONES, _capacity_shares, redistribute
from euroenergy.sources import _sha256
from euroenergy.zonal_flow import EXTERIOR, _prepare_regional_flow


BENCHMARKS = Path("docs/benchmarks")
MARKET = BENCHMARKS / "march-2026-nordic-domain.json"
SPATIAL = BENCHMARKS / "march-2026-norwegian-spatial.json"
ROOT = Path("outputs/data-foundation")
BORDERS = (*EXTERNAL, GB)
DOMESTIC = "NO5--NO2"
CASES = ("bilateral", "control", "retain_external", "blocks_retain_external")
TOL = 1e-5


def _imports(values):
    """Orient every international cut positively into Norway, preserving the border ID."""
    return values[list(BORDERS)].mul([-1 if b.startswith("NO") else 1 for b in BORDERS])


def _targets(solution, bilateral):
    x = solution["transfers"]
    if bilateral:
        return _imports(x), -x["NO2--NO5"]
    projected = solution["projected_flows"]
    routes = cuts(projected)[list(EXTERNAL)].copy()
    # North Sea Link is outside SDAC. Its forecast offset is not the fixed energy schedule.
    routes[GB] = x[GB]
    if not np.allclose(routes[list(DC)], x[list(DC)], atol=TOL, rtol=0):
        raise ValueError("Day-ahead converter projections disagree with coupled transfers")
    return _imports(routes), -projected["NO2--NO5"]


def _paths(imports, border, ratings):
    capacity = ratings.loc[border.index]
    if (set(border) != set(BORDERS) or not border.index.is_unique or not capacity.gt(0).all()
            or not np.isfinite(capacity).all() or not imports.index.equals(STUDY)
            or list(imports) != list(BORDERS) or not np.isfinite(imports.values).all()):
        raise ValueError("Incomplete Norwegian terminal inventory or route targets")
    fractions = capacity / capacity.groupby(border).transform("sum")
    return imports[border].to_numpy() * fractions.to_numpy()


def _site_weights(spatial, buses):
    sites = pd.read_csv(spatial / "sites.csv", index_col="bus_id")
    shares = _capacity_shares(pd.read_csv(spatial / "hydro_plants.csv"), sites)
    if not buses.area.loc[sites.index].equals(sites.area) or buses.index[-1] != EXTERIOR:
        raise ValueError("Regional buses differ from the March sites")
    by_area = pd.get_dummies(sites.area, dtype=float).reindex(index=buses.index, columns=ZONES, fill_value=0)
    return by_area.div(by_area.sum()).T.to_numpy(), shares


def _dispatch(solution, market, buses, weights, baseline):
    demand, offers, available, borders, lower, upper = market
    zones = list(ZONES)
    rows = solution["balance"].loc[lambda b: b.area.isin(zones)]
    load = rows.pivot(index="utc_start", columns="area", values="demand_mw")[zones]
    extras = rows[["unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw"]].to_numpy()
    if (not load.index.equals(STUDY) or not np.allclose(load, demand[zones], atol=TOL, rtol=0)
            or not np.allclose(extras, 0, atol=TOL, rtol=0)):
        raise ValueError("Expected matched Norwegian loads and no market slack")
    gb = solution["transfers"][GB]
    if (not borders.at[GB, "fixed_trade"] or not lower[GB].equals(upper[GB])
            or not np.allclose(gb, lower[GB], atol=TOL, rtol=0)):
        raise ValueError("Expected the same fixed British schedule")
    dispatch = original_dispatch(solution["dispatch"], offers.index)
    mask = offers.area.isin(zones)
    no = offers.loc[mask]
    hydro = no.fuel.isin(HYDRO)
    supply = dispatch.loc[:, mask]
    reserve = available[no.index] - supply
    if (not no.country.eq("NO").all() or supply.min().min() < -TOL or reserve.min().min() < -TOL
            or not np.isfinite([supply.values, reserve.values]).all()):
        raise ValueError("Invalid Norwegian generation or headroom")

    allocation, shares = weights
    def totals(frame):
        return frame.T.groupby(no.area).sum().T[zones].clip(lower=0)

    generation, headroom = (totals(frame).to_numpy() @ allocation for frame in (supply, reserve))
    hydro_totals = tuple(totals(frame.loc[:, hydro]) for frame in (supply, reserve))
    # The validated demand allocation is identical for every run. Only plant dispatch changes.
    nodal_load = baseline[:, 3].copy()
    redistribute((None, shares, hydro_totals, {"by_zone": {}}), buses, ZONES, allocation,
                 nodal_load, generation, headroom)
    injection = generation - nodal_load
    # Retain exact national energy independently of the rounded projection targets.
    injection[:, -1] = gb - solution["net_positions"][zones].sum(axis=1)
    if (not np.isfinite(injection).all() or np.abs(injection.sum(axis=1)).max() > TOL
            or not np.allclose(nodal_load @ (allocation > 0).T, load, atol=TOL, rtol=0)):
        raise ValueError("Norwegian nodal energy or external balance differs from clearing")
    return np.stack((injection, headroom, generation, nodal_load), axis=1)


def _physical(region, dispatch, paths, boundary, signed):
    anchor = boundary.anchor(region)
    ratings = region.branches.rating_mw
    records, terminals = [], []
    for power, target in zip(dispatch, paths, strict=True):
        flows, buses = physical_dispatch(region, *power, enforce_thermal=True, border_anchor=(anchor, target))
        external = flows.loc[boundary.border.index]
        mismatch = abs(external.sum() - power[0, -1])
        residual = buses.balance_residual_mw.abs().max()
        if (not np.isfinite(flows).all() or not np.isfinite(buses.values).all()
                or (flows.abs() - ratings).max() > TOL or mismatch > 1e-4 or residual > 1e-4):
            raise ValueError("Thermal, national net exchange or nodal balance violation")
        terminals.append(external.to_numpy())
        records.append({
            DOMESTIC: flows.loc[signed.index].dot(signed),
            "redispatch_mw": buses.up_mw.sum() + buses.down_mw.sum(),
            "unserved_mw": buses.unserved_mw.sum(),
            "artificial_mw": buses.unmodelled_injection_mw.sum() + buses.unmodelled_withdrawal_mw.sum(),
            "residual_mw": residual, "net_error_mw": mismatch, "market_import_mw": power[0, -1],
        })
    table = pd.DataFrame(records, index=STUDY)
    for name, array in (("target", paths), ("actual", terminals)):
        table = table.join(pd.DataFrame(array, index=STUDY, columns=boundary.border.index).add_prefix(name + "/"))
    return table


def _prepare(*, reference=REFERENCE, market_dir=ROOT / "nordic-domain/market-03",
        spatial=ROOT / "market-geography/no-march-2026/spatial", grid_dir=Path("data/grid"),
        registry=Path("data/norway-market-march-2026.json"),
        crosswalk=ROOT / "commodities/other-non-res/norway-march-electrical",
        country_assignments=Path("data/raw/pilot-market-geography/norway-march-2026/fingrid-utsjoki/"
                                 "replay-country-assignments.csv")):
    proof = json.loads(MARKET.read_bytes())
    original = json.loads(SPATIAL.read_bytes())
    if (_sha256(reference / "comparison.json") != proof["march_comparison_sha256"]
            or _sha256(market_dir / "run.json") != proof["run_sha256"]
            or any(_sha256(grid_dir / f) != h for f, h in original["sources"]["grid_sha256"].items())
            or any(_sha256(spatial / f) != h for f, h in original["spatial_files_sha256"].items())):
        raise ValueError("Expected the audited market, grid and spatial inputs")
    market = inputs(reference)
    runs = json.loads((market_dir / "run.json").read_bytes())["cases"]
    region, baseline, boundary, signed, _, clock, digest, _ = _prepare_regional_flow(
        reference / "joint", grid_dir, registry, crosswalk, "NO5", "NO2", country_assignments=country_assignments,
        preserve_net=True, norway_spatial=spatial, spatial_demand="all", spatial_hydro=True,
    )
    if not clock.equals(STUDY) or digest != original["sources"]["registry_sha256"]:
        raise ValueError("Different dates or bidding-zone registry")
    weights = _site_weights(spatial, region.buses)
    return region, baseline, boundary, signed, weights, market, runs


def run(output, *, market_dir=ROOT / "nordic-domain/market-03", **kwargs):
    region, baseline, boundary, signed, weights, market, runs = _prepare(market_dir=market_dir, **kwargs)
    branches = region.branches.loc[boundary.border.index, ["bus1", "rating_mw"]].assign(border=boundary.border)
    meta = {"schema_version": 1, "market_sha256": _sha256(MARKET), "spatial_sha256": _sha256(SPATIAL),
            "numpy": np.__version__, "scipy": scipy.__version__, "terminals": branches.to_dict("index"),
            "cut_branches": signed.to_dict(), "runs": {}}
    output.mkdir(parents=True, exist_ok=False)
    for case in CASES:
        label = "control" if case == "bilateral" else case
        solution = _results(market_dir / label, runs[label])
        imports, proxy = _targets(solution, case == "bilateral")
        targets = _paths(imports, boundary.border, branches.rating_mw)
        powers = _dispatch(solution, market, region.buses, weights, baseline)
        if label == "control":
            if not np.allclose(powers, baseline, atol=TOL, rtol=0):
                raise ValueError("Control does not reproduce the archived nodal inputs")
            powers = baseline
        if case == "bilateral":
            if not np.allclose(targets, boundary.targets, atol=TOL, rtol=0):
                raise ValueError("Control schedules disagree with the regional model")
            targets = boundary.targets
        if np.abs(targets.sum(axis=1) - powers[:, 0, -1]).max() > (TOL if case == "bilateral" else 2):
            raise ValueError("Inconsistent external flows and market net imports")
        print("Solving", case, flush=True)
        started = perf_counter()
        table = _physical(region, powers, targets, boundary, signed)
        seconds = perf_counter() - started
        table["market_cut_mw"] = proxy
        path = output / (case + ".csv")
        table.to_csv(path, index_label="utc_start")
        meta["runs"][case] = {"sha256": _sha256(path), "grid_seconds": seconds}
        print(case, round(seconds, 2), "seconds", flush=True)
    (output / "run.json").write_text(json.dumps(meta, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--market-dir", type=Path, default=ROOT / "nordic-domain/market-03")
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--spatial", type=Path, default=ROOT / "market-geography/no-march-2026/spatial")
    run(**vars(parser.parse_args()))
