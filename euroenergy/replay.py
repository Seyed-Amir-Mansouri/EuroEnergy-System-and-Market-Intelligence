"""Replay a European market window and trace one interval through the grid."""

import hashlib
import json
from dataclasses import asdict, replace
from io import BytesIO
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.alegro import BORDER as ALEGRO_BORDER, ROUTE as ALEGRO_ROUTE, AlegroRoutes
from euroenergy.clearing import Market
from euroenergy.flow_based import FlowBasedDomain
from euroenergy.grid import MARKET_AREA, apply_hvdc_ratings, bus_weights, load_grid, physical_dispatch
from euroenergy.history import OFFER_CASES, TIME_ZONES, load_history
from euroenergy.replay_archive import verify_replay_sources
from euroenergy.sources import _sha256, market_folder


PRICE_OUTPUT_COLUMNS = [
    "observed_price_eur_per_mwh", "simulated_price_eur_per_mwh", "utc_start",
    "observed_zone", "model_market_area", "native_minutes", "source_license", "geography_match",
    "diagnostic_interval",
]


def _quarter_hour(value):
    timestamp = pd.Timestamp(value)
    if timestamp.tzinfo is None or timestamp.utcoffset().total_seconds() != 0:
        raise ValueError(f"Expected an explicit UTC timestamp, got {value}")
    if timestamp != timestamp.floor("15min"):
        raise ValueError(f"Expected a quarter-hour boundary, got {value}")
    return timestamp.tz_convert("UTC")


def _grid_interval(grid, offers, cleared, available):
    weights = bus_weights(grid).reindex(grid.buses.index, fill_value=0)
    areas = grid.buses.area
    dispatch = cleared.dispatch.groupby(offers.area).sum()
    capacity = available.groupby(offers.area).sum()
    # Site demand and available generation are distributed by substation weight.
    # A missing area has zero scheduled injections and still carries transit flows.
    demand = cleared.areas.demand_mw - cleared.areas.unserved_mw
    load = (areas.map(demand).fillna(0) * weights).to_numpy()
    generation = (areas.map(dispatch).fillna(0) * weights).to_numpy()
    extra_supply = (areas.map(cleared.areas.unmodelled_generation_mw).fillna(0) * weights).to_numpy()
    extra_demand = (areas.map(cleared.areas.unmodelled_absorption_mw).fillna(0) * weights).to_numpy()
    injection = generation + extra_supply - load - extra_demand
    headroom = (capacity - dispatch).clip(lower=0)
    up_limit = (areas.map(headroom).fillna(0) * weights).to_numpy()
    baseline, base_bus = physical_dispatch(
        grid, injection, up_limit, generation, load, enforce_thermal=False,
    )
    constrained, constrained_bus = physical_dispatch(
        grid, injection, up_limit, generation, load, enforce_thermal=True,
    )
    branches = grid.branches.assign(
        area0=grid.branches.bus0.map(areas), area1=grid.branches.bus1.map(areas),
        unconstrained_flow_mw=baseline, constrained_flow_mw=constrained,
        unconstrained_loading_pct=100 * baseline.abs() / grid.branches.rating_mw,
        constrained_loading_pct=100 * constrained.abs() / grid.branches.rating_mw,
        unconstrained_excess_mw=(baseline.abs() - grid.branches.rating_mw).clip(lower=0),
        constrained_excess_mw=(constrained.abs() - grid.branches.rating_mw).clip(lower=0),
    )
    buses = grid.buses[["country", "area", "voltage", "x", "y"]].assign(
        demand_mw=load, market_generation_mw=generation,
        market_unmodelled_generation_mw=extra_supply, market_unmodelled_absorption_mw=extra_demand,
    ).join(base_bus.add_prefix("base_")).join(constrained_bus)
    return branches, buses


