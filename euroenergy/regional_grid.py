"""Chronological Swiss nodal replay with observed border comparisons."""

import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from io import BytesIO
from itertools import repeat
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import sparse
from scipy.sparse.csgraph import connected_components

from euroenergy.grid import Grid, add_hvdc_links, bus_weights, load_grid, physical_dispatch
from euroenergy.replay import _quarter_hour
from euroenergy.swiss_balance import _read_swissgrid_balance
from euroenergy.swiss_schedule import _read_swissgrid_schedules
from euroenergy.swiss_spatial import load_swiss_spatial_weights


TIMESTAMP = "utc_start"
REGION = ["AT", "CH", "DE-LU", "FR", "IT"]
SWISS_BORDERS = {"AT--CH": "AT", "CH--DE-LU": "DE", "CH--FR": "FR", "CH--IT": "IT"}
TOLERANCE_MW = 1e-5
UNSERVED_COLUMNS = [TIMESTAMP, "bus_id", "area", "scheduled_load_mw", "scheduled_generation_mw",
                    "upward_headroom_mw", "unserved_mw", "ac_limits_relaxed_unserved_mw"]


def _nodal_allocation(grid, buses, areas):
    allocation = pd.get_dummies(buses.area, dtype=float).reindex(columns=areas, fill_value=0)
    allocation = allocation.mul(bus_weights(grid).reindex(buses.index, fill_value=0), axis=0)
    if allocation.sum().le(0).any():
        raise ValueError("The grid needs at least one allocated substation in every market area")
    return allocation.div(allocation.sum(axis=0), axis=1)


def _regional_grid(grid, corridors):
    endpoints = grid.branches[["bus0", "bus1"]].assign(
        area0=grid.branches.bus0.map(grid.buses.area), area1=grid.branches.bus1.map(grid.buses.area),
    )
    inside0, inside1 = (endpoints[column].isin(REGION) for column in ("area0", "area1"))
    buses = grid.buses.loc[grid.buses.area.isin(REGION)]
    inner = endpoints.loc[inside0 & inside1]
    neighbors = tuple(buses.index.get_indexer(inner[column]) for column in ("bus0", "bus1"))
    graph = sparse.csr_matrix((np.ones(len(inner)), neighbors), shape=(len(buses), len(buses)))
    _, component = connected_components(graph, directed=False)
    connected = buses.loc[component == np.bincount(component).argmax()]
    branch_mask = inner.bus0.isin(connected.index) & inner.bus1.isin(connected.index)
    region = Grid(connected, grid.branches.loc[inner.index[branch_mask]], grid.excluded)
    detached_buses = len(buses) - len(connected)
    cut = endpoints.loc[inside0 ^ inside1].copy()
    cut["inside_bus"] = cut.bus0.where(inside0, cut.bus1)
    cut["inside_area"] = cut.area0.where(inside0, cut.area1)
    ordered = cut.area0 < cut.area1
    cut["origin"] = cut.area0.where(ordered, cut.area1)
    cut["border"] = cut.origin + "--" + cut.area1.where(ordered, cut.area0)
    scheduled_borders = cut.border.loc[cut.border.isin(corridors)]
    covered = cut.loc[cut.border.isin(corridors) & cut.inside_bus.isin(connected.index)].copy()
    if set(scheduled_borders) != set(covered.border):
        raise ValueError("The connected region must retain at least one endpoint for each scheduled cut border")
    cut_rating = grid.branches.rating_mw.reindex(covered.index)
    covered["signed_weight"] = (
        cut_rating / cut_rating.groupby(covered.border).transform("sum")
        * np.where(covered.inside_area.eq(covered.origin), -1, 1)
    )
    transfer_weights = covered.pivot_table(
        index="inside_bus", columns="border", values="signed_weight", aggfunc="sum",
    ).reindex(index=region.buses.index, fill_value=0).fillna(0)
    allocation = _nodal_allocation(grid, region.buses, REGION)
    return region, allocation, transfer_weights, cut.border.dropna().nunique(), detached_buses


def _quarterly(path, timeline, key, columns, *, total=False):
    rows = pd.read_csv(path, usecols=[TIMESTAMP, key, *columns], parse_dates=[TIMESTAMP])
    rows = rows.loc[rows[TIMESTAMP].isin(timeline)]
    if not np.isfinite(rows[columns].to_numpy(dtype=float)).all():
        raise ValueError(f"{path.name} contains missing or non-finite study inputs")
    if total:
        rows = rows.groupby([TIMESTAMP, key], as_index=False)[columns].sum()
    return rows.pivot(index=TIMESTAMP, columns=key, values=columns).reindex(timeline)


