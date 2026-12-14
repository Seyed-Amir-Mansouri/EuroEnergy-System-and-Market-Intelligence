"""Validate Belgium's physical border flows against Elia's original exports."""

import json
from concurrent.futures import ProcessPoolExecutor
from itertools import repeat
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from euroenergy.grid import load_grid, physical_dispatch
from euroenergy.regional_grid import TIMESTAMP, TOLERANCE_MW, _nodal_allocation, _quarterly
from euroenergy.replay import _quarter_hour
from euroenergy.sources import GRID_FILES, _sha256


ELIA_COUNTRIES = {"France": "FR", "Germany": "DE", "Luxembourg": "LU", "Netherlands": "NL", "UnitedKingdom": "GB"}
ELIA_MARKET_AREAS = {"France": "FR", "Germany": "DE-LU", "Netherlands": "NL", "UnitedKingdom": "GB"}
MARKET_AREA_BY_COUNTRY = {"DE": "DE-LU", "LU": "DE-LU", "FR": "FR", "NL": "NL", "GB": "GB"}
FLOW_COLUMNS = ["model_before_mw", "model_after_mw"]
BASELINES = ["market_model_mw", "elia_dayahead_mw"]
GRID_METRICS = ["overloads_before", "overloads_after", "nodal_unserved_mw", "artificial_balance_mw", "residual_mw"]


def _read_elia(path, timeline, area_column, labels):
    raw = json.loads(path.read_bytes())
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"Expected a nonempty Elia JSON export in {path.name}")
    frame = pd.DataFrame(raw)
    if not frame.datetime.astype("string").str.contains(r"(?:Z|[+-]\d{2}:\d{2})$", na=False).all():
        raise ValueError(f"Expected explicit time zone offsets in {path.name}")
    frame[TIMESTAMP] = pd.to_datetime(frame.datetime, format="ISO8601", utc=True)
    stop = timeline[-1] + pd.Timedelta(minutes=15)
    frame = frame.loc[frame[TIMESTAMP].ge(timeline[0]) & frame[TIMESTAMP].lt(stop)].copy()
    if not frame.resolutioncode.eq("PT15M").all() or not frame[TIMESTAMP].isin(timeline).all():
        raise ValueError(f"Expected native quarter-hour data on UTC boundaries in {path.name}")
    frame["neighbour"] = frame[area_column].map(labels)
    if frame.neighbour.isna().any():
        raise ValueError(f"Unrecognized Elia border label in {path.name}")
    return frame


def _metered_flows(path, timeline):
    frame = _read_elia(path, timeline, "controlarea", ELIA_COUNTRIES)
    frame["metered_mw"] = pd.to_numeric(frame.physicalflowatborder, errors="raise")
    if np.isinf(frame.metered_mw).any():
        raise ValueError("Elia physical flows must be finite where reported")
    return frame.set_index([TIMESTAMP, "neighbour"], verify_integrity=True).metered_mw


def _dayahead_schedules(path, timeline):
    frame = _read_elia(path, timeline, "country", ELIA_MARKET_AREAS)
    values = pd.to_numeric(frame.commercialschedule, errors="raise")
    if (values < 0).any() or np.isinf(values).any() or not frame.direction.isin(["Import", "Export"]).all():
        raise ValueError("Elia commercial schedules must supply nonnegative import and export series")
    frame["mw"] = values
    rows = frame.pivot(index=[TIMESTAMP, "neighbour"], columns="direction", values="mw")
    rows = rows.reindex(columns=["Export", "Import"])
    return (rows.Export - rows.Import).rename("elia_dayahead_mw")


def _market_inputs(root, timeline, grid, areas):
    zonal = _quarterly(root / "zonal_clearing.csv", timeline, "area", [
        "demand_mw", "unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw", "diagnostic_interval",
    ])
    supply = _quarterly(root / "generation_dispatch.csv", timeline, "area", ["generation_mw", "available_mw"], total=True)
    weights = _nodal_allocation(grid, grid.buses, areas).T.to_numpy()

    def to_nodal(values):
        return values.reindex(columns=areas).to_numpy(dtype=float) @ weights

    load = to_nodal(zonal["demand_mw"] - zonal["unserved_mw"])
    generation = to_nodal(supply["generation_mw"])
    headroom = to_nodal((supply["available_mw"] - supply["generation_mw"]).clip(lower=0))
    extra = to_nodal(zonal["unmodelled_generation_mw"] - zonal["unmodelled_absorption_mw"])
    powers = np.stack((generation - load + extra, headroom, generation, load), axis=1)
    if not np.isfinite(powers).all() or np.abs(powers[:, 0].sum(axis=1)).max() > 1e-4:
        raise ValueError("The replay must provide finite balanced dispatch for every quarter")
    diagnostic = zonal["diagnostic_interval"].ne(False).any(axis=1)
    exchanges = _quarterly(root / "border_exchanges.csv", timeline, "border", ["simulated_exchange_mw"])
    exchanges = exchanges.simulated_exchange_mw.reindex(columns=[
        "BE--" + area for area in ELIA_MARKET_AREAS.values()
    ])
    exchanges.columns = exchanges.columns.str.removeprefix("BE--").rename("neighbour")
    return powers, diagnostic, exchanges.stack().rename("market_model_mw")


