"""Meter a domestic bidding-zone cut after a regional DC redispatch replay."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd
from scipy import sparse

from euroenergy.entsoe_schedule import API_URL, STEP, _exchange_periods
from euroenergy.grid import Grid, load_grid, physical_dispatch
from euroenergy.grid_zones import load_grid_with_country_assignments
from euroenergy.regional_grid import _nodal_allocation, _quarterly
from euroenergy.settlement_replay import great_belt_observations
from euroenergy.sources import GRID_FILES, _sha256
from euroenergy.svk_meter import SOURCE as SVK_SOURCE, meter_series
from euroenergy.zonal_comparison import _scores
from euroenergy.zonal_inputs import read_registry
from euroenergy.zonal_replay import _assign_grid


EXTERIOR = "__regional_exterior__"


@dataclass(frozen=True)
class _Boundary:
    border: pd.Series
    targets: np.ndarray
    schedule_excess: np.ndarray
    limits: dict
    excluded_paths: dict
    spatial_report: dict | None = None

    def anchor(self, region):
        # Equivalent branches are oriented from the exterior into the region.
        positions = region.branches.index.get_indexer(self.border.index)
        if (positions < 0).any() or not region.branches.iloc[positions].bus0.eq(EXTERIOR).all():
            raise ValueError("Missing or incorrectly oriented equivalent branch")
        n = len(positions)
        return sparse.csc_matrix((np.ones(n), (np.arange(n), positions)), shape=(n, len(region.branches)))

    def changes(self, flows, quarter):
        delta = flows.loc[self.border.index] - self.targets[quarter]
        if abs(delta.sum()) > 1e-4:
            raise ValueError("The exterior equivalent changed the scheduled national net exchange")
        return delta


def _regional_inputs(folder, grid, country, areas, timeline, *, preserve_net=False, exclude_isolated=False,
                     extra_transit=(), spatial=None):
    inside = grid.buses.index[grid.buses.country.eq(country) | grid.buses.index.isin(extra_transit)]
    first, second = (grid.branches[k].isin(inside) for k in ("bus0", "bus1"))
    cut = grid.branches.loc[first ^ second].copy()
    region = Grid(grid.buses.loc[inside], grid.branches.loc[first & second], grid.excluded)
    excluded = {}
    if exclude_isolated:
        # A boundary-only node cannot carry imports into the domestic grid.
        # Keep the entire market exchange. The inventory check below requires a
        # remaining route for every border, including zero-flow schedules.
        connected = set(region.branches.bus0).union(region.branches.bus1)
        endpoint = cut.bus0.where(first, cut.bus1)
        isolated = ~endpoint.isin(connected)
        excluded = {k: {"bus": endpoint[k], "rating_mw": float(cut.at[k, "rating_mw"])}
                    for k in cut.index[isolated]}
        cut = cut.loc[~isolated]
    allocation = _nodal_allocation(region if exclude_isolated else grid, region.buses, areas).T.to_numpy()
    market = _quarterly(folder / "zonal_clearing.csv", timeline, "area", [
        "demand_mw", "unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw",
    ])
    offers = _quarterly(folder / "generation_dispatch.csv", timeline, "area",
                        ["generation_mw", "available_mw"], total=True)
    load = (market.demand_mw - market.unserved_mw)[areas].to_numpy() @ allocation
    extra = (market.unmodelled_generation_mw - market.unmodelled_absorption_mw)[areas].to_numpy() @ allocation
    generation = offers.generation_mw[areas].to_numpy() @ allocation
    headroom = (offers.available_mw - offers.generation_mw)[areas].clip(lower=0).to_numpy() @ allocation
    spatial_report = None
    if spatial is not None:
        from euroenergy.norwegian_spatial import redistribute
        spatial_report = redistribute(spatial, region.buses, areas, allocation, load, generation, headroom)
    # Split the scheduled exchange across parallel paths by nominal MW.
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
    injection = generation + extra - load
    if preserve_net:
        # The exterior is a balancing equation for the scheduled net imports.
        # No exterior generation, demand or redispatch is available.
        if EXTERIOR in grid.buses.index:
            raise ValueError("Reserved exterior bus ID already present")
        buses = region.buses.reindex([*inside, EXTERIOR])
        links = cut.assign(bus0=EXTERIOR, bus1=terminal, kind="boundary", susceptance_mw=np.nan)
        region = Grid(buses, pd.concat([region.branches, links], verify_integrity=True), grid.excluded)
        injection = np.column_stack((injection, boundary.sum(axis=1)))
        headroom, generation, load = (np.pad(q, ((0, 0), (0, 1))) for q in (headroom, generation, load))
    else:
        injection += boundary @ pd.get_dummies(terminal, dtype=float).reindex(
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
    return region, powers, _Boundary(border, boundary, excess.max(axis=1), excess_by_border, excluded, spatial_report)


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


def regional_market_grid(grid, zonal_grid, case, splits):
    """Keep local cut labels separate from adjacent markets' actual clearing areas."""
    market_grid = zonal_grid if case else grid
    for split in splits:
        if split is case:
            continue
        remote = split["registry"]
        nodes = market_grid.buses.index[market_grid.buses.country.eq(remote["country"])]
        mapping = pd.Series(split["assignment_by_bus"])
        if set(mapping.index) != set(nodes) or set(mapping) != set(remote["zones"]):
            raise ValueError("Incomplete adjacent zone mapping in regional flow inputs")
        mapped = market_grid.buses.copy()
        mapped.loc[nodes, "area"] = mapping
        market_grid = Grid(mapped, market_grid.branches, market_grid.excluded)
    return market_grid