def _mean_blocks(frame, resolution):
    blocks = frame.resample(f"{resolution}min")
    return blocks.mean().where(blocks.count().eq(resolution // 15))


def _scale_ac_ratings(grid, factor):
    if not np.isfinite(factor) or factor <= 0:
        raise ValueError("The AC rating factor must be finite and positive")
    if factor == 1:
        return grid
    ac = grid.branches.kind.isin(("lines", "transformers"))
    ratings = grid.branches.rating_mw.astype(float)
    ratings.loc[ac] *= factor
    if not np.isfinite(ratings).all() or ratings.le(0).any():
        raise ValueError("The AC rating factor produced invalid branch ratings")
    return Grid(grid.buses, grid.branches.assign(rating_mw=ratings), grid.excluded)


def _solve_chunk(region, indices, powers, border_targets=None, anchor_redispatch_allowance_pct=0.0,
                 supplemental_links=()):
    intervals, borders, unserved = [], [], []
    swiss_buses = region.buses.area.eq("CH")
    area0, area1 = (region.branches[column].map(region.buses.area) for column in ("bus0", "bus1"))
    border_direction = {
        border: ((area0.eq("CH") & area1.eq(neighbour)).astype(int)
                 - (area1.eq("CH") & area0.eq(neighbour)).astype(int)).to_numpy()
        for border, neighbour in zip(SWISS_BORDERS, ("AT", "DE-LU", "FR", "IT"), strict=True)
    }
    if any(not direction.any() for direction in border_direction.values()):
        raise ValueError("The grid needs physical branches at all four Swiss borders")
    thermal = region.branches.rating_mw.to_numpy()
    swiss_branches = area0.eq("CH") | area1.eq("CH")
    directions = np.stack(list(border_direction.values()))
    for step, (period, (injection, up, generation, load)) in enumerate(zip(indices, powers, strict=True)):
        anchor = (directions, border_targets[step]) if border_targets is not None else None
        try:
            baseline, relaxed_buses = physical_dispatch(region, injection, up, generation, load, enforce_thermal=False)
            constrained, buses = physical_dispatch(
                region, injection, up, generation, load, enforce_thermal=True, border_anchor=anchor,
                anchor_redispatch_allowance_pct=anchor_redispatch_allowance_pct,
            )
        except ValueError as error:
            raise ValueError(f"{period.isoformat()}: {error}") from error
        unconstrained_overloads = np.abs(baseline.to_numpy()) > thermal + TOLERANCE_MW
        remaining_overloads = np.abs(constrained.to_numpy()) > thermal + TOLERANCE_MW
        swiss = buses.loc[swiss_buses]
        after = buses.unserved_mw.to_numpy()
        relaxed = relaxed_buses.unserved_mw.to_numpy()
        if max(after.sum(), relaxed.sum()) > TOLERANCE_MW:
            for position in np.flatnonzero((after > 0) | (relaxed > 0)):
                unserved.append((period, region.buses.index[position], region.buses.area.iloc[position],
                                 load[position], generation[position], up[position], after[position], relaxed[position]))
        intervals.append({
            TIMESTAMP: period, "regional_pre_redispatch_overloads": int(unconstrained_overloads.sum()),
            "regional_post_redispatch_overloads": int(remaining_overloads.sum()),
            "swiss_pre_redispatch_overloads": int((unconstrained_overloads & swiss_branches).sum()),
            "swiss_up_mw": float(swiss.up_mw.sum()), "swiss_down_mw": float(swiss.down_mw.sum()),
            "regional_up_mw": float(buses.up_mw.sum()), "regional_down_mw": float(buses.down_mw.sum()),
            "regional_unserved_mw": float(after.sum()),
            "regional_unmodelled_mw": float(buses.unmodelled_injection_mw.sum() + buses.unmodelled_withdrawal_mw.sum()),
            "max_nodal_residual_mw": float(buses.balance_residual_mw.abs().max()),
        })
        for branch in supplemental_links:
            intervals[-1][f"hvdc_{branch}_before_mw"] = float(baseline[branch])
            intervals[-1][f"hvdc_{branch}_after_mw"] = float(constrained[branch])
        for border, direction in border_direction.items():
            borders.append({
                TIMESTAMP: period, "border": border,
                "model_before_mw": float(direction @ baseline.to_numpy()),
                "model_after_mw": float(direction @ constrained.to_numpy()),
            })
    return intervals, borders, unserved


def _errors(expected, actual, eligible):
    errors = (expected - actual).loc[eligible].dropna()
    return {
        "matched_periods": len(errors),
        "mae_mw": float(errors.abs().mean()) if len(errors) else None,
        "bias_mw": float(errors.mean()) if len(errors) else None,
    }


def _redispatch_day_check(status, days, resolution):
    local_days = status.index.tz_convert("Europe/Zurich").date
    result = {}
    for day in sorted({date.fromisoformat(day) for day in days}):
        periods = status.loc[local_days == day]
        result[day.isoformat()] = {
            "modelled_periods": len(periods),
            "periods_with_swiss_adjustment": int(periods.swiss_up_mw.add(periods.swiss_down_mw).gt(TOLERANCE_MW).sum()),
            "swiss_up_mwh": float(periods.swiss_up_mw.sum() * resolution / 60),
            "swiss_down_mwh": float(periods.swiss_down_mw.sum() * resolution / 60),
        }
    return result


def run_swiss_grid_replay(data, replay_dir, schedules_path, metered_path, output, *, resolution=60,
                          workers=1, start=None, end=None, redispatch_days=(), network_scope="regional",
                          swiss_cantons=None, canton_component="both", anchor_swiss_schedules=False,
                          anchor_redispatch_allowance_pct=0.0, ac_rating_factor=1.0, hvdc_links=None):
    if resolution not in (15, 60) or workers < 1:
        raise ValueError("Use a 15- or 60-minute resolution and at least one worker")
    if network_scope not in ("regional", "europe"):
        raise ValueError("The grid scope must be regional or europe")
    if ac_rating_factor != 1 and network_scope != "europe":
        raise ValueError("AC rating sensitivity requires the European network")
    if hvdc_links is not None and network_scope != "europe":
        raise ValueError("Supplemental HVDC links require the European network")
    if canton_component not in ("both", "generation", "demand") or (swiss_cantons is None and canton_component != "both"):
        raise ValueError("Choose both, generation or demand with a Swiss canton boundary file")
    if (not np.isfinite(anchor_redispatch_allowance_pct) or anchor_redispatch_allowance_pct < 0
            or (not anchor_swiss_schedules and anchor_redispatch_allowance_pct != 0)):
        raise ValueError("A redispatch allowance requires an anchor and a finite nonnegative percentage")
    replay_dir = Path(replay_dir)
    replay = json.loads((replay_dir / "summary.json").read_text(encoding="utf-8"))
    archived_first, archived_last = map(_quarter_hour, (replay["start"], replay["end_exclusive"]))
    first, last = _quarter_hour(start or archived_first), _quarter_hour(end or archived_last)
    if (not archived_first <= first < last <= archived_last
            or first != first.floor(f"{resolution}min") or last != last.floor(f"{resolution}min")):
        raise ValueError("The requested window must align with the resolution and fit the market replay")
    timeline = pd.date_range(first, last, freq="15min", inclusive="left", name=TIMESTAMP)
    market_columns = ["demand_mw", "unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw",
                      "diagnostic_interval"]
    zonal = _quarterly(replay_dir / "zonal_clearing.csv", timeline, "area", market_columns)
    supply = _quarterly(replay_dir / "generation_dispatch.csv", timeline, "area",
                        ["generation_mw", "available_mw"], total=True)
    exchanges = _quarterly(replay_dir / "border_exchanges.csv", timeline, "border", ["simulated_exchange_mw"])
    exchanges = exchanges["simulated_exchange_mw"]
    grid = load_grid(Path(data) / "grid")
    if network_scope == "regional":
        region, allocation, cut, cut_borders, detached = _regional_grid(grid, exchanges.columns)
        areas = REGION
    else:
        region, areas = _scale_ac_ratings(grid, ac_rating_factor), replay["market_areas"]
        allocation = _nodal_allocation(grid, grid.buses, areas)
        cut = pd.DataFrame(index=grid.buses.index)
        cut_borders = detached = 0

    hvdc_provenance = {}
    supplemental_links = ()
    if hvdc_links is not None:
        contents = Path(hvdc_links).read_bytes()
        links = pd.read_csv(
            BytesIO(contents), dtype={"branch": str, "bus0": str, "bus1": str},
            usecols=["branch", "bus0", "bus1", "rating_mw"],
        )
        region = add_hvdc_links(region, links)
        supplemental_links = tuple(links.branch)
        link_parameters = region.branches.loc[list(supplemental_links), ["bus0", "bus1", "rating_mw"]]
        hvdc_provenance = {
            "supplemental_hvdc_sha256": hashlib.sha256(contents).hexdigest(),
            "supplemental_hvdc_links": link_parameters.to_dict(orient="index"),
        }

    def area_values(frame, field):
        return frame[field].reindex(columns=areas)

    generation = area_values(supply, "generation_mw")
    loads = area_values(zonal, "demand_mw") - area_values(zonal, "unserved_mw")
    extra = area_values(zonal, "unmodelled_generation_mw") - area_values(zonal, "unmodelled_absorption_mw")
    spare = (area_values(supply, "available_mw") - generation).clip(lower=0)
    scheduled_cut = exchanges[cut.columns]
    required = (generation, loads, extra, spare, scheduled_cut, exchanges.reindex(columns=SWISS_BORDERS))
    if any(frame.isna().any().any() for frame in required):
        raise ValueError("The market replay does not cover every grid input quarter-hour")
    node_weights = allocation.T.to_numpy()
    nodal_load = _mean_blocks(loads, resolution).to_numpy() @ node_weights
    nodal_generation = _mean_blocks(generation, resolution).to_numpy() @ node_weights
    spatial_provenance = {}
    if swiss_cantons is not None:
        swiss_mask = allocation["CH"].gt(0)
        prod_shape, demand_shape, spatial_provenance = load_swiss_spatial_weights(
            swiss_cantons, metered_path, timeline, region.buses.loc[swiss_mask], allocation.loc[swiss_mask, "CH"],
        )
        if canton_component in ("both", "demand"):
            nodal_load[:, swiss_mask.to_numpy()] = _mean_blocks(demand_shape.mul(loads["CH"], axis=0), resolution)
        if canton_component in ("both", "generation"):
            nodal_generation[:, swiss_mask.to_numpy()] = _mean_blocks(prod_shape.mul(generation["CH"], axis=0), resolution)
        spatial_provenance["canton_component"] = canton_component
    injection = (
        nodal_generation - nodal_load + _mean_blocks(extra, resolution).to_numpy() @ node_weights
        + _mean_blocks(scheduled_cut, resolution).to_numpy() @ cut.T.to_numpy()
    )
    mismatch = float(np.abs(injection.sum(axis=1)).max())
    if mismatch > 1e-4:
        raise ValueError(f"Market injections and boundary schedules differ by up to {mismatch:.3f} MW")
    headroom = _mean_blocks(spare, resolution).to_numpy() @ node_weights
    powers = np.stack((injection, headroom, nodal_generation, nodal_load), axis=1)
    intervals = pd.date_range(first, last, freq=f"{resolution}min", inclusive="left", name=TIMESTAMP)
    scheduled = _mean_blocks(exchanges[list(SWISS_BORDERS)], resolution)
    scheduled["AT--CH"] *= -1
    border_targets = scheduled.to_numpy(dtype=float) if anchor_swiss_schedules else None
    if workers == 1:
        solved = [_solve_chunk(region, intervals, powers, border_targets, anchor_redispatch_allowance_pct,
                               supplemental_links)]
    else:
        partitions = np.array_split(np.arange(len(intervals)), min(workers, len(intervals)))
        with ProcessPoolExecutor(max_workers=len(partitions)) as pool:
            solved = list(pool.map(
                _solve_chunk, repeat(region), [intervals[part] for part in partitions],
                [powers[part] for part in partitions],
                [border_targets[part] if border_targets is not None else None for part in partitions],
                repeat(anchor_redispatch_allowance_pct), repeat(supplemental_links),
            ))
    status = pd.DataFrame([row for region_rows, _, _ in solved for row in region_rows]).set_index(TIMESTAMP)
    physics = pd.DataFrame([row for _, border_rows, _ in solved for row in border_rows])
    unserved = pd.DataFrame([row for _, _, unserved_rows in solved for row in unserved_rows], columns=UNSERVED_COLUMNS)
    diagnostic = zonal["diagnostic_interval"].ne(False).any(axis=1).resample(f"{resolution}min").max()
    status["market_diagnostic"] = diagnostic
    status["grid_diagnostic"] = status.regional_unserved_mw.gt(TOLERANCE_MW) | status.regional_unmodelled_mw.gt(TOLERANCE_MW)
    eligible = ~(status.market_diagnostic | status.grid_diagnostic)
    all_periods = pd.Series(True, index=status.index)

    operator_schedule = _mean_blocks(_read_swissgrid_schedules(schedules_path).reindex(timeline)[list(SWISS_BORDERS)], resolution)
    metered = _read_swissgrid_balance(metered_path, timeline)
    metered = _mean_blocks(metered[[f"physical_{country}_mw" for country in SWISS_BORDERS.values()]], resolution)
    metrics, comparisons = {}, []
    for border, neighbour in SWISS_BORDERS.items():
        period = physics.loc[physics.border.eq(border)].set_index(TIMESTAMP).assign(
            market_schedule_mw=scheduled[border], swissgrid_commercial_mw=operator_schedule[border],
            swissgrid_physical_mw=metered[f"physical_{neighbour}_mw"], eligible_for_scoring=eligible,
        )
        comparisons.append(period.reset_index())
        paired = {
            "market_vs_commercial": (period.market_schedule_mw, period.swissgrid_commercial_mw),
            "market_vs_physical": (period.market_schedule_mw, period.swissgrid_physical_mw),
            "nodal_before_vs_physical": (period.model_before_mw, period.swissgrid_physical_mw),
            "nodal_after_vs_physical": (period.model_after_mw, period.swissgrid_physical_mw),
        }
        metrics[border] = {
            "commercial_observations": int(period.swissgrid_commercial_mw.count()),
            "physical_observations": int(period.swissgrid_physical_mw.count()),
            "all_periods": {name: _errors(*values, all_periods) for name, values in paired.items()},
            "without_diagnostics": {name: _errors(*values, eligible) for name, values in paired.items()},
        }
    summary = {
        "start": first.isoformat(), "end_exclusive": last.isoformat(), "resolution_minutes": resolution,
        "market_manifest_sha256": replay.get("market_input_manifest_sha256"), "periods_solved": len(status),
        "network_scope": network_scope, "areas": areas, "buses": len(region.buses),
        "swiss_allocation": "cantons" if swiss_cantons is not None else "uniform",
        "swiss_schedule_anchor": anchor_swiss_schedules,
        "swiss_schedule_redispatch_allowance_pct": anchor_redispatch_allowance_pct,
        "ac_rating_factor": ac_rating_factor,
        **hvdc_provenance,
        **spatial_provenance,
        "branches": len(region.branches), "detached_buses": detached,
        "outer_boundaries_with_market_schedules": len(cut.columns), "outer_boundaries": cut_borders,
        "max_scheduled_regional_imbalance_mw": mismatch, "scoreable_periods": int(eligible.sum()),
        "market_diagnostic_periods": int(status.market_diagnostic.sum()),
        "grid_diagnostic_periods": int(status.grid_diagnostic.sum()),
        "regional_unmodelled_mwh": float(status.regional_unmodelled_mw.sum() * resolution / 60),
        "regional_unserved_mwh": float(status.regional_unserved_mw.sum() * resolution / 60),
        "max_nodal_residual_mw": float(status.max_nodal_residual_mw.max()),
        "post_redispatch_overloaded_branch_periods": int(status.regional_post_redispatch_overloads.sum()),
        "swiss_up_mwh": float(status.swiss_up_mw.sum() * resolution / 60),
        "swiss_down_mwh": float(status.swiss_down_mw.sum() * resolution / 60),
        "observed_redispatch_volumes": "not_loaded",
        "redispatch_day_screen": _redispatch_day_check(status, redispatch_days, resolution),
        "operator_sha256": {
            "commercial": hashlib.sha256(Path(schedules_path).read_bytes()).hexdigest(),
            "physical": hashlib.sha256(Path(metered_path).read_bytes()).hexdigest(),
        },
        "borders": metrics,
    }
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    status.to_csv(output / "nodal_intervals.csv")
    pd.concat(comparisons, ignore_index=True).to_csv(output / "nodal_border_comparison.csv", index=False)
    unserved.to_csv(output / "nodal_unserved_load.csv", index=False)
    (output / "nodal_scorecard.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
