"""Repeat constrained dispatch at UTC noon using saved independent French allocations."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from euroenergy.french_independent import CASES, joint, read_arrays, save
from euroenergy.french_windows import BORDERS, FINGERPRINT, ROOT, period, windows
from euroenergy.grid import bus_weights, physical_dispatch
from euroenergy.grid_zones import load_grid_with_country_assignments
from euroenergy.italian_replay import CORSICA, MESSINA
from euroenergy.sources import _sha256


GRID = Path("data/grid")
COUNTRIES = Path("data/local/independent-2026/country-assignments.csv")
TOLERANCE = 1e-4


def _match(a, b, label):
    if np.shape(a) != np.shape(b) or not np.allclose(a, b, atol=TOLERANCE, rtol=0):
        raise ValueError(f"{label} differs from archived replay")
    return float(np.abs(np.asarray(a) - np.asarray(b)).max())


def _network(summary, clock, *, countries=COUNTRIES, area_count=47):
    grid, assignments = load_grid_with_country_assignments(
        GRID, countries, pd.Timestamp(summary["calibration_start"]), pd.Timestamp(summary["end_exclusive"]),
    )
    if (assignments != summary["bus_country_assignments"] or len(set(summary["market_areas"])) != area_count
            or pd.Timestamp(summary["grid_interval"]) != clock[48] or pd.Timestamp(summary["start"]) != clock[0]
            or pd.Timestamp(summary["end_exclusive"]) != clock[-1] + pd.Timedelta(minutes=15)):
        raise ValueError("Unexpected joint market, grid dates or country assignments")
    seen = set()
    for split in [summary["zonal_reconstruction"], *summary["additional_zonal_reconstructions"]]:
        mapping = pd.Series(split["assignment_by_bus"])
        if seen.intersection(mapping.index):
            raise ValueError("Duplicate zonal allocation")
        seen.update(mapping.index)
        grid.buses.loc[mapping.index, "area"] = mapping
    transit = split["grid"]["zero_injection_cut_sides"]
    if transit != {MESSINA: "IT-Sicily", CORSICA: "IT-Sardinia"}:
        raise ValueError("Italian cut sides changed")
    grid.buses.loc[list(transit), "area"] = pd.Series(transit)
    grid.buses["transit_only"] = grid.buses.index.isin(transit)
    return grid


def _crossings(grid, archived):
    links = grid.branches
    if not links.index.equals(archived.index):
        raise ValueError("Branches differ from the joint replay")
    _match(links.rating_mw, archived.rating_mw, "rating")
    ac = links.kind.isin(["lines", "transformers"])
    if not links.susceptance_mw.isna().equals(~ac) or not archived.susceptance_mw.isna().equals(~ac):
        raise ValueError("Unexpected AC or DC branch susceptance")
    _match(links.susceptance_mw[ac], archived.susceptance_mw[ac], "susceptance")
    for field in ("bus0", "bus1", "kind"):
        if not links[field].astype(str).equals(archived[field].astype(str)):
            raise ValueError("Different network topology")
    a, b = links.bus0.map(grid.buses.area), links.bus1.map(grid.buses.area)
    if not a.fillna("").equals(archived.area0.fillna("")) or not b.fillna("").equals(archived.area1.fillna("")):
        raise ValueError("Different branch endpoints")
    cuts = {}
    for key in BORDERS:
        area = "IT-North" if key == "IT-NORD" else key
        direction = (a.eq("FR") & b.eq(area)).astype(int) - (b.eq("FR") & a.eq(area)).astype(int)
        if direction.abs().sum():
            cuts[key] = direction.to_numpy()
    return cuts


def _original(grid, offers, clearing, *, weights=None):
    if weights is None:
        weights = bus_weights(grid).reindex(grid.buses.index, fill_value=0)
    elif not weights.index.equals(grid.buses.index):
        raise ValueError("Mismatched bus weights")
    areas = grid.buses.area
    dispatch = offers.groupby("area").generation_mw.sum()
    headroom = (offers.groupby("area").available_mw.sum() - dispatch).clip(lower=0)
    inputs = (clearing.demand_mw - clearing.unserved_mw, dispatch, headroom,
              clearing.unmodelled_generation_mw, clearing.unmodelled_absorption_mw)
    return tuple((areas.map(values).fillna(0) * weights).to_numpy() for values in inputs)


def replace_fr(original, indices, candidate):
    if len(np.unique(indices)) != len(indices) or np.any(indices < 0):
        raise ValueError("Unmatched French allocation bus")
    result = []
    for source, replacement in zip(original[:3], candidate, strict=True):
        if (len(replacement) != len(indices) or not np.isfinite(replacement).all()
                or replacement.min() < -1e-6 or abs(source[indices].sum() - replacement.sum()) > 1e-5):
            raise ValueError("French allocation changes total dispatch or flexibility")
        result.append(source.copy())
        result[-1][indices] = replacement
    return (*result, *original[3:])


def _solve(grid, inputs, cuts):
    demand, generation, headroom, supply, absorption = inputs
    injection = generation + supply - demand - absorption
    start = perf_counter()
    flow, buses = physical_dispatch(grid, injection, headroom, generation, demand, enforce_thermal=True)
    duration = perf_counter() - start
    residual = float(buses.balance_residual_mw.abs().max())
    overload = float((flow.abs() - grid.branches.rating_mw).clip(lower=0).max())
    if (not np.isfinite(flow.values).all() or not np.isfinite(buses.values).all()
            or max(residual, overload) > TOLERANCE):
        raise ValueError("Infeasible constrained flow")
    return flow, {
        "solve_seconds": duration, "max_balance_residual_mw": residual, "max_overload_mw": overload,
        "up_mwh": float(buses.up_mw.sum() / 4), "down_mwh": float(buses.down_mw.sum() / 4),
        "unserved_mwh": float(buses.unserved_mw.sum() / 4),
        "artificial_mwh": float((buses.unmodelled_injection_mw + buses.unmodelled_withdrawal_mw).sum() / 4),
        "net_exports_mw": {key: float(sign @ flow.values) for key, sign in cuts.items()},
    }


def snapshot_inputs(root, allocations, window, panel):
    """Reconstruct both frozen dispatches without loading any metered flows."""
    directory, files = joint(root, window)
    for name in ("summary.json", "generation_dispatch.csv", "zonal_clearing.csv"):
        if _sha256(directory / name) != files[name]:
            raise ValueError("Market dispatch differs from frozen replay")
    summary = json.loads((directory / "summary.json").read_bytes())
    clock = pd.date_range(*period(window, "meter"), freq="15min", inclusive="left")
    grid = _network(summary, clock)
    archived = pd.read_csv(directory / "grid_branches.csv", index_col="branch", float_precision="round_trip")
    if not pd.to_datetime(archived.utc_start, utc=True).eq(clock[48]).all():
        raise ValueError("Unexpected archived control interval")
    cuts = _crossings(grid, archived)
    endpoints = set(grid.branches.bus0) | set(grid.branches.bus1)
    fr = grid.buses.index[grid.buses.area.eq("FR") & grid.buses.is_ac & grid.buses.index.isin(endpoints)].sort_values()
    positions = grid.buses.index.get_indexer(fr)
    inputs = {case: read_arrays(allocations / window / (case + ".npz"),
                                panel["cases"][case]["arrays_sha256"], fr, clock, grid=True) for case in CASES[:2]}

    def table(name):
        return pd.read_csv(directory / name, float_precision="round_trip", parse_dates=["utc_start"])

    offers, zonal = table("generation_dispatch.csv"), table("zonal_clearing.csv")
    times = {}
    for i in range(48, len(clock), 96):
        stamp = clock[i]
        chosen = offers.loc[offers.utc_start.eq(stamp)]
        clearing = zonal.loc[zonal.utc_start.eq(stamp)].set_index("area", verify_integrity=True)
        reference = _original(grid, chosen, clearing)
        times[stamp] = {}
        for case, arrays in inputs.items():
            replacement = tuple(x[i] for x in arrays)
            if case == CASES[0]:
                for base, power in zip(reference[:3], replacement, strict=True):
                    _match(base[positions], power, "French control")
                values = reference
            else:
                values = replace_fr(reference, positions, replacement)
            times[stamp][case] = values
    return grid, cuts, times, archived, _sha256(directory / "grid_branches.csv")


def snapshots(root, allocations, output, window, panel):
    grid, cuts, times, archived, original_hash = snapshot_inputs(root, allocations, window, panel)
    data = {"branches": len(grid.branches), "buses": len(grid.buses),
            "paths": {k: int(np.abs(v).sum()) for k, v in cuts.items()},
            "grid_branches_sha256": original_hash, "samples": []}
    flows = []
    for i, (stamp, dispatches) in enumerate(times.items()):
        sample = {"utc_start": stamp.isoformat()}
        for case, values in dispatches.items():
            flow, sample[case] = _solve(grid, values, cuts)
            if i == 0 and case == CASES[0]:
                data["max_control_gap_mw"] = _match(flow, archived.constrained_flow_mw, "First constrained grid")
                print("Archived control maximum difference MW", data["max_control_gap_mw"], flush=True)
            flows.append(flow.values)
            print(stamp, case, round(sample[case]["solve_seconds"], 3), flush=True)
        data["samples"].append(sample)
    path = output / (window + ".npz")
    np.savez_compressed(path, branches=np.asarray(grid.branches.index, dtype=str), cases=np.asarray(CASES[:2]),
                        utc_start_ns=pd.DatetimeIndex(times).as_unit("ns").asi8,
                        flow_mw=np.stack(flows).reshape(7, 2, -1))
    data["flows_sha256"] = _sha256(path)
    return data


def run(root, allocations, output):
    panels = json.loads((allocations / "summary.json").read_bytes())
    if (panels["plan_sha256"] != FINGERPRINT or panels["forecast_eligible"] is not False
            or set(panels["windows"]) != set(windows())):
        raise ValueError("Expected frozen French allocations")
    output.mkdir(parents=True, exist_ok=False)
    result = {"schema_version": 1, "plan_sha256": FINGERPRINT, "forecast_eligible": False,
              "allocation_sha256": _sha256(allocations / "summary.json"), "windows": {}}
    for key, spec in windows().items():
        panel = panels["windows"][key]
        if spec["role"] == "transfer" and panel["status"] == "scored":
            result["windows"][key] = snapshots(root, allocations, output, key, panel)
    save(output / "summary.json", result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--allocations", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