def _border_directions(grid):
    a, b = (grid.branches[column].map(grid.buses.country) for column in ("bus0", "bus1"))
    directions = pd.DataFrame({
        neighbour: (a.eq("BE") & b.eq(neighbour)).astype(int) - (b.eq("BE") & a.eq(neighbour)).astype(int)
        for neighbour in ELIA_COUNTRIES.values()
    })
    if directions.abs().sum().eq(0).any():
        raise ValueError("The grid needs at least one branch across each Belgian physical border")
    return directions


def _schedule_anchor(directions, schedule, timeline):
    market_directions = directions.T.rename(index=MARKET_AREA_BY_COUNTRY).groupby(level=0).sum()
    targets = schedule.unstack().reindex(index=timeline, columns=market_directions.index).to_numpy()
    if not np.isfinite(targets).all():
        raise ValueError("Elia schedule guidance needs a complete day-ahead schedule for all four borders")
    return market_directions.to_numpy(), targets


def _solve_chunk(grid, directions, periods, powers, anchor, allowance):
    totals, metrics = [], []
    ratings = grid.branches.rating_mw.to_numpy()
    anchors = repeat(None, len(periods)) if anchor is None else ((anchor[0], row) for row in anchor[1])
    for at, dispatch, target in zip(periods, powers, anchors, strict=True):
        try:
            before, _ = physical_dispatch(grid, *dispatch, enforce_thermal=False)
            after, buses = physical_dispatch(grid, *dispatch, enforce_thermal=True, border_anchor=target,
                                             anchor_redispatch_allowance_pct=allowance)
        except ValueError as error:
            raise ValueError(f"{at.isoformat()}: {error}") from error
        totals.append(np.stack([directions.T @ flow.to_numpy() for flow in (before, after)], axis=1))
        metrics.append(((before.abs().to_numpy() > ratings + TOLERANCE_MW).sum(),
                        (after.abs().to_numpy() > ratings + TOLERANCE_MW).sum(), buses.unserved_mw.sum(),
                        buses.unmodelled_injection_mw.sum() + buses.unmodelled_withdrawal_mw.sum(),
                        buses.balance_residual_mw.abs().max()))
    return totals, metrics


def _market_comparison(physical, schedule, market):
    rows = physical.reset_index()
    rows["neighbour"] = rows.neighbour.map(MARKET_AREA_BY_COUNTRY)
    measures = rows.groupby([TIMESTAMP, "neighbour"])[[*FLOW_COLUMNS, "metered_mw"]]
    totals = measures.sum().where(measures.count().eq(measures.size(), axis=0))
    return totals.join(schedule).join(market)


def _score(rows, models):
    matched = rows.dropna(subset=["metered_mw", *models])
    errors = matched[models].sub(matched.metered_mw, axis=0)
    return {"expected_quarters": len(rows), "metered_quarters": int(rows.metered_mw.notna().sum()),
            "matched_quarters": len(matched),
            "scores": {model: {"mae_mw": float(errors[model].abs().mean()),
                               "bias_mw": float(errors[model].mean())} for model in models} if len(matched) else {}}