def _physical_exchanges(grid_branches, market_borders):
    output = market_borders.copy()
    crossings = grid_branches.loc[
        grid_branches.area0.notna() & grid_branches.area1.notna()
        & grid_branches.area0.ne(grid_branches.area1)
    ]
    for kind in ("unconstrained", "constrained"):
        ordered = crossings.area0 < crossings.area1
        sign = np.where(ordered, 1, -1)
        a = crossings.area0.where(ordered, crossings.area1)
        b = crossings.area1.where(ordered, crossings.area0)
        physical = crossings[f"{kind}_flow_mw"].mul(sign).groupby(a + "--" + b).sum()
        output[f"physical_{kind}_mw"] = physical
    return output


def _write_rows(path, rows):
    pd.concat(rows, ignore_index=True).to_csv(path, index=False)


def _day_ahead_exchange_overrides(path, corridors, timeline):
    raw = Path(path).read_bytes()
    rows = pd.read_csv(BytesIO(raw), usecols=["utc_start", "origin", "destination", "exchange_mw"],
                       dtype={"utc_start": "string", "origin": "string", "destination": "string"})
    if not rows.utc_start.str.endswith(("Z", "+00:00")).fillna(False).all():
        raise ValueError("Day-ahead exchange timestamps must explicitly use UTC")
    rows["utc_start"] = pd.to_datetime(rows.utc_start, format="ISO8601", utc=True)
    rows = rows.loc[rows.utc_start.ge(timeline[0]) & rows.utc_start.le(timeline[-1])]
    if rows.empty or not rows.utc_start.eq(rows.utc_start.dt.floor("15min")).all():
        raise ValueError("Day-ahead exchanges need quarter-hour rows in the replay window")
    directions = {}
    for border, line in corridors.iterrows():
        directions[line.origin, line.destination] = (border, 1)
        directions[line.destination, line.origin] = (border, -1)
    signed = [directions.get(pair) for pair in rows[["origin", "destination"]].itertuples(index=False, name=None)]
    if any(entry is None for entry in signed):
        raise ValueError("Day-ahead exchange endpoints must identify an existing market border")
    borders, signs = zip(*signed, strict=True)
    exchange = pd.to_numeric(rows.exchange_mw, errors="coerce").to_numpy(dtype=float)
    if not np.isfinite(exchange).all():
        raise ValueError("Day-ahead exchanges must be finite MW values")
    index = pd.MultiIndex.from_arrays([rows.utc_start, borders], names=["utc_start", "border"])
    if index.has_duplicates:
        raise ValueError("Day-ahead exchanges require exactly one row per border and quarter")
    schedules = pd.Series(exchange * signs, index=index).unstack().reindex(timeline)
    if schedules.isna().any().any():
        raise ValueError("Each supplied day-ahead border needs a schedule in every replay quarter")
    return schedules, {"sha256": hashlib.sha256(raw).hexdigest(), "borders": schedules.columns.tolist(),
                       "quarters_per_border": len(schedules)}


