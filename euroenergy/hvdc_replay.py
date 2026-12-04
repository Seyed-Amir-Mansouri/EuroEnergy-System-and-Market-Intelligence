"""Compare independently optimized and scheduled HVDC dispatch over a market replay."""

import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from itertools import repeat
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.entsoe_schedule import API_URL, EIC, _read_direction
from euroenergy.grid import apply_hvdc_ratings, load_grid, physical_dispatch
from euroenergy.regional_grid import _nodal_allocation, _quarterly
from euroenergy.replay import _quarter_hour
from euroenergy.sources import _sha256


TOLERANCE_MW = 1e-5
METRICS = ("flow_mw", "redispatch_up_mw", "redispatch_down_mw", "unserved_mw", "artificial_mw",
           "overloaded_branches", "max_nodal_residual_mw")


def _read_schedule(path, timeline, grid, branch):
    cable = grid.branches.loc[branch]
    origin, destination = grid.buses.area.loc[[cable.bus0, cable.bus1]]
    terminals = grid.branches[["bus0", "bus1"]].apply(lambda buses: buses.map(grid.buses.area))
    crossing = ((terminals.bus0.eq(origin) & terminals.bus1.eq(destination))
                | (terminals.bus0.eq(destination) & terminals.bus1.eq(origin)))
    if cable.kind != "links" or pd.isna(origin) or pd.isna(destination) or origin == destination or crossing.sum() != 1:
        raise ValueError("Applying a market schedule requires a single HVDC link crossing that border")
    border = "--".join(sorted((origin, destination)))
    columns = ["utc_start", "border", "origin", "destination", "simulated_exchange_mw", "fixed_trade_source"]
    rows = pd.read_csv(path, usecols=columns, parse_dates=["utc_start"])
    rows = rows.loc[rows.border.eq(border) & rows.utc_start.isin(timeline)].set_index("utc_start").sort_index()
    endpoints = rows[["origin", "destination"]].drop_duplicates()
    if (not rows.index.equals(timeline) or len(endpoints) != 1
            or set(endpoints.iloc[0]) != {origin, destination}
            or not np.isfinite(rows.simulated_exchange_mw).all()):
        raise ValueError(f"Expected a complete and consistently signed {border} market schedule")
    forward = (origin, destination) == tuple(endpoints.iloc[0])
    return rows, border, 1 if forward else -1


def _read_dayahead_setpoints(paths, zones, timeline):
    forward_path, reverse_path = map(Path, paths)
    origin, destination = zones
    forward_bytes, reverse_bytes = forward_path.read_bytes(), reverse_path.read_bytes()
    forward = _read_direction(forward_bytes, origin, destination).reindex(timeline)
    reverse = _read_direction(reverse_bytes, destination, origin).reindex(timeline)
    if not np.isfinite(forward).all() or not np.isfinite(reverse).all():
        raise ValueError("Both ENTSO-E day-ahead schedules must cover every replay quarter-hour")
    if forward.lt(0).any() or reverse.lt(0).any():
        raise ValueError("Expected nonnegative directional ENTSO-E day-ahead schedules")
    return forward - reverse, {
        "endpoint": API_URL, "document_type": "A09", "contract_type": "A01",
        "positive_direction": list(zones), "out_domain": EIC[origin], "in_domain": EIC[destination],
        "forward_sha256": hashlib.sha256(forward_bytes).hexdigest(),
        "reverse_sha256": hashlib.sha256(reverse_bytes).hexdigest(),
    }


def _dispatch_metrics(grid, flow, buses, branch, direction):
    return {
        "flow_mw": float(direction * flow[branch]),
        "redispatch_up_mw": float(buses.up_mw.sum()),
        "redispatch_down_mw": float(buses.down_mw.sum()),
        "unserved_mw": float(buses.unserved_mw.sum()),
        "artificial_mw": float(buses.unmodelled_injection_mw.sum() + buses.unmodelled_withdrawal_mw.sum()),
        "overloaded_branches": int(flow.abs().gt(grid.branches.rating_mw + TOLERANCE_MW).sum()),
        "max_nodal_residual_mw": float(buses.balance_residual_mw.abs().max()),
    }


