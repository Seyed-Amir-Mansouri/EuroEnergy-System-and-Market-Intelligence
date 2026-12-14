"""Prepare versioned Norwegian site weights for the March development replay."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.grid import bus_weights
from euroenergy.grid_zones import load_grid_with_country_assignments
from euroenergy.norwegian_assets import ZONES, hydro_inventory, planning_map
from euroenergy.norwegian_demand import demand_profiles
from euroenergy.sources import GRID_FILES, _sha256
from euroenergy.zonal_inputs import read_registry
from euroenergy.zonal_replay import _assign_grid


START, END = pd.Timestamp("2026-03-23", tz="UTC"), pd.Timestamp("2026-03-30", tz="UTC")
STUDY = pd.date_range(START, END, freq="15min", inclusive="left")
FILES = ("hydro_plants.csv", "municipal_demand.csv", "sites.csv", "municipal_mwh.csv", "nonindustrial_mwh.csv")
HYDRO = ("Hydro water reservoir", "Hydro Run-of-River", "Hydro pumped storage")


def _sites(grid):
    sites = grid.buses.loc[bus_weights(grid).index]
    return sites.loc[sites.country.eq("NO"), ["area", "voltage", "x", "y"]].sort_index().copy()


def _identity(grid_dir, registry_hash, evidence, correction):
    return {
        "schema_version": 1, "start": START.isoformat(), "end_exclusive": END.isoformat(),
        "registry_sha256": registry_hash, "country_manifest_sha256": correction["manifest_sha256"],
        "grid_sha256": {name: _sha256(Path(grid_dir) / name) for name in GRID_FILES},
        "assignments": evidence,
    }


def build_norwegian_weights(root, registry, crosswalk, country_assignments, output, radius_km=5.0):
    output = Path(output)
    if output.exists():
        raise ValueError("Supply a new directory for Norwegian spatial inputs")
    raw, grid_dir = Path(root) / "raw", Path(root) / "grid"
    spec, digest = read_registry(registry)
    if (spec["country"] != "NO" or set(spec["zones"]) != set(ZONES)
            or not pd.Timestamp(spec["valid_from_utc"]) <= START < END <= pd.Timestamp(spec["valid_to_utc"])):
        raise ValueError("Expected NO1–NO5 market geography for the March development week")
    grid, correction = load_grid_with_country_assignments(
        grid_dir, country_assignments, pd.Timestamp(spec["valid_from_utc"]), pd.Timestamp(spec["valid_to_utc"]),
    )
    grid, evidence = _assign_grid(grid, grid_dir, crosswalk, spec, START, END)
    sites = _sites(grid)
    planning, graph = planning_map(raw, spec)
    plants, hydro = hydro_inventory(raw, sites, evidence["electrical_terminals"], planning, radius_km)
    all_load, nonindustrial, municipalities, demand = demand_profiles(raw, crosswalk, sites, STUDY)
    sites["planning_node"] = sites.area.map(planning)
    sites["hydro_proxy_mw"] = plants.groupby("bus_id").capacity_mw.sum().reindex(sites.index, fill_value=0)
    by_zone = {}
    for area in ZONES:
        group = plants.loc[plants.zone.eq(area) & plants.capacity_mw.gt(0)]
        buses = sites.loc[sites.area.eq(area)]
        by_zone[area] = {
            "sites": len(buses), "positive_plants": len(group), "inventory_mw": float(group.capacity_mw.sum()),
            "plants_with_bus_proxy": int(group.bus_id.notna().sum()),
            "proxy_capacity_mw": float(buses.hydro_proxy_mw.sum()),
            "municipal_proxy_mwh": float(all_load[buses.index].sum().sum()),
            "nonindustrial_proxy_mwh": float(nonindustrial[buses.index].sum().sum()),
        }
    output.mkdir(parents=True, exist_ok=False)
    plants.to_csv(output / FILES[0], index=False)
    municipalities.to_csv(output / FILES[1])
    sites.to_csv(output / FILES[2])
    for name, load in zip(FILES[3:], (all_load, nonindustrial), strict=True):
        load.to_csv(output / name, index_label="utc_start")
    report = {
        **_identity(grid_dir, digest, evidence, correction),
        "usage": "Retrospective development sensitivity only. Publication and revision history unavailable.",
        "planning": graph, "hydro": hydro, "demand": demand, "by_zone": by_zone,
        "files_sha256": {name: _sha256(output / name) for name in FILES},
    }
    serialized = json.dumps(report, indent=2, sort_keys=True, allow_nan=False)
    (output / "summary.json").write_text(serialized + "\n", encoding="utf-8")
    return report


def _load_profiles(folder, sites, timeline):
    tables = []
    for name in FILES[3:]:
        data = pd.read_csv(folder / name, index_col="utc_start", parse_dates=["utc_start"])
        if (not data.index.equals(timeline.floor("h").unique()) or not data.columns.equals(sites.index)
                or not np.isfinite(data.to_numpy()).all() or data.lt(-1e-8).any().any()):
            raise ValueError(f"Invalid Norwegian site profiles in {name}")
        tables.append(data.clip(lower=0))
    total, nonindustrial = tables
    if (nonindustrial - total).gt(1e-8).any().any():
        raise ValueError("Nonindustrial consumption exceeds total site demand")
    return {"all": total, "nonindustrial": nonindustrial}


def _capacity_shares(plants, sites):
    if (not plants.plant_id.is_unique or plants.plant_id.isna().any()
            or set(plants.zone) != set(sites.area) or not np.isfinite(plants.capacity_mw).all()
            or plants.capacity_mw.lt(0).any() or plants.bus_operator_confirmed.ne(False).any()):
        raise ValueError("Invalid hydro inventory, zone or claim of confirmed voltage")
    assigned = plants.loc[plants.bus_id.notna()]
    total = plants.groupby("zone").capacity_mw.sum()
    if (not assigned.bus_id.map(sites.area).eq(assigned.zone).all()
            or not assigned.bus_id.map(sites.voltage).eq(assigned.model_voltage_kv).all()
            or not assigned.bus_basis.isin(["geographic_candidate", "inferred_station_voltage"]).all()
            or not plants.bus_id.isna().equals(plants.bus_basis.eq("unresolved"))
            or assigned.capacity_mw.le(0).any() or total.le(0).any()):
        raise ValueError("Invalid hydro candidate, voltage, capacity or bidding zone")
    mapped = assigned.groupby("bus_id").capacity_mw.sum().reindex(sites.index, fill_value=0)
    if not np.allclose(mapped, sites.hydro_proxy_mw, rtol=0, atol=1e-7):
        raise ValueError("Plant totals disagree with proxy site capacities")
    return mapped / sites.area.map(total)


def _hydro_totals(path, timeline):
    rows = pd.read_csv(path, parse_dates=["utc_start"])
    hydro = rows.loc[rows.area.isin(ZONES) & rows.fuel.isin(HYDRO) & rows.utc_start.isin(timeline)]
    groups = hydro.groupby(["area", "offer", "fuel"]).size()
    if (set(hydro.area) != set(ZONES) or not hydro.country.eq("NO").all() or hydro.offer.isna().any()
            or groups.ne(len(timeline)).any() or hydro.duplicated(["utc_start", "offer"]).any()
            or not np.isfinite(hydro[["generation_mw", "available_mw"]]).all().all()
            or hydro.generation_mw.lt(-1e-6).any() or (hydro.available_mw - hydro.generation_mw).lt(-1e-6).any()):
        raise ValueError("Incomplete or invalid Norwegian hydro dispatch")
    totals = hydro.groupby(["utc_start", "area"])[["generation_mw", "available_mw"]].sum().unstack()
    reserve = (totals.available_mw - totals.generation_mw).clip(lower=0)
    return totals.generation_mw.reindex(timeline), reserve.reindex(timeline)


def load_spatial(folder, grid, grid_dir, digest, assignments, correction, timeline, demand, hydro, dispatch):
    if not timeline.equals(STUDY) or not correction or demand not in (None, "all", "nonindustrial"):
        raise ValueError("Norwegian spatial inputs require the corrected March development replay")
    folder = Path(folder)
    summary = folder / "summary.json"
    receipt = json.loads(summary.read_bytes())
    expected = _identity(grid_dir, digest, assignments, correction)
    if (any(receipt.get(k) != v for k, v in expected.items())
            or receipt["files_sha256"] != {name: _sha256(folder / name) for name in FILES}):
        raise ValueError("Spatial fingerprints do not match the grid, replay or allocation inputs")
    sites = pd.read_csv(folder / FILES[2], index_col="bus_id")
    reference = _sites(grid)
    if (not sites.index.equals(reference.index) or not sites.area.equals(reference.area)
            or not np.allclose(sites[["voltage", "x", "y"]], reference[["voltage", "x", "y"]], rtol=0, atol=1e-9)):
        raise ValueError("Spatial evidence does not match the Norwegian AC sites")
    shares = _capacity_shares(pd.read_csv(folder / FILES[0]), sites)
    profiles = _load_profiles(folder, sites, timeline)
    diagnostics = {"summary_sha256": _sha256(summary), "demand": demand, "hydro": hydro,
                   "max_candidate_km": receipt["hydro"]["max_candidate_km"], "by_zone": {}}
    return (profiles[demand].loc[timeline.floor("h")] if demand else None, shares,
            _hydro_totals(dispatch, timeline) if hydro else None, diagnostics)


def _change(values, index, increment):
    before = values[:, index]
    after = before + increment
    if not np.isfinite(after).all() or after.min() < -1e-6:
        raise ValueError("Invalid spatial load, generation or headroom")
    after = np.maximum(0, after)
    error = float(np.abs(after.sum(axis=1) - before.sum(axis=1)).max())
    if error > 1e-5:
        raise ValueError("Spatial allocation changed a zonal total")
    values[:, index] = after
    return {"moved_mwh": float(np.abs(after - before).sum() / 8), "max_change_to_zonal_total_mw": error}


def redistribute(spatial, buses, areas, allocation, load, generation, headroom):
    """Change bus locations only. Leave unresolved volumes on the control weights."""
    profiles, shares, hydro, report = spatial
    for area, weight in zip(areas, allocation, strict=True):
        active = weight > 0
        sites = buses.index[active]
        uniform = weight[active]
        if (not sites.isin(shares.index).all() or not buses.area.loc[sites].eq(area).all()
                or set(sites) != set(buses.index[buses.area.eq(area)].intersection(shares.index))
                or not np.isclose(uniform.sum(), 1)):
            raise ValueError("Market weights and spatial sites disagree")
        stats = report["by_zone"][area] = {}
        if profiles is not None:
            measured = profiles[sites].to_numpy()
            mapped = measured.sum(axis=1)
            served = load[:, active].sum(axis=1)
            # MWh in a native one-hour period is the mean MW during that hour.
            # Limit end use to served market demand, leaving residuals on the control.
            used = np.minimum(served, mapped)
            scale = np.divide(used, mapped, out=np.zeros_like(used), where=mapped > 0)
            change = measured * scale[:, None] - np.outer(used, uniform)
            stats["demand"] = {
                "served_mwh": float(served.sum()/4), "applied_proxy_mwh": float(used.sum()/4),
                "excess_proxy_mwh": float((mapped - used).sum()/4),
                "quarters_capped": int((mapped - served > 1e-6).sum()),
                **_change(load, active, change),
            }
        if hydro is not None:
            candidate = shares.loc[sites].to_numpy()
            fraction = float(candidate.sum())
            if fraction > 1 + 1e-9 or (candidate < 0).any():
                raise ValueError("Hydro assignments exceed the available inventory")
            adjustment = candidate - fraction * uniform
            stats["capacity_fraction"] = fraction
            for key, base, dispatch in zip(("generation", "headroom"), (generation, headroom), hydro, strict=True):
                volume = dispatch[area].to_numpy()
                stats[key] = {"applied_proxy_mwh": float(volume.sum() * fraction / 4),
                              **_change(base, active, np.outer(volume, adjustment))}
    return report
