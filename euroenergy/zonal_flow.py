"""Meter a domestic bidding-zone cut after a regional DC redispatch replay."""

import hashlib
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from euroenergy.entsoe_schedule import API_URL, STEP, _exchange_periods
from euroenergy.grid import Grid, load_grid, physical_dispatch
from euroenergy.grid_zones import load_grid_with_country_assignments
from euroenergy.regional_grid import _nodal_allocation, _quarterly
from euroenergy.sources import GRID_FILES, _sha256
from euroenergy.zonal_comparison import _scores
from euroenergy.zonal_inputs import read_registry
from euroenergy.zonal_replay import _assign_grid


def _regional_inputs(folder, grid, country, areas, timeline):
    inside = grid.buses.index[grid.buses.country.eq(country)]
    first, second = (grid.branches[k].isin(inside) for k in ("bus0", "bus1"))
    cut = grid.branches.loc[first ^ second].copy()
    region = Grid(grid.buses.loc[inside], grid.branches.loc[first & second], grid.excluded)
    allocation = _nodal_allocation(grid, region.buses, areas).T.to_numpy()
    market = _quarterly(folder / "zonal_clearing.csv", timeline, "area", [
        "demand_mw", "unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw",
    ])
    offers = _quarterly(folder / "generation_dispatch.csv", timeline, "area",
                        ["generation_mw", "available_mw"], total=True)
    load = (market.demand_mw - market.unserved_mw)[areas].to_numpy() @ allocation
    extra = (market.unmodelled_generation_mw - market.unmodelled_absorption_mw)[areas].to_numpy() @ allocation
    generation = offers.generation_mw[areas].to_numpy() @ allocation
    headroom = (offers.available_mw - offers.generation_mw)[areas].clip(lower=0).to_numpy() @ allocation
    # Hold the market schedule fixed at each external border. Split parallel paths by nominal MW.
    terminal = cut.bus0.where(first, cut.bus1)
    local = terminal.map(grid.buses.area)
    remote = cut.bus1.where(first, cut.bus0).map(grid.buses.area)
    border = local.where(local < remote, remote) + "--" + remote.where(local < remote, local)
    share = cut.rating_mw / cut.rating_mw.groupby(border).transform("sum")
    trades = pd.read_csv(folder / "border_exchanges.csv", parse_dates=["utc_start"])
    domestic = trades.origin.isin(areas)
    rows = trades.loc[domestic ^ trades.destination.isin(areas)].copy()
    rows["import_mw"] = rows.simulated_exchange_mw.where(~rows.origin.isin(areas), -rows.simulated_exchange_mw)
    imports = rows.pivot(index="utc_start", columns="border", values="import_mw")
    if set(imports.columns) != set(border) or not imports.index.equals(timeline):
        raise ValueError("Market boundary schedules must match each physical cut and quarter")
    boundary = imports[border].to_numpy() * share.to_numpy()
    injection = generation + extra - load + boundary @ pd.get_dummies(terminal, dtype=float).reindex(
        columns=inside, fill_value=0,
    ).to_numpy()
    powers = np.stack((injection, headroom, generation, load), axis=1)
    if not np.isfinite(powers).all() or np.abs(injection.sum(axis=1)).max() > 1e-4:
        raise ValueError("Unbalanced or incomplete regional dispatch")
    excess = np.maximum(0, np.abs(boundary) - cut.rating_mw.to_numpy())
    excess_by_border = {}
    for key in sorted(set(border)):
        subset = border.eq(key).to_numpy()
        over = excess[:, subset].sum(axis=1)
        excess_by_border[key] = {
            "rating_sum_mw": float(cut.loc[subset, "rating_mw"].sum()),
            "quarter_hours_over_rating": int((over > 1e-5).sum()),
            "maximum_excess_mw": float(over.max()), "excess_mwh": float(over.sum() / 4),
        }
    return region, powers, excess.max(axis=1), excess_by_border