def run_replay(
    root, output, source_start, source_end, replay_start, replay_end, grid_timestamp=None, *,
    offer_case="reference", transfer_case="symmetric_peak", flow_based_domain=None, alegro_limits=None,
    hvdc_ratings=None, day_ahead_exchanges=None, bus_country_assignments=None,
    zone_registry=None, zonal_archive=None, zone_crosswalk=None, reservoir_price_proxy=False,
    settlement_markets=(), settlement_demand=False, danish_folder=None,
    swedish_transfer=False, swedish_hydro=False, italian_market=None, italian_production=False, italian_load=None,
    validate_prices=False, independent_inputs=False, planning_registry=None,
):
    start = _quarter_hour(replay_start)
    end = _quarter_hour(replay_end)
    first = _quarter_hour(source_start)
    last = _quarter_hour(source_end)
    if not first < start < end <= last:
        raise ValueError("Expected source_start < replay_start < replay_end <= source_end")
    selected = _quarter_hour(grid_timestamp) if grid_timestamp else min(
        start + pd.Timedelta(hours=12), end - pd.Timedelta(minutes=15),
    )
    if not start <= selected < end:
        raise ValueError("Grid timestamp must fall inside the replay period")
    timeline = pd.date_range(first, end, freq="15min", inclusive="left")
    panel = danish_inputs = None
    if independent_inputs:
        from euroenergy.independent_panel import select_panel

        if validate_prices or last != end:
            raise ValueError("Independent replay needs its own full source window, without the March price option")
        independent_window, load_panel = select_panel(timeline, start)
    if validate_prices:
        from euroenergy.replay_prices import END, TIMES, historical_panel

        if not timeline.equals(TIMES) or last != END:
            raise ValueError("The audited price archive covers only 16–29 March 2026 UTC")
    if (validate_prices or independent_inputs) and Path(output).exists() and any(Path(output).iterdir()):
        raise ValueError("Use an empty output directory for an audited historical replay")
    if zone_registry or settlement_markets or italian_market:
        from euroenergy.zonal_inputs import check_registry_portfolio, read_registry

        paths = ([zone_registry] if zone_registry else []) + [parts[0] for parts in settlement_markets]
        if italian_market:
            paths.append(italian_market[0])
        check_registry_portfolio([read_registry(path)[0] for path in paths], first, end)
    archive = market_folder(root, source_start, source_end)
    manifest = archive / "sources.json"
    inventory = None
    if manifest.exists() or validate_prices or independent_inputs:
        inventory = verify_replay_sources(root, source_start, source_end, separate_prices=independent_inputs)
    grid_dir = Path(root) / "grid"
    if bus_country_assignments is None:
        grid, country_provenance = load_grid(grid_dir), None
    else:
        from euroenergy.grid_zones import load_grid_with_country_assignments

        grid, country_provenance = load_grid_with_country_assignments(grid_dir, bus_country_assignments, first, end)
    assumptions = OFFER_CASES[offer_case]
    if independent_inputs and independent_window == "november":
        from euroenergy.danish_replay import november_denmark

        danish_inputs = november_denmark(root, archive, timeline)
    history = load_history(archive, grid, timeline, start, assumptions, transfer_case=transfer_case,
                           **({"danish_inputs": danish_inputs} if danish_inputs is not None else {}))
    if independent_inputs:
        panel = load_panel(root, timeline, start)
        # Only the preceding week is available to hydro calibration. Do not
        # pass any study prices to offer construction or market clearing.
        history = replace(history, prices=panel.price_series(calibration=True))
    zonal_provenance = None
    zonal_paths = (zone_registry, zonal_archive, zone_crosswalk)
    if reservoir_price_proxy or any(path is not None for path in zonal_paths):
        if not all(zonal_paths):
            raise ValueError("Provide the zone registry, zonal archive and zone crosswalk together")
        from euroenergy.zonal_replay import split_market

        history, grid, zonal_provenance = split_market(
            history, grid, grid_dir, *zonal_paths, timeline, assumptions, transfer_case,
            reservoir_price_proxy=reservoir_price_proxy,
        )
    splits = [zonal_provenance] if zonal_provenance else []
    if settlement_markets:
        from euroenergy.settlement_replay import allocate_market
        from euroenergy.zonal_inputs import read_zonal_archive

        schedules = {}
        if zonal_provenance:
            _, schedules, receipt = read_zonal_archive(zone_registry, zonal_archive, timeline)
            if receipt["source_receipt_sha256"] != zonal_provenance["source_receipt_sha256"]:
                raise ValueError("Zonal archive changed during the study")
            spec = zonal_provenance["registry"]
            zonal_provenance["assignment_by_bus"] = grid.buses.loc[grid.buses.country.eq(spec["country"]), "area"].to_dict()
        for paths in settlement_markets:
            history, grid, evidence = allocate_market(
                history, grid, grid_dir, *paths, timeline, transfer_case,
                settlement_demand=settlement_demand, danish_folder=danish_folder, schedules=schedules,
                swedish_transfer=swedish_transfer, swedish_hydro=swedish_hydro,
            )
            splits.append(evidence)
    if settlement_demand and not settlement_markets:
        raise ValueError("Settlement demand needs a settlement market")
    if (swedish_transfer or swedish_hydro) and not any(
        "offer_allocation" in s and s["registry"]["country"] == "SE" for s in splits
    ):
        raise ValueError("Swedish sensitivities need a Swedish settlement market")
    if danish_folder and not any("energinet_sha256" in s for s in splits):
        raise ValueError("Energinet production requires a Danish settlement allocation")
    dynamic = None
    if italian_market:
        from euroenergy.italian_replay import allocate_italy

        history, grid, evidence, dynamic = allocate_italy(
            history, grid, root, *italian_market, timeline, transfer_case,
            annual="ElectricityBySource" if italian_production else "GenerationPlants",
            load_basis=italian_load or "shares",
            independent_limits=panel.limits(history.demand.index, read_registry(italian_market[0])[0])
            if panel is not None else None,
        )
        splits.append(evidence)
    elif italian_production or italian_load:
        raise ValueError("Italian sensitivities require the Italian registry and crosswalk")
    identity = None
    if planning_registry is not None:
        from euroenergy.planning_identity import bind_replay, label_replay, read_identity

        identity = read_identity(planning_registry)
        assignment = bind_replay(identity, splits, first, end, history.demand.columns, history.corridors,
                                 panel=panel, corrections=country_provenance)
    physical_grid, rating_provenance = apply_hvdc_ratings(grid, hvdc_ratings, selected, selected + pd.Timedelta(minutes=15))
    routes = None
    corridors, positions = history.corridors, None
    scheduled, schedule_provenance = None, None
    if day_ahead_exchanges is not None:
        scheduled, schedule_provenance = _day_ahead_exchange_overrides(day_ahead_exchanges, corridors, history.demand.index)
        if alegro_limits is not None and ALEGRO_BORDER in scheduled:
            raise ValueError("Use either one day-ahead exchange or separate ALEGrO limits for the Belgium–Germany border")
        corridors = corridors.assign(fixed_trade=corridors.fixed_trade | corridors.index.isin(scheduled.columns))
    reported_corridors = corridors
    if alegro_limits is not None:
        routes = AlegroRoutes(alegro_limits, history.demand.index, corridors, history.demand.columns)
        corridors, positions = routes.corridors, routes.positions
    market = Market(history.demand.columns, history.offers, corridors, flow_based_positions=positions)
    domain = (
        FlowBasedDomain(flow_based_domain, history.demand.index, market.flow_based_areas)
        if flow_based_domain is not None else None
    )
    reverse = history.corridors.reverse_limit_mw.to_numpy()
    forward = history.corridors.forward_limit_mw.to_numpy()
    fixed = reported_corridors.fixed_trade.to_numpy(dtype=bool)
    if dynamic is not None:
        variable = reported_corridors.index.get_indexer(dynamic[0].columns)
        if (variable < 0).any() or fixed[variable].any():
            raise ValueError("Variable commercial limits require matching optimised borders")
    supplied = reported_corridors.index.isin(scheduled.columns) if scheduled is not None else np.zeros(len(fixed), dtype=bool)
    market_rows, border_rows, dispatch_rows = [], [], []
    flow_rows, route_rows, core_positions = [], [], []
    comparison = {}
    diagnostic_periods = set()
    latest = None
    for period, demand in history.demand.iterrows():
        available = history.available.loc[period]
        observed = history.reference_exchange.loc[period]
        fixed_schedule = observed.fillna(0).to_numpy()
        if scheduled is not None:
            fixed_schedule[supplied] = scheduled.loc[period, reported_corridors.index[supplied]]
        lower = np.where(fixed, fixed_schedule, -reverse)
        upper = np.where(fixed, fixed_schedule, forward)
        if dynamic is not None:
            lower[variable] = -dynamic[0].loc[period].to_numpy()
            upper[variable] = dynamic[1].loc[period].to_numpy()
        if routes is not None:
            lower, upper = routes.bounds(period, lower, upper)
        try:
            constraints = domain.at(period) if domain is not None else None
            cleared = market.clear(demand, available, lower, upper, flow_based=constraints)
        except ValueError as error:
            raise ValueError(f"{period.isoformat()}: {error}") from error
        if cleared.flow_based is not None:
            flow_rows.append(cleared.flow_based.assign(utc_start=period).reset_index())
        external = cleared.areas.unmodelled_generation_mw + cleared.areas.unmodelled_absorption_mw
        if external.gt(1e-5).any():
            diagnostic_periods.add(period)
        market_rows.append(cleared.areas.assign(
            utc_start=period, demand_interpolated=history.demand_imputed.loc[period],
            diagnostic_interval=period in diagnostic_periods,
        ).reset_index())
        border_count = len(history.corridors)
        border_report = reported_corridors.assign(
            utc_start=period, simulated_exchange_mw=cleared.exchanges,
            observed_exchange_mw=observed, lower_mw=lower[:border_count], upper_mw=upper[:border_count],
            fixed_trade_source=np.where(supplied, "supplied_day_ahead",
                                        np.where(fixed, np.where(observed.notna(), "observed", "assumed_zero"), "")),
        )
        if dynamic is not None:
            border_report.loc[dynamic[0].columns, ["reverse_limit_mw", "forward_limit_mw", "limit_mw"]] = (
                np.column_stack((-lower[variable], upper[variable], np.maximum(-lower[variable], upper[variable])))
            )
        if routes is not None:
            component_indices = [routes.border_index, -1]
            component_exchanges = cleared.exchanges.loc[[ALEGRO_BORDER, ALEGRO_ROUTE]].to_numpy()
            route_rows.append(pd.DataFrame({
                "utc_start": period, "route": ["other", ALEGRO_ROUTE],
                "simulated_exchange_mw": component_exchanges,
                "lower_mw": lower[component_indices], "upper_mw": upper[component_indices],
            }))
            reverse_limit = -lower[component_indices].sum()
            forward_limit = upper[component_indices].sum()
            border_report.loc[ALEGRO_BORDER, [
                "simulated_exchange_mw", "lower_mw", "upper_mw", "reverse_limit_mw", "forward_limit_mw", "limit_mw",
            ]] = (
                component_exchanges.sum(), -reverse_limit, forward_limit,
                reverse_limit, forward_limit, max(reverse_limit, forward_limit),
            )
            border_report.loc[ALEGRO_BORDER, "capacity_basis"] = "supplied_separate_route_limits"
            core_positions.append(
                market.flow_based_net_positions(cleared.exchanges).rename_axis("area").reset_index().assign(utc_start=period)
            )
        border_rows.append(border_report.reset_index())
        dispatch_rows.append(history.offers.assign(
            utc_start=period, generation_mw=cleared.dispatch, available_mw=available,
        ).reset_index())
        comparison[period] = cleared.areas.simulated_price_eur_per_mwh
        if period == selected:
            latest = cleared, available, border_rows[-1].set_index("border")
    if latest is None:
        raise ValueError("No market result was available for the grid interval")
    cleared, available, market_borders = latest
    branches, buses = _grid_interval(physical_grid, market.offers, cleared, available)
    # These observations are used only after solving every interval.
    if panel is not None:
        updated, coverage, native_prices, price_evidence = panel.observations(history.coverage)
        history = replace(history, prices=updated, coverage=coverage)
    elif validate_prices:
        updated, coverage, native_prices, price_evidence = historical_panel(
            root, history.prices, history.coverage, timeline,
        )
        history = replace(history, prices=updated, coverage=coverage)
    observed_rows = []
    simulated = pd.DataFrame.from_dict(comparison, orient="index")
    observed_to_area = {}
    for entry in history.coverage.itertuples():
        for zone in entry.price_series.split("|"):
            if zone:
                relationship = "aggregated_area_proxy" if entry.subzone_prices_use_area_proxy else "same_area"
                if zone == "IE(SEM)":
                    relationship = "partial_area_proxy"
                observed_to_area[zone] = entry.model_market_area, relationship
    for zone, (series, native, license_info) in history.prices.items():
        area, relationship = observed_to_area.get(zone, (None, "unmapped_zone"))
        report = pd.DataFrame({
            "observed_price_eur_per_mwh": series.reindex(simulated.index),
            "simulated_price_eur_per_mwh": simulated[area] if area in simulated else np.nan,
        })
        observed_rows.append(report.assign(
            utc_start=simulated.index, observed_zone=zone, model_market_area=area,
            native_minutes=native, source_license=license_info, geography_match=relationship,
            diagnostic_interval=simulated.index.isin(diagnostic_periods),
        ))

    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    zonal = pd.concat(market_rows, ignore_index=True)
    area_timezone = {MARKET_AREA.get(k, k): f"Europe/{v}" for k, v in TIME_ZONES.items()}
    for allocation in splits:
        spec = allocation["registry"]
        area_timezone.update(dict.fromkeys(spec["zones"], spec["delivery_timezone"]))
    zonal["delivery_timezone"] = zonal.area.map(area_timezone)
    zonal["local_delivery_start"] = [
        stamp.tz_convert(zone).isoformat()
        for stamp, zone in zip(zonal.utc_start, zonal.delivery_timezone, strict=True)
    ]
    borders = pd.concat(border_rows, ignore_index=True)
    if identity is not None:
        label_replay(zonal, "area", identity)
        for endpoint in ("origin", "destination"):
            label_replay(borders, endpoint, identity, endpoint + "_")
        for frame in dispatch_rows:
            label_replay(frame, "area", identity)
    zonal.to_csv(output / "zonal_clearing.csv", index=False)
    borders.to_csv(output / "border_exchanges.csv", index=False)
    _write_rows(output / "generation_dispatch.csv", dispatch_rows)
    observations = pd.concat(observed_rows, ignore_index=True) if observed_rows else pd.DataFrame(
        columns=PRICE_OUTPUT_COLUMNS,
    )
    observations.to_csv(output / "price_comparison.csv", index=False)
    history.coverage.to_csv(output / "coverage.csv", index=False)
    branches.assign(utc_start=selected).to_csv(output / "grid_branches.csv")
    buses.assign(utc_start=selected).to_csv(output / "grid_redispatch.csv")
    _physical_exchanges(branches, market_borders).to_csv(output / "grid_borders.csv")
    priced = observations.loc[observations.diagnostic_interval.eq(False)]
    price_errors = (priced.simulated_price_eur_per_mwh - priced.observed_price_eur_per_mwh).abs()
    same_area_errors = price_errors.loc[priced.geography_match.eq("same_area")]
    free_exchange = borders.loc[~borders.fixed_trade.astype(bool)]
    exchange_errors = (free_exchange.simulated_exchange_mw - free_exchange.observed_exchange_mw).abs()
    market_unserved = zonal.groupby("area").unserved_mw.sum() / 4
    manifest_sha256 = hashlib.sha256(manifest.read_bytes()).hexdigest() if manifest.is_file() else None
    summary = {
        "study": "historical_reconstruction",
        **rating_provenance,
        "offer_case": offer_case, "offer_assumptions": asdict(assumptions), "transfer_case": transfer_case,
        "start": start.isoformat(), "end_exclusive": end.isoformat(),
        "calibration_start": first.isoformat(), "input_archive_end_exclusive": last.isoformat(),
        "market_input_manifest_sha256": manifest_sha256,
        "grid_interval": selected.isoformat(), "replay_intervals": len(market_rows),
        "market_areas": list(market.areas), "market_corridors": len(history.corridors),
        "interpolated_market_demand_intervals": int(history.demand_imputed.to_numpy().sum()),
        "market_diagnostic_intervals": len(diagnostic_periods),
        "market_unmodelled_balance_mwh": float(
            (zonal.unmodelled_generation_mw.sum() + zonal.unmodelled_absorption_mw.sum()) / 4
        ),
        "network_countries": sorted(grid.buses.country.dropna().unique()),
        "network_buses": len(grid.buses), "network_branches": len(branches),
        "excluded_network_branches": grid.excluded,
        "observed_price_zones": len(observed_rows),
        "excluded_price_units": history.excluded_price_units,
        "matched_price_intervals": int(price_errors.count()),
        "mean_absolute_price_error_eur_per_mwh": float(price_errors.mean()) if price_errors.count() else None,
        "same_area_price_intervals": int(same_area_errors.count()),
        "same_area_price_mae_eur_per_mwh": float(same_area_errors.mean()) if same_area_errors.count() else None,
        "matched_free_exchange_intervals": int(exchange_errors.count()),
        "free_exchange_mae_mw": float(exchange_errors.mean()) if exchange_errors.count() else None,
        "market_balance_max_abs_mw": float(zonal.balance_residual_mw.abs().max()),
        "grid_balance_max_abs_mw": float(buses.balance_residual_mw.abs().max()),
        "market_unserved_mwh": float(market_unserved.sum()),
        "market_unserved_mwh_by_area": market_unserved.loc[market_unserved.gt(1e-5)].to_dict(),
        "unconstrained_overloaded_branches": int(branches.unconstrained_excess_mw.gt(1e-5).sum()),
        "constrained_overloaded_branches": int(branches.constrained_excess_mw.gt(1e-5).sum()),
        "grid_up_mw": float(buses.up_mw.sum()), "grid_down_mw": float(buses.down_mw.sum()),
        "grid_unserved_mw": float(buses.unserved_mw.sum()),
        "grid_unmodelled_mw": float(buses.unmodelled_injection_mw.sum() + buses.unmodelled_withdrawal_mw.sum()),
    }
    if inventory is not None:
        if manifest_sha256 != inventory["manifest_sha256"]:
            raise ValueError("The archived source manifest changed during replay")
        audit_path = output / "base_sources.json"
        audit_path.write_text(json.dumps(inventory, indent=2, allow_nan=False, sort_keys=True) + "\n", encoding="utf-8")
        summary["base_sources_sha256"] = _sha256(audit_path)
    if danish_inputs is not None:
        summary["danish_replacement"] = danish_inputs[1]
    if validate_prices or independent_inputs:
        price_path = output / "native_prices.csv"
        native_prices.to_csv(price_path, index=False)
        summary["price_panel"] = {**price_evidence, "native_prices_sha256": _sha256(price_path)}
    if country_provenance is not None:
        summary["bus_country_assignments"] = country_provenance
    if identity is not None:
        summary["planning_assignment"] = assignment
    if splits:
        summary["zonal_reconstruction"] = splits[0]
    if len(splits) > 1:
        summary["additional_zonal_reconstructions"] = splits[1:]
    if schedule_provenance is not None:
        summary["day_ahead_exchange_overrides"] = schedule_provenance
    if domain is not None:
        flows = pd.concat(flow_rows, ignore_index=True)
        flows.to_csv(output / "flow_based_constraints.csv", index=False)
        summary["flow_based_domain"] = {
            "sha256": domain.sha256,
            "constraint_periods": len(flows),
            "binding_constraint_periods": int(flows.slack_mw.abs().le(1e-5).sum()),
            "max_violation_mw": max(0.0, float(-flows.slack_mw.min())),
        }
    if routes is not None:
        _write_rows(output / "alegro_transfers.csv", route_rows)
        _write_rows(output / "core_net_positions.csv", core_positions)
        summary["alegro_route_limits"] = {
            "sha256": routes.sha256, "route_periods": len(route_rows),
            "positions": market.flow_based_areas.tolist(),
        }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