def _prepare_regional_flow(folder, grid_dir, registry, crosswalk, origin, destination, *,
                           country_assignments=None, preserve_net=False, exclude_isolated=False,
                           norway_spatial=None, spatial_demand=None, spatial_hydro=False):
    """Reconstruct the physical inputs and signed cut without reading validation observations."""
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
    splits = ([summary["zonal_reconstruction"]] if "zonal_reconstruction" in summary else [])
    splits += summary.get("additional_zonal_reconstructions", [])
    case = next((s for s in splits if s["registry"]["country"] == country), None)
    if bool(norway_spatial) != bool(spatial_demand or spatial_hydro):
        raise ValueError("Supply both the Norwegian spatial folder and at least one allocation option")
    spatial = None
    if norway_spatial:
        if not case or country != "NO" or exclude_isolated:
            raise ValueError("Norwegian spatial inputs require NO1–NO5 and all original regional sites")
        from euroenergy.norwegian_spatial import load_spatial
        spatial = load_spatial(norway_spatial, zonal_grid, grid_dir, registry_hash, assignments, correction,
                               timeline, spatial_demand, spatial_hydro, folder / "generation_dispatch.csv")
    if case and (case["registry_sha256"] != registry_hash or case["grid"] != assignments):
        raise ValueError("Physical comparison requires the market replay's registry and node assignments")
    market_grid = regional_market_grid(grid, zonal_grid, case, splits)
    region, powers, boundary = _regional_inputs(
        folder, market_grid, country, zones if case else [country], timeline,
        preserve_net=preserve_net, exclude_isolated=exclude_isolated, spatial=spatial,
    )
    return region, powers, boundary, signed, verified, timeline, registry_hash, assignments