def _meter_and_schedule(folder, origin, destination, timeline):
    receipt = json.loads((folder / "source-receipt.json").read_bytes())
    if receipt["source"] != API_URL:
        raise ValueError("Unknown ENTSO-E validation archive source")
    if "files" in receipt:
        if receipt.get("usage") != "validation_only":
            raise ValueError("Use a separate validation archive")
        files = {f"{name}.xml": entry for name, entry in receipt["files"].items()}
    else:
        # Older archives list individual file records under series.
        files = {entry["file"]: entry for entry in receipt["series"]}
        if len(files) != len(receipt["series"]):
            raise ValueError("Repeated validation file in receipt")
    result = {}
    for kind in ("A11", "A09"):
        directions = []
        for a, b in ((origin, destination), (destination, origin)):
            name = f"{kind}-{a}-to-{b}.xml"
            raw = (folder / name).read_bytes()
            if files.get(name, {}).get("sha256") != hashlib.sha256(raw).hexdigest() or "issue" in files[name]:
                raise ValueError(f"Unverified validation archive file {name}")
            blocks = []
            for start, end, step, values in _exchange_periods(raw, a, b, kind):
                if kind == "A11" and step != STEP:
                    raise ValueError("Expected native quarter-hour meters")
                index = pd.date_range(start, end, freq=STEP, inclusive="left")
                blocks.append(pd.Series(np.repeat(values, step // STEP), index=index))
            series = pd.concat(blocks, verify_integrity=True).sort_index()
            if not series.index.equals(timeline) or not np.isfinite(series).all() or series.lt(0).any():
                raise ValueError(f"Incomplete or invalid directional observations in {name}")
            directions.append(series)
        result[kind] = directions[0] - directions[1]
    return result["A11"], result["A09"]


def _cut_signs(grid, origin, destination):
    a, b = (grid.branches[k].map(grid.buses.area) for k in ("bus0", "bus1"))
    sign = ((a.eq(origin) & b.eq(destination)).astype(int) - (a.eq(destination) & b.eq(origin)).astype(int))
    if not sign.any():
        raise ValueError("No crossing branches found for the validation cut")
    return sign.loc[sign.ne(0)]


def run_zonal_flow(replay_dir, grid_dir, registry, crosswalk, observations, origin, destination, output,
                   *, country_assignments=None):
    folder, grid_dir, output, observations = map(Path, (replay_dir, grid_dir, output, observations))
    if output.exists():
        raise ValueError("Supply a new output directory for the physical comparison")
    summary = json.loads((folder / "summary.json").read_bytes())
    spec, registry_hash = read_registry(registry)
    country, zones = spec["country"], spec["zones"]
    if origin not in zones or destination not in zones or origin == destination:
        raise ValueError("A domestic flow comparison requires two different registered bidding zones")
    start, end = pd.Timestamp(summary["start"]), pd.Timestamp(summary["end_exclusive"])
    calibration = pd.Timestamp(summary["calibration_start"])
    if not pd.Timestamp(spec["valid_from_utc"]) <= calibration < start < end <= pd.Timestamp(spec["valid_to_utc"]):
        raise ValueError("Replay dates are outside the declared geography")
    timeline = pd.date_range(start, end, freq=STEP, inclusive="left")
    if country_assignments:
        grid, correction = load_grid_with_country_assignments(grid_dir, country_assignments, calibration, end)
    else:
        grid, correction = load_grid(grid_dir), None
    if correction != summary.get("bus_country_assignments") or "hvdc_ratings_sha256" in summary:
        raise ValueError("Country corrections must match the replay and point-in-time rating overrides are unsupported")
    zonal_grid, assignments = _assign_grid(grid, grid_dir, crosswalk, spec, start, end)
    signed = _cut_signs(zonal_grid, origin, destination)
    evidence = assignments["electrical_terminals"]
    cut = zonal_grid.branches.loc[signed.index]
    verified = signed.loc[cut.bus0.isin(evidence) & cut.bus1.isin(evidence)]
    case = summary.get("zonal_reconstruction")
    if case and (case["registry_sha256"] != registry_hash or case["grid"] != assignments):
        raise ValueError("Physical comparison requires the market replay's registry and node assignments")
    region, powers, excess, by_border = _regional_inputs(
        folder, zonal_grid if case else grid, country, zones if case else [country], timeline,
    )
    started = perf_counter()
    rows = []
    unserved = pd.Series(0.0, index=region.buses.index)
    artificial = unserved.copy()
    for dispatch in powers:
        flows, buses = physical_dispatch(region, *dispatch, enforce_thermal=True)
        if (flows.abs() - region.branches.rating_mw).max() > 1e-5 or buses.balance_residual_mw.abs().max() > 1e-4:
            raise ValueError("Regional DC balance or branch limit violation")
        row = dict(model_mw=float(flows.loc[signed.index].dot(signed)),
                   residual_mw=buses.balance_residual_mw.abs().max(), unserved_mw=buses.unserved_mw.sum(),
                   artificial_mw=buses.unmodelled_injection_mw.sum() + buses.unmodelled_withdrawal_mw.sum(),
                   redispatch_mw=buses.up_mw.sum() + buses.down_mw.sum())
        if len(verified):
            row["confirmed_terminals_mw"] = float(flows.loc[verified.index].dot(verified))
        unserved += buses.unserved_mw / 4
        artificial += (buses.unmodelled_injection_mw + buses.unmodelled_withdrawal_mw) / 4
        rows.append(row)
    seconds = perf_counter() - started
    table = pd.DataFrame(rows, index=timeline)
    table.index.name = "utc_start"
    table["external_excess_mw"] = excess
    # Read the independent observations only after solving every interval.
    table["meter_mw"], table["published_day_ahead_mw"] = _meter_and_schedule(
        observations, origin, destination, timeline,
    )
    fields = [k for k in ("model_mw", "confirmed_terminals_mw", "published_day_ahead_mw") if k in table]
    feasible = table[["artificial_mw", "unserved_mw", "external_excess_mw"]].max(axis=1).le(1e-5)
    report = {
        "study": "regional_dc_with_fixed_simulated_external_schedules",
        "start": start.isoformat(), "end_exclusive": end.isoformat(), "quarters": len(timeline),
        "origin": origin, "destination": destination, "positive_direction": "origin_to_destination",
        "cut_branches": signed.to_dict(), "branches_with_two_confirmed_terminals": verified.to_dict(),
        "registry_sha256": registry_hash, "assignments": assignments,
        "observation_receipt_sha256": _sha256(observations / "source-receipt.json"),
        "replay_sha256": {name: _sha256(folder / name) for name in
                          ("summary.json", "border_exchanges.csv", "generation_dispatch.csv", "zonal_clearing.csv")},
        "grid_sha256": {name: _sha256(grid_dir / name) for name in GRID_FILES},
        "regional_solve_seconds": seconds,
        "max_residual_mw": float(table.residual_mw.max()),
        "external_excess_quarters": int((excess > 1e-5).sum()), "max_external_excess_mw": float(excess.max()),
        "external_limits": by_border, "feasible_regional_quarters": int(feasible.sum()),
        "unserved_mwh_by_bus": unserved[unserved.gt(1e-5)].sort_values(ascending=False).to_dict(),
        "artificial_mwh_by_bus": artificial[artificial.gt(1e-5)].sort_values(ascending=False).to_dict(),
        "artificial_mwh": float(table.artificial_mw.sum() / 4), "unserved_mwh": float(table.unserved_mw.sum() / 4),
        "redispatch_up_plus_down_mwh": float(table.redispatch_mw.sum() / 4),
        "meter_comparison_mw": {k: _scores(table.meter_mw, table[k]) for k in fields},
    }
    output.mkdir(parents=True, exist_ok=False)
    table.to_csv(output / "flows.csv")
    report["flows_sha256"] = _sha256(output / "flows.csv")
    (output / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return report