def _compare_chunk(grid, branch, direction, times, targets, powers, headroom_test=None):
    if headroom_test is not None:
        return _headroom_chunk(grid, branch, direction, times, targets, powers, headroom_test)
    rating = grid.branches.at[branch, "rating_mw"]
    comparisons = []
    for at, target, injections in zip(times, targets, powers, strict=True):
        try:
            free_flow, free_buses = physical_dispatch(grid, *injections, enforce_thermal=True)
            free = _dispatch_metrics(grid, free_flow, free_buses, branch, direction)
            fixed = dict.fromkeys(free, None)
            status = "above_rating"
            if abs(target) <= rating:
                # The free optimum is also optimal with a setpoint it already meets.
                fixed = free
                if free["flow_mw"] != target:
                    flow, buses = physical_dispatch(
                        grid, *injections, enforce_thermal=True, hvdc_setpoints={branch: direction * target},
                    )
                    fixed = _dispatch_metrics(grid, flow, buses, branch, direction)
                status = "additional_shortfall" if (
                    fixed["unserved_mw"] > free["unserved_mw"] + TOLERANCE_MW
                    or fixed["artificial_mw"] > free["artificial_mw"] + TOLERANCE_MW
                ) else "scheduled"
        except ValueError as error:
            raise ValueError(f"{at.isoformat()}: {error}") from error
        comparisons.append({
            "utc_start": at, "schedule_mw": target, "status": status,
            **{f"free_{key}": value for key, value in free.items()},
            **{f"fixed_{key}": value for key, value in fixed.items()},
        })
    return comparisons


def _headroom_chunk(grid, branch, direction, times, targets, powers, headroom_test):
    area, fraction = headroom_test
    buses_in_area = grid.buses.area.eq(area).to_numpy()
    rating = grid.branches.at[branch, "rating_mw"]
    comparisons = []
    for at, target, (injections, up, down, load) in zip(times, targets, powers, strict=True):
        stressed_limit = up.astype(float, copy=True)
        stressed_limit[buses_in_area] *= fraction
        fixed, stress = dict.fromkeys(METRICS, None), dict.fromkeys(METRICS, None)
        nominal_area_up = stressed_area_up = None
        status = "above_rating"
        if abs(target) <= rating:
            settings = {"enforce_thermal": True, "hvdc_setpoints": {branch: direction * target}, "prefer_ipm": True}
            try:
                flow, buses = physical_dispatch(grid, injections, up, down, load, **settings)
                fixed = _dispatch_metrics(grid, flow, buses, branch, direction)
                nominal_area_up = float(buses.up_mw.to_numpy()[buses_in_area].sum())
                # The nominal optimum remains optimal if it satisfies the tighter bounds.
                if (buses.up_mw.to_numpy()[buses_in_area] > stressed_limit[buses_in_area]).any():
                    flow, buses = physical_dispatch(grid, injections, stressed_limit, down, load, **settings)
                stress = _dispatch_metrics(grid, flow, buses, branch, direction)
                stressed_area_up = float(buses.up_mw.to_numpy()[buses_in_area].sum())
            except ValueError as error:
                raise ValueError(f"{at.isoformat()}: {error}") from error
            status = "grid_shortfall" if max(stress["unserved_mw"], stress["artificial_mw"]) > TOLERANCE_MW else "scheduled"
        comparisons.append({
            "utc_start": at, "schedule_mw": target, "status": status,
            "area_nominal_headroom_mw": float(up[buses_in_area].sum()),
            "area_stress_headroom_mw": float(stressed_limit[buses_in_area].sum()),
            "area_nominal_redispatch_up_mw": nominal_area_up, "area_stress_redispatch_up_mw": stressed_area_up,
            **{f"fixed_{key}": value for key, value in fixed.items()},
            **{f"stress_{key}": value for key, value in stress.items()},
        })
    return comparisons