def run_elia_grid_replay(replay_dir, grid_dir, meters, day_ahead, start, end, output, *, workers=1,
                         day_ahead_guidance_pct=None):
    root, grid_dir, meters, day_ahead, output = map(Path, (replay_dir, grid_dir, meters, day_ahead, output))
    if output.resolve() in (root.resolve(), grid_dir.resolve()):
        raise ValueError("Use a separate output directory for the Elia replay")
    start, end = map(_quarter_hour, (start, end))
    summary_path = root / "summary.json"
    replay = json.loads(summary_path.read_bytes())
    if not _quarter_hour(replay["start"]) <= start < end <= _quarter_hour(replay["end_exclusive"]) or workers < 1:
        raise ValueError("Use a nonempty window within the market replay and at least one worker")
    timeline = pd.date_range(start, end, freq="15min", inclusive="left", name=TIMESTAMP)
    meter = _metered_flows(meters, timeline)
    schedule = _dayahead_schedules(day_ahead, timeline)
    grid = load_grid(grid_dir)
    directions = _border_directions(grid)
    if day_ahead_guidance_pct is not None and (not np.isfinite(day_ahead_guidance_pct) or day_ahead_guidance_pct < 0):
        raise ValueError("Use a finite nonnegative redispatch allowance for Elia schedule guidance")
    anchor = None if day_ahead_guidance_pct is None else _schedule_anchor(directions, schedule, timeline)
    allowance = 0.0 if day_ahead_guidance_pct is None else day_ahead_guidance_pct
    powers, flags, market = _market_inputs(root, timeline, grid, replay["market_areas"])
    partitions = np.array_split(np.arange(len(timeline)), min(workers, len(timeline)))
    if len(partitions) == 1:
        solved = [_solve_chunk(grid, directions.to_numpy(), timeline, powers, anchor, allowance)]
    else:
        anchors = (None if anchor is None else (anchor[0], anchor[1][part]) for part in partitions)
        with ProcessPoolExecutor(max_workers=len(partitions)) as pool:
            solved = list(pool.map(_solve_chunk, repeat(grid), repeat(directions.to_numpy()),
                                   (timeline[part] for part in partitions), (powers[part] for part in partitions),
                                   anchors, repeat(allowance)))
    countries = pd.MultiIndex.from_product([timeline, directions.columns], names=[TIMESTAMP, "neighbour"])
    totals = np.concatenate([flows for flows, _ in solved]).reshape(-1, len(FLOW_COLUMNS))
    physical = pd.DataFrame(totals, index=countries, columns=FLOW_COLUMNS).join(meter)
    zones = _market_comparison(physical, schedule, market)
    diagnostics = pd.DataFrame([measure for _, metrics in solved for measure in metrics],
                               index=timeline, columns=GRID_METRICS)
    diagnostics["market_diagnostic"] = flags
    diagnostics["grid_diagnostic"] = diagnostics[["nodal_unserved_mw", "artificial_balance_mw"]].gt(TOLERANCE_MW).any(axis=1)
    clean = diagnostics.index[~diagnostics[["market_diagnostic", "grid_diagnostic"]].any(axis=1)]
    models = [*FLOW_COLUMNS, *BASELINES]
    net = zones.groupby(level=TIMESTAMP).sum(min_count=len(ELIA_MARKET_AREAS))
    source_paths = [summary_path, *(root / name for name in ("zonal_clearing.csv", "generation_dispatch.csv", "border_exchanges.csv")),
                    *(grid_dir / name for name in GRID_FILES), meters, day_ahead]
    summary = {
        "study": "elia_grid_replay", "positive_direction": "export from Belgium", "native_minutes": 15,
        "start": start.isoformat(), "end_exclusive": end.isoformat(), "quarters": len(timeline),
        "day_ahead_guidance_pct": day_ahead_guidance_pct,
        "diagnostic_free_quarters": len(clean), "market_diagnostic_quarters": int(flags.sum()),
        "grid_diagnostic_quarters": int(diagnostics.grid_diagnostic.sum()),
        "grid": {"branches": len(grid.branches), "buses": len(grid.buses),
                 "crossings_by_country": directions.abs().sum().to_dict(),
                 "overloaded_branch_quarters_before": int(diagnostics.overloads_before.sum()),
                 "overloaded_branch_quarters_after": int(diagnostics.overloads_after.sum()),
                 "unserved_mwh": float(diagnostics.nodal_unserved_mw.sum() / 4),
                 "artificial_balance_mwh": float(diagnostics.artificial_balance_mw.sum() / 4),
                 "max_residual_mw": float(diagnostics.residual_mw.max())},
        "physical_borders": {name: _score(rows, FLOW_COLUMNS) for name, rows in physical.groupby(level="neighbour")},
        "market_borders": {name: _score(rows, models) for name, rows in zones.groupby(level="neighbour")},
        "total_belgian_net_export": _score(net, models),
        "matched_market_border_scores": _score(zones, models),
        "diagnostic_free_market_border_scores": _score(zones.loc[zones.index.get_level_values(TIMESTAMP).isin(clean)], models),
        "input_sha256": {str(path): _sha256(path) for path in source_paths},
    }
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        folder = Path(temp)
        tables = {"physical_borders.csv": physical, "market_borders.csv": zones,
                  "net_exports.csv": net, "grid_quarters.csv": diagnostics}
        for name, table in tables.items():
            table.to_csv(folder / name)
        summary["output_sha256"] = {name: _sha256(folder / name) for name in tables}
        (folder / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        for name in (*tables, "summary.json"):
            (folder / name).replace(output / name)
    return summary