def run_zonal_flow(replay_dir, grid_dir, registry, crosswalk, observations, origin, destination, output,
                   *, country_assignments=None, preserve_net=False, exclude_isolated=False,
                   norway_spatial=None, spatial_demand=None, spatial_hydro=False):
    folder, grid_dir, output, observations = map(Path, (replay_dir, grid_dir, output, observations))
    if output.exists():
        raise ValueError("Supply a new output directory for the physical comparison")
    region, powers, boundary, signed, verified, timeline, registry_hash, assignments = _prepare_regional_flow(
        folder, grid_dir, registry, crosswalk, origin, destination, country_assignments=country_assignments,
        preserve_net=preserve_net, exclude_isolated=exclude_isolated, norway_spatial=norway_spatial,
        spatial_demand=spatial_demand, spatial_hydro=spatial_hydro,
    )
    start, end = timeline[0], timeline[-1] + STEP
    anchor = boundary.anchor(region) if preserve_net else None
    adjustments = []
    started = perf_counter()
    rows = []
    unserved = pd.Series(0.0, index=region.buses.index)
    artificial = unserved.copy()
    for quarter, dispatch in enumerate(powers):
        target = (anchor, boundary.targets[quarter]) if preserve_net else None
        flows, buses = physical_dispatch(region, *dispatch, enforce_thermal=True, border_anchor=target)
        if preserve_net:
            adjustments.append(boundary.changes(flows, quarter))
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
    table["external_excess_mw"] = 0.0 if preserve_net else boundary.schedule_excess
    if preserve_net:
        changes = pd.DataFrame(adjustments, index=timeline)
        by_border = changes.T.groupby(boundary.border).sum().T
        table["schedule_excess_mw"] = boundary.schedule_excess
        table["net_deviation_mw"] = changes.sum(axis=1)
        # A balanced movement of one MW from A to B has two MW absolute deviation.
        table["rerouted_path_mw"] = changes.abs().sum(axis=1) / 2
        table["rerouted_border_mw"] = by_border.abs().sum(axis=1) / 2
        for key in by_border:
            table[f"import_delta_mw_{key}"] = by_border[key]
    # Read the independent observations only after solving every interval.
    hourly = None
    receipt = observations / "source-receipt.json"
    if (origin, destination) == ("DK1", "DK2") and (observations / "ProductionConsumptionSettlement-week-limit500.receipt.json").exists():
        source = "https://api.energidataservice.dk/dataset/ProductionConsumptionSettlement"
        receipt = observations / "ProductionConsumptionSettlement-week-limit500.receipt.json"
        hourly, hashes = great_belt_observations(observations, timeline)
        hourly["model_mw"] = table.model_mw.resample("h").mean()
        scores = {k: _scores(hourly[k], hourly.model_mw) for k in ("west_mw", "east_mw")}
        comparison = {
            "meter_source": source, "metered_hours": len(hourly), "settlement_sha256": hashes,
            "mean_absolute_difference_between_ends_mw": float((hourly.west_mw - hourly.east_mw).abs().mean()),
            "meter_comparison_mw": scores,
        }
    elif json.loads(receipt.read_bytes())["source"] == SVK_SOURCE:
        table["meter_mw"] = meter_series(observations, origin, destination, timeline)
    else:
        table["meter_mw"], table["published_day_ahead_mw"] = _meter_and_schedule(
            observations, origin, destination, timeline,
        )
    if hourly is None:
        measured = table.meter_mw.notna()
        fields = [k for k in ("model_mw", "confirmed_terminals_mw", "published_day_ahead_mw") if k in table]
        comparison = {
            "meter_source": json.loads(receipt.read_bytes())["source"], "metered_quarters": int(measured.sum()),
            "missing_meter_start_utc": [t.isoformat() for t in timeline[~measured]],
            "meter_comparison_mw": {k: _scores(table.loc[measured, "meter_mw"], table.loc[measured, k]) for k in fields},
        }
    feasible = table[["artificial_mw", "unserved_mw", "external_excess_mw"]].max(axis=1).le(1e-5)
    report = {
        "study": ("regional_dc_with_fixed_national_net_exchange" if preserve_net else
                  "regional_dc_with_fixed_simulated_external_schedules"),
        "start": start.isoformat(), "end_exclusive": end.isoformat(), "quarters": len(timeline),
        "origin": origin, "destination": destination, "positive_direction": "origin_to_destination",
        "cut_branches": signed.to_dict(), "branches_with_two_confirmed_terminals": verified.to_dict(),
        "exclude_isolated_terminals": exclude_isolated, "excluded_boundary_paths": boundary.excluded_paths,
        "registry_sha256": registry_hash, "assignments": assignments,
        "observation_receipt_sha256": _sha256(receipt),
        "replay_sha256": {name: _sha256(folder / name) for name in
                          ("summary.json", "border_exchanges.csv", "generation_dispatch.csv", "zonal_clearing.csv")},
        "grid_sha256": {name: _sha256(grid_dir / name) for name in GRID_FILES},
        "regional_solve_seconds": seconds,
        "max_residual_mw": float(table.residual_mw.max()),
        "external_excess_quarters": int((table.external_excess_mw > 1e-5).sum()),
        "max_external_excess_mw": float(table.external_excess_mw.max()),
        "feasible_regional_quarters": int(feasible.sum()),
        "unserved_mwh_by_bus": unserved[unserved.gt(1e-5)].sort_values(ascending=False).to_dict(),
        "artificial_mwh_by_bus": artificial[artificial.gt(1e-5)].sort_values(ascending=False).to_dict(),
        "artificial_mwh": float(table.artificial_mw.sum() / 4), "unserved_mwh": float(table.unserved_mw.sum() / 4),
        "redispatch_up_plus_down_mwh": float(table.redispatch_mw.sum() / 4),
        **comparison,
    }
    if boundary.spatial_report is not None:
        report["norwegian_spatial"] = boundary.spatial_report
    if preserve_net:
        report["boundary_sensitivity"] = {
            "original_schedule_limits": boundary.limits,
            "objective": "minimum absolute path deviation at minimum redispatch",
            "maximum_net_deviation_mw": float(table.net_deviation_mw.abs().max()),
            "rerouted_path_mwh": float(table.rerouted_path_mw.sum() / 4),
            "rerouted_border_mwh": float(table.rerouted_border_mw.sum() / 4),
            "mean_absolute_border_change_mw": by_border.abs().mean().to_dict(),
            "peak_absolute_border_change_mw": by_border.abs().max().to_dict(),
        }
    else:
        report["external_limits"] = boundary.limits
    output.mkdir(parents=True, exist_ok=False)
    table.to_csv(output / "flows.csv")
    if hourly is not None:
        hourly.to_csv(output / "hourly_flows.csv")
        report["hourly_flows_sha256"] = _sha256(output / "hourly_flows.csv")
    report["flows_sha256"] = _sha256(output / "flows.csv")
    (output / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return report