def run_hvdc_grid_replay(replay_dir, grid_dir, branch, start, end, output, *, hvdc_ratings=None, workers=1,
                         headroom_area=None, headroom_fraction=None, dayahead_xml=None, entsoe_zones=None):
    root, output = Path(replay_dir), Path(output)
    if output.resolve() == root.resolve():
        raise ValueError("The HVDC comparison output must differ from the market replay directory")
    start, end = map(_quarter_hour, (start, end))
    replay = json.loads((root / "summary.json").read_bytes())
    if not _quarter_hour(replay["start"]) <= start < end <= _quarter_hour(replay["end_exclusive"]) or workers < 1:
        raise ValueError("Use a nonempty window within the market replay and at least one worker")
    timeline = pd.date_range(start, end, freq="15min", inclusive="left", name="utc_start")
    grid, provenance = apply_hvdc_ratings(load_grid(grid_dir), hvdc_ratings, start, end)
    border_path = root / "border_exchanges.csv"
    schedule, border, direction = _read_schedule(border_path, timeline, grid, branch)
    positive_direction = schedule.iloc[0][["origin", "destination"]].tolist()
    targets, schedule_source = schedule.simulated_exchange_mw, schedule.fixed_trade_source
    if entsoe_zones is not None and dayahead_xml is None:
        raise ValueError("ENTSO-E zones require directional day-ahead XML files")
    if dayahead_xml is not None:
        zones = positive_direction if entsoe_zones is None else entsoe_zones
        targets, schedule_provenance = _read_dayahead_setpoints(dayahead_xml, zones, timeline)
        provenance["dayahead_schedule"] = schedule_provenance
        schedule_source = "ENTSO-E A09/A01"
    areas = replay["market_areas"]
    if headroom_area is not None and headroom_fraction is None:
        headroom_fraction = 0.0
    if headroom_fraction is not None and (headroom_area not in areas or not 0 <= headroom_fraction <= 1):
        raise ValueError("Select a modeled area and a remaining upward headroom fraction from 0 to 1")
    headroom_test = (headroom_area, headroom_fraction) if headroom_area is not None else None
    zonal_path = root / "zonal_clearing.csv"
    zonal = _quarterly(zonal_path, timeline, "area", [
        "demand_mw", "unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw", "diagnostic_interval",
    ])
    supply_path = root / "generation_dispatch.csv"
    supply = _quarterly(supply_path, timeline, "area", ["generation_mw", "available_mw"], total=True)
    if any(not np.isfinite(frame.to_numpy(dtype=float)).all() for frame in (zonal, supply)):
        raise ValueError("The market replay must cover every grid input quarter-hour")
    weights = _nodal_allocation(grid, grid.buses, areas).T.to_numpy()

    def to_nodal(values):
        return values.reindex(columns=areas).to_numpy(dtype=float) @ weights

    load = to_nodal(zonal["demand_mw"] - zonal["unserved_mw"])
    generation = to_nodal(supply["generation_mw"])
    up = to_nodal((supply["available_mw"] - supply["generation_mw"]).clip(lower=0))
    extra = to_nodal(zonal["unmodelled_generation_mw"] - zonal["unmodelled_absorption_mw"])
    powers = np.stack((generation - load + extra, up, generation, load), axis=1)
    if not np.isfinite(powers).all() or np.abs(powers[:, 0].sum(axis=1)).max() > 1e-4:
        raise ValueError("The archive must supply finite, balanced nodal injections")
    targets = targets.to_numpy()
    partitions = np.array_split(np.arange(len(timeline)), min(workers, len(timeline)))
    if len(partitions) == 1:
        comparisons = _compare_chunk(grid, branch, direction, timeline, targets, powers, headroom_test)
    else:
        with ProcessPoolExecutor(max_workers=len(partitions)) as pool:
            chunks = pool.map(_compare_chunk, repeat(grid), repeat(branch), repeat(direction),
                              [timeline[i] for i in partitions], [targets[i] for i in partitions],
                              [powers[i] for i in partitions], repeat(headroom_test))
            comparisons = [row for chunk in chunks for row in chunk]
    result = pd.DataFrame(comparisons).set_index("utc_start")
    result["market_schedule_source"] = schedule_source
    result["market_diagnostic"] = zonal["diagnostic_interval"].ne(False).any(axis=1)
    reference, experiment = ("fixed", "stress") if headroom_test is not None else ("free", "fixed")
    result["extra_redispatch_up_mw"] = result[f"{experiment}_redispatch_up_mw"] - result[f"{reference}_redispatch_up_mw"]
    paired = result.loc[result.fixed_flow_mw.notna()]
    summary = {
        "border": border, "branch": branch, "rating_mw": float(grid.branches.at[branch, "rating_mw"]),
        "positive_direction": positive_direction,
        "start": start.isoformat(), "end_exclusive": end.isoformat(), "quarters": len(result),
        "paired_quarters": len(paired), "status_counts": result.status.value_counts().to_dict(),
        "market_diagnostic_quarters": int(result.market_diagnostic.sum()),
        "input_sha256": {path.name: _sha256(path) for path in (border_path, zonal_path, supply_path)}, **provenance,
    }
    if headroom_test is not None:
        summary["headroom_test"] = {"area": headroom_area, "remaining_fraction": headroom_fraction}
    if len(paired):
        for case in (reference, experiment):
            values = paired.filter(like=f"{case}_")
            summary[case] = {
                "schedule_mae_mw": float((values[f"{case}_flow_mw"] - paired.schedule_mw).abs().mean()),
                "redispatch_up_mwh": float(values[f"{case}_redispatch_up_mw"].sum() / 4),
                "redispatch_down_mwh": float(values[f"{case}_redispatch_down_mw"].sum() / 4),
                "unserved_mwh": float(values[f"{case}_unserved_mw"].sum() / 4),
                "artificial_mwh": float(values[f"{case}_artificial_mw"].sum() / 4),
                "overloaded_branch_quarters": int(values[f"{case}_overloaded_branches"].sum()),
                "max_nodal_residual_mw": float(values[f"{case}_max_nodal_residual_mw"].max()),
            }
    output.mkdir(parents=True, exist_ok=True)
    result.to_csv(output / "hvdc_grid_quarters.csv")
    (output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return summary
