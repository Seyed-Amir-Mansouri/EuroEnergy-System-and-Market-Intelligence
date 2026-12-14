"""Export continuous UTC quarter-hour scenarios with rolling physical storage states."""

import csv
import gzip
import hashlib
import json
from collections import OrderedDict
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory, mkdtemp
from time import perf_counter
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import pandas as pd

from euroenergy.chronological import (
    ChronologicalMarket, CorridorEnergyBudget, DailyActivationLimit, DailyWeightedActivationLimit,
    CORRIDOR_BUDGET_TOLERANCE, DEMAND_RESPONSE_MIP_REL_GAP, HOURS, WEIGHTED_RESPONSE_HOURS_TOLERANCE,
)
from euroenergy.clearing import Market, VALUE_OF_LOST_LOAD
from euroenergy.day_ahead import _market_structure
from euroenergy.replay import _quarter_hour
from euroenergy.sources import _sha256


PER_DAY = 96
PER_WEEK = 7 * PER_DAY
PROFILE_LENGTHS = (1, 24, PER_DAY, PER_WEEK, 365 * 24, 366 * 24, 365 * PER_DAY, 366 * PER_DAY)
TERMINAL_VALUE_LENGTHS = (*PROFILE_LENGTHS, 365, 366)
TERMINAL_VALUE_FIELD = "reservoir_terminal_value_eur_per_mwh"
CONVERSION_FACTOR_FIELD = "conversion_factors"
EXPORTS = ("prices", "generation", "exchanges", "storage")
BALANCE_FIELDS = ("unmodelled_generation_mw", "unmodelled_absorption_mw")
WINDOW_FIELDS = ("price", "unserved", "generation", "exchange", "charge", "discharge", "energy", "spill", *BALANCE_FIELDS)
RESERVOIR_DEFICIT_FIELD = "reservoir_minimum_deficit_mwh"
MARKET_INPUT_FIELDS = ("demand", "available", "lower", "upper")
ARCHIVE_NAME = "scenario_windows.zip"
INDEX_NAME = "window_index.csv"
PROGRESS_NAME = "committed_window.json"
STORE_COLUMNS = [
    "area", "kind", "charge_mw", "discharge_mw", "energy_mwh", "initial_mwh",
    "charge_efficiency", "discharge_efficiency", "retained_value_eur_per_mwh",
    "cycling_cost_eur_per_mwh",
]
DATED_STORAGE_FIELDS = ("charge_limit_mw", "discharge_limit_mw", "minimum_energy_mwh", "maximum_energy_mwh")
STORAGE_ROUNDOFF_MWH = 1e-5
RESPONSE_TYPES = ("demand response", "administrative demand response")
STORAGE_CARRY_ROUNDOFF_MWH = 1e-4


def _scenario_market(config, cutoff):
    metadata = config["market"]
    areas, offers, corridors, _ = _market_structure(json.dumps(metadata), cutoff)
    if set(config["technology"]) != set(offers.index):
        raise ValueError("Provide a technology label for each supply offer")
    offers = offers.assign(price=0.0, technology=pd.Series(config["technology"]))
    market = Market(areas, offers, corridors, hydrogen_areas=metadata.get("hydrogen_areas", ()),
                    synthetic_fuel_areas=metadata.get("synthetic_fuel_areas", ()),
                    heat_areas=metadata.get("heat_areas", ()), conversion_links=metadata.get("conversion_links"),
                    variable_conversions=metadata.get("variable_conversions", ()),
                    directed_transfer_costs=metadata.get("directed_transfer_costs"))
    prosumer = metadata.get("prosumer_parent_areas", {})
    electric_areas = set(market.areas[market.electricity])
    if (not isinstance(prosumer, dict) or not prosumer.keys() <= electric_areas
            or any(not isinstance(parent, str) or parent not in electric_areas - prosumer.keys() for parent in prosumer.values())):
        raise ValueError("Prosumer nodes require distinct wholesale electricity parents")
    return market


def _carrier_energy_totals(data, columns):
    return {f"{field.removesuffix('_mw')}_mwh": float(data[field][:, columns].sum() * HOURS)
            for field in ("unserved", *BALANCE_FIELDS)}


def _additional_carriers(market):
    return {name: columns for name, columns in (
        ("hydrogen", market.hydrogen), ("synthetic_fuel", market.synthetic_fuel), ("heat", market.heat),
    ) if columns.any()}


def _synthetic_carbon_budget(config, market, start, end):
    settings = config.get("synthetic_fuel_carbon")
    if settings is None:
        return None
    year, tonnes, rates = (settings[name] for name in ("year", "limit_tonnes", "tonnes_per_mwh_by_corridor"))
    if (type(year) is not int or start != pd.Timestamp(year=year, month=1, day=1, tz="UTC")
            or end > pd.Timestamp(year=year + 1, month=1, day=1, tz="UTC")):
        raise ValueError("A synthetic fuel carbon budget requires a case starting on 1 January of its UTC planning year")
    origin = market.areas.get_indexer(market.corridors.origin)
    destination = market.areas.get_indexer(market.corridors.destination)
    columns = np.flatnonzero(market.hydrogen[origin] & market.synthetic_fuel[destination])
    names = market.corridors.index[columns]
    if (not len(columns) or set(rates) != set(names) or not np.isfinite(tonnes) or tonnes < 0
            or any(not np.isfinite(rate) or rate <= 0 for rate in rates.values())):
        raise ValueError("A synthetic fuel carbon budget requires positive rates for all hydrogen synthesis links")
    return CorridorEnergyBudget(float(tonnes), tuple(columns), tuple(rates[name] for name in names))


def _stores(config):
    records = {name: {"cycling_cost_eur_per_mwh": 0.0, **store} for name, store in config.items()}
    rows = pd.DataFrame.from_dict(records, orient="index", columns=STORE_COLUMNS).rename_axis("store")
    numbers = STORE_COLUMNS[2:]
    rows[numbers] = rows[numbers].astype(float)
    if (not rows.kind.isin(["battery", "reservoir"]).all() or not np.isfinite(rows[numbers].to_numpy(dtype=float)).all()
            or rows[numbers].lt(0).to_numpy().any() or rows.energy_mwh.le(0).any()
            or rows.initial_mwh.gt(rows.energy_mwh).any()
            or not rows[["charge_efficiency", "discharge_efficiency"]].gt(0).to_numpy().all()
            or rows[["charge_efficiency", "discharge_efficiency"]].gt(1).to_numpy().any()):
        raise ValueError("Invalid storage types, efficiencies, power limits, or reservoir energy bounds")
    return rows


def _profiles(config, fields, lengths=PROFILE_LENGTHS):
    profiles = {}
    for label, inputs in config.items():
        if set(inputs) != set(fields):
            raise ValueError(f"{label}: each profile needs all scenario input fields")
        series = []
        for field, identifiers in fields.items():
            values = inputs[field]
            if set(values) != set(identifiers):
                raise ValueError(f"{label}: {field} must cover the declared market entities")
            columns = []
            for name in identifiers:
                vector = np.atleast_1d(np.asarray(values[name], dtype=float))
                if vector.ndim != 1 or len(vector) not in lengths or not np.isfinite(vector).all():
                    raise ValueError(f"{label}: invalid profile length or value for {field} {name}")
                columns.append(vector)
            series.append(columns)
        profiles[label] = series
    return profiles


def _variable_conversion_profiles(config, market):
    declared = config.get("conversion_factors_by_profile", {})
    if not market.variable_columns.size and not declared:
        return {}
    if declared.keys() != config["profiles"].keys() or not market.variable_columns.size:
        raise ValueError("Provide conversion factors for every phase profile of a market with variable links")
    fields = {CONVERSION_FACTOR_FIELD: market.corridors.index[market.variable_columns]}
    profiles = _profiles({label: {CONVERSION_FACTOR_FIELD: values} for label, values in declared.items()}, fields)
    if any((series <= 0).any() for (vectors,) in profiles.values() for series in vectors):
        raise ValueError("Heat pump conversion factors must be positive")
    return profiles


def _terminal_water_profiles(declared, profiles, stores):
    reservoir_ids = set(stores.index[stores.kind.eq("reservoir")])
    if (not isinstance(declared, dict) or declared.keys() - profiles.keys()
            or any(not isinstance(overrides, dict) or overrides.keys() - reservoir_ids
                   for overrides in declared.values())):
        raise ValueError("Terminal water values require a known profile and reservoir")
    default_values = stores.retained_value_eur_per_mwh.to_dict()
    values = _profiles({
        label: {TERMINAL_VALUE_FIELD: default_values | overrides} for label, overrides in declared.items()
    }, {TERMINAL_VALUE_FIELD: stores.index}, TERMINAL_VALUE_LENGTHS)
    if any((vector < 0).any() for (vectors,) in values.values() for vector in vectors):
        raise ValueError("Terminal water values must be nonnegative")
    return values, any(len(vector) > 1 for (vectors,) in values.values() for vector in vectors)


def _apply_variants(config, variants):
    if len(set(variants)) != len(variants):
        raise ValueError("A scenario variant can be selected once")
    fixed_relief = {}
    for label in variants:
        changes = config["variants"][label]
        if changes.keys() - {"profile_factors", "storage_factors", "fixed_schedule_relief_mw"}:
            raise ValueError(f"{label}: unknown scenario variant fields")
        for border, directions in changes.get("fixed_schedule_relief_mw", {}).items():
            if border not in config["market"]["corridors"] or not isinstance(directions, dict):
                raise ValueError(f"{label}: fixed schedule relief needs a named corridor and direction limits")
            limits = fixed_relief.setdefault(border, {})
            for direction, amount in directions.items():
                if (direction not in {"forward", "reverse"} or isinstance(amount, bool)
                        or not isinstance(amount, (int, float)) or not np.isfinite(amount) or amount < 0):
                    raise ValueError(f"{label}: fixed schedule relief for {border} needs forward or reverse, in nonnegative MW")
                limits[direction] = limits.get(direction, 0.0) + amount
                if not np.isfinite(limits[direction]):
                    raise ValueError(f"{label}: combined fixed schedule relief must be finite for {border}")
        for field, names in changes.get("profile_factors", {}).items():
            for name, factor in names.items():
                if not np.isfinite(factor) or factor < 0:
                    raise ValueError(f"{label}: profile factors must be finite and nonnegative")
                for profile in config["profiles"].values():
                    scaled = np.asarray(profile[field][name]) * factor
                    profile[field][name] = scaled.tolist()
        for store, limits in changes.get("storage_factors", {}).items():
            for field, factor in limits.items():
                if (field not in {"charge_mw", "discharge_mw", "energy_mwh", "initial_mwh"}
                        or not np.isfinite(factor) or factor < 0):
                    raise ValueError(f"{label}: invalid storage capacity adjustment")
                config["storage"][store][field] *= factor
                dated_fields = {"charge_mw": DATED_STORAGE_FIELDS[:1], "discharge_mw": DATED_STORAGE_FIELDS[1:2],
                                "energy_mwh": DATED_STORAGE_FIELDS[2:]}
                for profile in config["profiles"].values():
                    for dated_field in dated_fields.get(field, ()):
                        if dated_field in profile:
                            profile[dated_field][store] = (np.asarray(profile[dated_field][store]) * factor).tolist()
    return fixed_relief


def _relax_fixed_schedules(lower, upper, columns, forward_relief, reverse_relief):
    """Widen a fixed schedule toward zero while preserving its original direction and maximum flow."""
    low, high = lower[:, columns], upper[:, columns]
    fixed = low == high
    lower[:, columns] = np.where(fixed & (low > 0), np.maximum(0, low - forward_relief), low)
    upper[:, columns] = np.where(fixed & (high < 0), np.minimum(0, high + reverse_relief), high)


def _timeline_profiles(phases, profiles, timeline):
    boundaries = pd.DatetimeIndex([_quarter_hour(phase["from_utc"]) for phase in phases])
    if not len(boundaries) or not boundaries.is_monotonic_increasing or not boundaries.is_unique or boundaries[0] > timeline[0]:
        raise ValueError("Scenario phases must have increasing dates and cover the first delivery period")
    monthly = []
    for phase in phases:
        labels = phase["profiles_by_month"]
        if len(labels) != 12 or not all(label in profiles for label in labels):
            raise ValueError("Each phase needs twelve known profile names in month order")
        monthly.append(labels)
    phase_index = boundaries.searchsorted(timeline, side="right") - 1
    names = np.asarray(monthly, dtype=object)[phase_index, timeline.month.to_numpy() - 1]
    return names


def _storage_interpolation(phases, timeline):
    boundaries = pd.DatetimeIndex([_quarter_hour(phase["from_utc"]) for phase in phases])
    current = boundaries.searchsorted(timeline, side="right") - 1
    following = np.minimum(current + 1, len(phases) - 1)
    month = timeline.month.to_numpy() - 1
    next_profiles = np.asarray([phase["profiles_by_month"] for phase in phases], dtype=object)[following, month]
    start = boundaries.asi8[current]
    duration = boundaries.asi8[following] - boundaries.asi8[current]
    power_elapsed = timeline.floor("h").asi8 - start
    # Energy limits apply at quarter ends and change continuously between planning anchors.
    energy_elapsed = timeline.asi8 + pd.Timedelta(minutes=15).value - start
    weights = tuple(np.clip(np.divide(elapsed, duration, where=duration > 0, out=np.zeros(len(timeline))), 0, 1)
                    for elapsed in (power_elapsed, energy_elapsed))
    return next_profiles, weights


def _profile_clocks(timeline, *, annual_days=False):
    hour = timeline.hour.to_numpy()
    quarter = hour * 4 + timeline.minute.to_numpy() // 15
    day = timeline.dayofyear.to_numpy() - 1
    leap = timeline.is_leap_year
    past_feb = timeline.month.to_numpy() > 2
    leap_day = (timeline.month.to_numpy() == 2) & (timeline.day.to_numpy() == 29)
    annual_365 = (day - (leap & (past_feb | leap_day))) * PER_DAY + quarter
    annual_366 = (day + (~leap & past_feb)) * PER_DAY + quarter
    clocks = {1: np.zeros(len(timeline), dtype=int), 24: hour, PER_DAY: quarter,
              PER_WEEK: timeline.dayofweek.to_numpy() * PER_DAY + quarter,
              365 * 24: annual_365 // 4, 366 * 24: annual_366 // 4,
              365 * PER_DAY: annual_365, 366 * PER_DAY: annual_366}
    if annual_days:
        clocks.update({365: annual_365 // PER_DAY, 366: annual_366 // PER_DAY})
    return clocks


def _slice_inputs(indices, names, profiles, clocks):
    n = len(indices)
    first = next(iter(profiles.values()))
    values = [np.empty((n, len(columns))) for columns in first]
    labels = names[indices]
    for label in dict.fromkeys(labels):
        matching = labels == label
        physical_indices = indices[matching]
        for field, columns in enumerate(profiles[label]):
            for column, vector in enumerate(columns):
                values[field][matching, column] = vector[clocks[len(vector)][physical_indices]]
    return values


def _storage_minimum_envelope(profiles, names, clocks, timeline, stores, interpolation=None, soft_stores=()):
    """Reserve enough energy to make future dated minima reachable at the maximum filling rate."""
    grouped = {label: np.flatnonzero(names == label) for label in dict.fromkeys(names)}
    next_groups, weights = ({}, None)
    if interpolation is not None:
        next_names, weights = interpolation
        next_groups = {label: np.flatnonzero(next_names == label) for label in dict.fromkeys(next_names)}
    required = np.zeros((len(names), len(stores)))
    for column, (store, asset) in enumerate(stores.iterrows()):
        if store in soft_stores:
            continue
        # Input field order follows _slice_inputs: six market/inflow fields, then the four limits.
        indices = (5, 6, 8, 9)
        if not any(profiles[label][8][column].max() > 0 for label in grouped.keys() | next_groups.keys()):
            continue
        inflow, charge, minimum, maximum = values = np.empty((4, len(names)))
        for label, rows in grouped.items():
            for output, field in zip(values, indices, strict=True):
                vector = profiles[label][field][column]
                output[rows] = vector[clocks[len(vector)][rows]]
        for label, rows in next_groups.items():
            for output, field in zip(values, indices, strict=True):
                vector = profiles[label][field][column]
                weight = weights[int(field >= 8)]
                output[rows] += weight[rows] * (vector[clocks[len(vector)][rows]] - output[rows])
        total_fill = np.cumsum(HOURS * (inflow + charge * asset.charge_efficiency))
        future_minimum = np.maximum.accumulate((minimum - total_fill)[::-1])[::-1] + total_fill
        future_minimum = np.maximum(future_minimum, minimum)
        impossible = np.flatnonzero(future_minimum > maximum + STORAGE_ROUNDOFF_MWH)
        if impossible.size:
            time = timeline[impossible[0]].isoformat()
            raise ValueError(f"{time}: {store} cannot reach a future storage minimum within its charging and inflow limits")
        required[:, column] = np.minimum(future_minimum, maximum)
    return required


def _reconcile_storage_roundoff(minimum, maximum, inflow, charge, initial, efficiency,
                                *, tolerance=STORAGE_CARRY_ROUNDOFF_MWH):
    """Keep the incoming state exact and reconcile sub-tolerance differences in reachable lower bounds."""
    total_fill = np.cumsum(HOURS * (inflow + charge * efficiency), axis=0)
    remaining = np.minimum(np.minimum.accumulate(maximum - total_fill, axis=0), initial)
    reachable = np.minimum(remaining + total_fill, maximum)
    discrepancy = minimum - reachable
    binary_margin = 8 * np.spacing(np.maximum(np.abs(minimum), np.abs(reachable)))
    correction = (discrepancy > 0) & (discrepancy <= tolerance + 8 * binary_margin)
    if not correction.any():
        return 0.0
    before = minimum[correction].copy()
    minimum[correction] = np.maximum(0, reachable[correction] - binary_margin[correction])
    return float((before - minimum[correction]).max())


def _solve_identical_hours(optimizer, arrays, initial, storage_bounds, reservoir_targets=None, terminal_value=None,
                           daily_activation_limits=(), certify_demand_response_with_lp=False,
                           daily_weighted_activation_limits=(), corridor_budget=None, conversion_factors=None):
    """Use an hourly LP bound when the dispatch expands into feasible quarters."""
    quarters = 4
    periods = len(arrays[0])
    bounds = storage_bounds or ()
    dated_factors = (conversion_factors,) if conversion_factors is not None else ()
    if periods % quarters or any(
        not np.array_equal(values, np.repeat(values[::quarters], quarters, axis=0))
        for values in (*arrays, *bounds[:2], *dated_factors)
    ):
        return None
    hourly_bounds = None
    if bounds:
        charge, discharge, minimum, maximum = bounds
        # End-of-hour energy limits relax the intermediate quarter-hour limits.
        hourly_bounds = [charge[::quarters], discharge[::quarters], minimum[quarters - 1::quarters], maximum[quarters - 1::quarters]]
    hourly_targets = None
    if reservoir_targets is not None:
        target, penalty = reservoir_targets
        if np.any(target.reshape(-1, quarters, len(initial))[:, :-1]):
            return None
        hourly_penalty = penalty[quarters - 1::quarters] if penalty.ndim == 2 else penalty
        hourly_targets = target[quarters - 1::quarters], hourly_penalty
    hourly_limits = ()
    if certify_demand_response_with_lp and all(
        limit.start % quarters == limit.stop % quarters == limit.quarters % quarters == 0
        for limit in daily_activation_limits
    ):
        # Even if the original dispatch switches within an hour, averaging it satisfies
        # the hourly fractional duration bound with the same objective.
        hourly_limits = tuple(DailyActivationLimit(limit.start // quarters, limit.stop // quarters,
                                                   limit.offer, limit.quarters // quarters)
                              for limit in daily_activation_limits)
    if any(limit.start % quarters or limit.stop % quarters for limit in daily_weighted_activation_limits):
        return None
    weighted_hourly_limits = tuple(DailyWeightedActivationLimit(limit.start // quarters, limit.stop // quarters,
                                                               limit.offer, limit.hours)
                                   for limit in daily_weighted_activation_limits)
    try:
        hourly = optimizer.solve(*(value[::quarters] for value in arrays), initial,
                                 storage_bounds=hourly_bounds, reservoir_targets=hourly_targets,
                                 terminal_value=terminal_value, step_hours=1.0, allow_repricing=False,
                                 daily_activation_limits=hourly_limits,
                                 certify_demand_response_with_lp=bool(hourly_limits),
                                 daily_weighted_activation_limits=weighted_hourly_limits, corridor_budget=corridor_budget,
                                 conversion_factors=conversion_factors[::quarters] if dated_factors else None)
    except ValueError:
        return None
    if hourly is None:
        return None
    result = {field: np.repeat(hourly[field], quarters, axis=0) for field in WINDOW_FIELDS}
    previous = np.vstack([initial, hourly["energy"][:-1]])
    fraction = (np.arange(1, quarters + 1) / quarters)[None, :, None]
    energy = previous[:, None, :] + fraction * (hourly["energy"] - previous)[:, None, :]
    result["energy"] = energy.reshape(periods, len(initial))
    result["energy"][quarters - 1::quarters] = hourly["energy"]
    if bounds and (np.any(result["energy"] < minimum - 1e-7) or np.any(result["energy"] > maximum + 1e-7)):
        return None
    if any(limit.active_quarters(result["generation"]) > limit.quarters for limit in daily_activation_limits):
        return None
    if any(limit.used_hours(result["generation"], arrays[1], HOURS) > limit.hours + WEIGHTED_RESPONSE_HOURS_TOLERANCE
           for limit in daily_weighted_activation_limits):
        return None
    if hourly_targets is not None:
        deficit = np.zeros_like(result["energy"])
        deficit[quarters - 1::quarters] = hourly["reservoir_minimum_deficit_mwh"]
        result[RESERVOIR_DEFICIT_FIELD] = deficit
    result["spill"] /= quarters
    result.update({field: hourly[field] for field in ("residual", "repriced", "integer_objective_gap_eur",
                                                     "demand_response_lp_certified")})
    result["storage_lp_certified"] = hourly.get("storage_lp_certified", False)
    return result


def _daily_activation_limits(profiles, quarters, daily_hours, used, limit_type=DailyActivationLimit):
    day_starts = np.r_[0, 1 + np.flatnonzero(quarters[1:] == 0)]
    return tuple(
        limit_type(start, stop, offer, max(0, cap - (used.get(offer, 0) if start == 0 else 0)))
        for start, stop in zip(day_starts, np.r_[day_starts[1:], len(quarters)], strict=True)
        for offer, cap in daily_hours.get(profiles[start], {}).items()
    )


def _daily_hours_by_profile(declared, profiles, offers, response_offers, step_hours):
    limits = {}
    for label, overrides in declared.items():
        values = pd.Series(overrides, dtype=float)
        if (label not in profiles or not values.index.isin(response_offers).all()
                or not np.isfinite(values).all() or not values.between(0, 24).all()):
            raise ValueError(f"{label}: daily demand-response limits require known offers and hours between 0 and 24")
        budgets = values if step_hours is None else (values / step_hours).astype(int)
        limits[label] = dict(zip(offers.get_indexer(values.index).tolist(), budgets.tolist(), strict=True))
    return limits


def _response_budgets(config, offers, profiles, timeline, profile_names, quarter):
    technology = pd.Series(config["technology"]).reindex(offers)
    response_offers = offers[technology.str.lower().isin(RESPONSE_TYPES)]
    duration = _daily_hours_by_profile(config.get("demand_response_max_daily_hours_by_profile", {}),
                                      profiles, offers, response_offers, HOURS)
    weighted = _daily_hours_by_profile(config.get("demand_response_max_daily_weighted_hours_by_profile", {}),
                                      profiles, offers, response_offers, None)
    if any(duration.get(label, {}).keys() & weighted.get(label, {}).keys() for label in profiles):
        raise ValueError("A demand-response offer needs a single daily budget per profile")
    for i in np.flatnonzero((profile_names[1:] != profile_names[:-1]) & (quarter[1:] != 0)) + 1:
        if any(limits.get(profile_names[i], {}) != limits.get(profile_names[i - 1], {})
               for limits in (duration, weighted)):
            raise ValueError(f"Daily demand-response limits must change at UTC midnight: {timeline[i].isoformat()}")
    return duration, weighted


def _opening_response_usage(config, offers, start, label, quarter, duration, weighted):
    opening = config.get("opening_demand_response_usage")
    if opening is None:
        return {}, {}
    if (not isinstance(opening, dict) or set(opening) != {"utc_start", "duration_hours", "weighted_hours"}
            or _quarter_hour(opening["utc_start"]) != start):
        raise ValueError("Opening demand-response usage must identify the scenario's first UTC quarter")
    usage = []
    for mode, caps, scale in (("duration", duration.get(label, {}), HOURS),
                              ("weighted", weighted.get(label, {}), 1.0)):
        declared = opening[f"{mode}_hours"]
        if not isinstance(declared, dict):
            raise ValueError("Opening demand-response usage must map offer IDs to hours")
        values = {}
        for offer, hours in declared.items():
            column = offers.get_indexer([offer])[0]
            maximum = min(quarter * HOURS, caps.get(column, 0) * scale)
            tolerance = WEIGHTED_RESPONSE_HOURS_TOLERANCE if mode == "weighted" and quarter else 0
            if (column not in caps or type(hours) not in (int, float) or not np.isfinite(hours)
                    or not 0 <= hours <= maximum + tolerance or (mode == "duration" and hours % HOURS != 0)):
                raise ValueError(f"Invalid opening {mode} demand-response usage for {offer}")
            values[column] = int(hours / HOURS) if mode == "duration" else min(hours, maximum)
        usage.append(values)
    return tuple(usage)


def _export_periods(streams, periods, data, market, stores, demand, available, lower, upper, *, identity=None):
    def frame(field, objects, values):
        index = pd.MultiIndex.from_product([periods, objects], names=["utc_start", field])
        return pd.DataFrame({name: array.ravel() for name, array in values.items()}, index=index).reset_index()

    exports = {
        "prices": frame("area", market.areas, {
            "price_eur_per_mwh": data["price"], "demand_mw": demand, "unserved_mw": data["unserved"],
            **{name: data[name] for name in BALANCE_FIELDS},
        }),
        "generation": frame("offer", market.offers.index, {
            "generation_mw": data["generation"], "available_mw": available,
            "unused_renewable_mw": np.where(
                market.offers.technology.str.lower().isin(["wind", "solar"]).to_numpy(),
                (available - data["generation"]).clip(min=0), 0,
            ),
        }).join(market.offers[["area", "technology"]], on="offer"),
        "exchanges": frame("border", market.corridors.index, {
            "exchange_mw": data["exchange"], "lower_mw": lower, "upper_mw": upper,
        }).join(market.corridors[["origin", "destination"]], on="border"),
        "storage": frame("store", stores.index, {
            "charge_mw": data["charge"], "discharge_mw": data["discharge"],
            "end_energy_mwh": data["energy"], "spill_mwh": data["spill"],
            **({RESERVOIR_DEFICIT_FIELD: data[RESERVOIR_DEFICIT_FIELD]} if RESERVOIR_DEFICIT_FIELD in data else {}),
        }),
    }
    if not market.electricity.all():
        exports["prices"]["carrier"] = np.tile(market.carriers, len(periods))
        exports["exchanges"]["received_mw"] = market.received_mw(data["exchange"], data.get(CONVERSION_FACTOR_FIELD)).ravel()
    if identity is not None:
        from euroenergy.planning_identity import label_scenario

        exports["storage"] = exports["storage"].join(stores[["area"]], on="store")
        label_scenario(exports, periods, identity)
    for name, table in exports.items():
        stream = streams[name]
        table.to_csv(stream, header=stream.tell() == 0, index=False, date_format="%Y-%m-%dT%H:%M:%SZ")


def _save_compact_checkpoint(staging, output, settings, progress):
    checkpoint = Path(mkdtemp(prefix="scenario-checkpoint-", dir=output))
    for name in (ARCHIVE_NAME, INDEX_NAME):
        copyfile(staging / name, checkpoint / name)
    receipts = {name: _sha256(checkpoint / name) for name in (ARCHIVE_NAME, INDEX_NAME)}
    manifest = {"settings": settings, "progress": progress, "sha256": receipts}
    (checkpoint / "checkpoint.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return checkpoint


def _record_compact_progress(staging, settings, progress, archive_stream, index_stream):
    archive_stream.flush()
    index_stream.flush()
    record = {"settings": settings, "progress": progress,
              "archive_bytes": archive_stream.tell(), "index_bytes": index_stream.buffer.tell()}
    pending = staging / f"{PROGRESS_NAME}.pending"
    pending.write_text(json.dumps(record, allow_nan=False) + "\n", encoding="utf-8")
    pending.replace(staging / PROGRESS_NAME)


def _restore_compact_checkpoint(source, settings, timeline):
    source = Path(source)
    manifest = json.loads((source / "checkpoint.json").read_text(encoding="utf-8"))
    if manifest["settings"] != settings:
        raise ValueError("The checkpoint needs the same scenario and run settings")
    for name in (ARCHIVE_NAME, INDEX_NAME):
        if _sha256(source / name) != manifest["sha256"][name]:
            raise ValueError(f"Checkpoint {name} has a different SHA-256 digest")
    progress = manifest["progress"]
    offset = progress["offset"]
    if not isinstance(offset, int) or not 0 < offset < len(timeline) or offset % PER_DAY:
        raise ValueError("The checkpoint must end at a completed daily dispatch window")
    _read_archive_index(source, {"export_format": "window_archive_v1", "start": settings["start"],
                                "end_exclusive": timeline[offset].isoformat(), "solved_windows": progress["solved"],
                                "intervals": offset})
    return source, progress


def run_chronological_scenario(input_path, output, first, end, *, lookahead_hours=48, use_cache=True, variants=(),
                               compact=False, resume_from=None, planning_registry=None):
    began = perf_counter()
    start, stop = map(_quarter_hour, (first, end))
    if start >= stop or not isinstance(lookahead_hours, int) or lookahead_hours < 24:
        raise ValueError("Provide a nonempty scenario window and at least 24 hours of lookahead")
    if resume_from is not None and not compact:
        raise ValueError("Resuming a scenario requires the compact archive output")
    timeline = pd.date_range(start, stop, freq="15min", inclusive="left", name="utc_start")
    raw = Path(input_path).read_bytes()
    variants = tuple(variants)
    settings = {"scenario_sha256": hashlib.sha256(raw).hexdigest(), "start": start.isoformat(),
                "end_exclusive": stop.isoformat(), "lookahead_hours": lookahead_hours, "variants": list(variants),
                "use_cache": use_cache}
    identity = None
    if planning_registry is not None:
        from euroenergy.planning_identity import bind_scenario, metadata, read_identity

        identity = read_identity(planning_registry)
        settings["planning_registry_sha256"] = metadata(identity)["canonical_sha256"]
    checkpoint, progress = (_restore_compact_checkpoint(resume_from, settings, timeline)
                            if resume_from is not None else (None, {}))
    config = json.loads(raw)
    if not config.get("name") or not config.get("basis"):
        raise ValueError("Scenario inputs require a name and a description of their basis")
    fixed_relief = _apply_variants(config, variants)
    if identity is not None:
        if fixed_relief:
            raise ValueError("Fixed schedule relief would change the published planning constraints")
        assignment = bind_scenario(identity, config, start, stop)
    market = _scenario_market(config, start)
    areas, offers, corridors = market.areas.tolist(), market.offers, market.corridors
    electricity = market.electricity if not market.electricity.all() else slice(None)
    carriers = _additional_carriers(market)
    carbon = _synthetic_carbon_budget(config, market, start, stop)
    used_carbon = progress.get("synthetic_co2_used_tonnes", 0.0)
    stores = _stores(config.get("storage", {}))
    optimizer = ChronologicalMarket(market, stores)
    relieved_columns = np.flatnonzero(corridors.index.isin(fixed_relief))
    relieved_borders = corridors.index[relieved_columns]
    forward_relief = np.array([fixed_relief[border].get("forward", 0.0) for border in relieved_borders])
    reverse_relief = np.array([fixed_relief[border].get("reverse", 0.0) for border in relieved_borders])
    fields = {
        "demand_mw": areas, "available_mw": offers.index, "offer_eur_per_mwh": offers.index,
        "lower_mw": corridors.index, "upper_mw": corridors.index, "inflow_mw": stores.index,
    }
    dated_storage = any(set(profile).intersection(DATED_STORAGE_FIELDS) for profile in config["profiles"].values())
    target_penalties = pd.Series(config.get("reservoir_minimum_penalty_eur_per_mwh", {}), dtype=float)
    if not target_penalties.empty and (
        not dated_storage or not target_penalties.index.isin(stores.index[stores.kind.eq("reservoir")]).all()
        or not ((target_penalties > 0) & (target_penalties < VALUE_OF_LOST_LOAD)).all()
    ):
        raise ValueError("Reservoir minimum penalties require dated reservoirs and an amount below the value of lost load")
    target_columns = stores.index.isin(target_penalties.index)
    target_cost = target_penalties.reindex(stores.index, fill_value=0).to_numpy()
    window_fields = (*WINDOW_FIELDS, RESERVOIR_DEFICIT_FIELD) if len(target_penalties) else WINDOW_FIELDS
    if dated_storage:
        fields.update(dict.fromkeys(DATED_STORAGE_FIELDS, stores.index))
    profiles = _profiles(config["profiles"], fields)
    conversion_profiles = _variable_conversion_profiles(config, market)
    declared_targets = config.get("reservoir_minimum_target_mwh_by_profile", {})
    target_years = config.get("reservoir_minimum_target_year_by_profile", {})
    if (not isinstance(target_years, dict) or target_years.keys() - declared_targets.keys()
            or any(type(year) is not int or not 1 <= year <= 9999 for year in target_years.values())):
        raise ValueError("Reservoir target years require an explicit target profile and a UTC calendar year")
    explicit_targets = {}
    explicit_stores = {name for targets in declared_targets.values() for name in targets}
    if declared_targets:
        if not (declared_targets.keys() <= profiles.keys() and explicit_stores <= set(target_penalties.index)):
            raise ValueError("Explicit reservoir targets require a known profile and a reservoir minimum penalty")
        explicit_targets = _profiles(
            {label: {"target": {name: declared_targets.get(label, {}).get(name, 0.0) for name in stores.index}}
             for label in profiles},
            {"target": stores.index},
        )
        if any(np.any(vector < 0) for (columns,) in explicit_targets.values() for vector in columns):
            raise ValueError("Explicit reservoir targets must be nonnegative")
    declared_target_costs = config.get("reservoir_minimum_penalty_eur_per_mwh_by_profile", {})
    target_costs_by_profile = {}
    for label, overrides in declared_target_costs.items():
        values = pd.Series(overrides, dtype=float)
        if (label not in declared_targets or not set(values.index) <= declared_targets[label].keys()
                or not ((values > 0) & (values < VALUE_OF_LOST_LOAD)).all()):
            raise ValueError(f"{label}: reservoir penalty overrides require explicit targets and penalties below the value of lost load")
        target_costs_by_profile[label] = values.combine_first(target_penalties).reindex(stores.index, fill_value=0).to_numpy()
    # Explicit targets leave the dated physical minimum intact in every phase for that reservoir.
    legacy_target_columns = target_columns & ~stores.index.isin(explicit_stores)
    declared_water_values = config.get("reservoir_terminal_value_eur_per_mwh_by_profile", {})
    water_values, record_water_values = _terminal_water_profiles(declared_water_values, profiles, stores)
    use_hourly_equivalence = config.get("aggregate_identical_hours", False)
    signed_market_demand = config.get("signed_market_demand", False)
    profile_names = _timeline_profiles(config["phases"], profiles, timeline)
    target_active = np.ones(len(timeline), dtype=bool)
    if target_years:
        years = timeline.year.to_numpy()
        for label, year in target_years.items():
            target_active[(profile_names == label) & (years != year)] = False
    storage_interpolation = (_storage_interpolation(config["phases"], timeline)
                             if dated_storage and config.get("interpolate_dated_storage") else None)
    minute = timeline.minute.to_numpy()
    clocks = _profile_clocks(timeline, annual_days=record_water_values)
    quarter = clocks[PER_DAY]
    certify_response = config.get("certify_demand_response_with_lp", False)
    daily_hours, weighted_daily_hours = _response_budgets(config, offers.index, profiles, timeline, profile_names, quarter)
    opening_duration, opening_weighted = _opening_response_usage(
        config, offers.index, start, profile_names[0], quarter[0], daily_hours, weighted_daily_hours,
    )
    envelope = config.get("storage_minimum_envelope_utc")
    reserve_timeline = timeline
    if envelope is not None:
        if not dated_storage or not isinstance(envelope, dict) or set(envelope) != {"start", "end_exclusive"}:
            raise ValueError("A storage minimum envelope requires dated storage and UTC start and end bounds")
        reserve_start, reserve_end = map(_quarter_hour, (envelope["start"], envelope["end_exclusive"]))
        if reserve_start > start or reserve_end < stop:
            raise ValueError("The storage minimum envelope must cover the whole dispatch window")
        if (reserve_start, reserve_end) != (start, stop):
            reserve_timeline = pd.date_range(reserve_start, reserve_end, freq="15min", inclusive="left", name="utc_start")
    reservoir_reserve = None
    if dated_storage:
        reserve_names, reserve_clocks, reserve_interpolation = profile_names, clocks, storage_interpolation
        if reserve_timeline is not timeline:
            reserve_names = _timeline_profiles(config["phases"], profiles, reserve_timeline)
            reserve_clocks = _profile_clocks(reserve_timeline)
            if storage_interpolation is not None:
                reserve_interpolation = _storage_interpolation(config["phases"], reserve_timeline)
        reservoir_reserve = _storage_minimum_envelope(profiles, reserve_names, reserve_clocks, reserve_timeline,
                                                       stores, reserve_interpolation, stores.index[legacy_target_columns])
        if reserve_timeline is not timeline:
            first_reserve_quarter = reserve_timeline.get_loc(start)
            reservoir_reserve = reservoir_reserve[first_reserve_quarter:first_reserve_quarter + len(timeline)].copy()
    storage_profiles = {label: values[5:] for label, values in profiles.items()} if storage_interpolation is not None else {}

    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    reservoir = stores.kind.eq("reservoir").to_numpy()
    initial = np.asarray(progress["initial"], dtype=float) if progress else stores.initial_mwh.to_numpy(dtype=float, copy=True)
    cache = OrderedDict()
    unserved = progress.get("unserved", 0.0)
    maximum_residual = progress.get("maximum_residual", 0.0)
    renewable_mwh = progress.get("renewable_mwh", 0.0)
    renewable_value = progress.get("renewable_value", 0.0)
    artificial_balance = progress.get("artificial_balance", dict.fromkeys(BALANCE_FIELDS, 0.0))
    artificial_intervals = progress.get("artificial_intervals", 0)
    carrier_totals = {name: progress.get(f"{name}_balance", dict.fromkeys(
        ("unserved_mwh", "unmodelled_generation_mwh", "unmodelled_absorption_mwh"), 0.0,
    )) for name in carriers}
    storage_roundoff = progress.get("storage_roundoff", 0.0)
    maximum_integer_gap = progress.get("maximum_integer_gap", 0.0)
    certified_response_windows = progress.get("certified_response_windows", 0)
    certified_storage_windows = progress.get("certified_storage_windows", 0)
    target_deficit = np.asarray(progress["target_deficit"], dtype=float) if progress else np.zeros(len(stores))
    target_peak = np.asarray(progress["target_peak"], dtype=float) if progress else np.zeros(len(stores))
    charge_efficiency = stores.charge_efficiency.to_numpy()
    solved, reused, mixed_integer, hourly_windows = (progress.get(key, 0)
                                                   for key in ("solved", "reused", "mixed_integer", "hourly_windows"))
    types = offers.technology.str.lower()
    renewable = types.isin(["wind", "solar"]).to_numpy()
    response_bands = {kind: types.eq(kind).to_numpy() for kind in RESPONSE_TYPES if kind in set(types)}
    response_mwh = progress.get("response_mwh", dict.fromkeys(response_bands, 0.0))
    used_daily_quarters = {int(offer): count for offer, count in progress.get("used_daily_quarters", opening_duration).items()}
    used_daily_weighted_hours = {
        int(offer): hours for offer, hours in progress.get("used_daily_weighted_hours", opening_weighted).items()
    }
    limited_hours = progress.get("limited_demand_response_hours", {
        offers.index[offer]: 0.0 for caps in daily_hours.values() for offer in caps
    })
    weighted_hours = progress.get("weighted_demand_response_hours", {
        offers.index[offer]: 0.0 for caps in weighted_daily_hours.values() for offer in caps
    })
    zone_for_offer = market.areas.get_indexer(offers.area)
    committed_progress = progress
    with TemporaryDirectory(prefix="scenario-", dir=output) as temp:
        temp = Path(temp)
        with ExitStack() as stack:
            filenames = (ARCHIVE_NAME, INDEX_NAME) if compact else tuple(f"{name}.csv.gz" for name in EXPORTS)
            if compact:
                if checkpoint is not None:
                    for name in filenames:
                        copyfile(checkpoint / name, temp / name)
                mode = "a" if checkpoint is not None else "w"
                archive_stream = stack.enter_context((temp / ARCHIVE_NAME).open("r+b" if checkpoint else "w+b"))
                archive = stack.enter_context(ZipFile(archive_stream, mode, ZIP_DEFLATED, compresslevel=3))
                index_stream = stack.enter_context((temp / INDEX_NAME).open(mode, encoding="utf-8", newline=""))
                index = csv.writer(index_stream)
                if checkpoint is None:
                    index.writerow(("utc_start", "intervals", "window"))
                else:
                    _record_compact_progress(temp, settings, committed_progress, archive_stream, index_stream)
            else:
                streams = {name: stack.enter_context(gzip.open(temp / filename, "wt", compresslevel=3,
                                                              encoding="utf-8", newline=""))
                           for name, filename in zip(EXPORTS, filenames, strict=True)}
            batch, batch_start = [], 0
            for offset in range(progress.get("offset", 0), len(timeline), PER_DAY):
                n = min(PER_DAY, len(timeline) - offset)
                indices = np.arange(offset, min(offset + lookahead_hours * 4, len(timeline)))
                inputs = _slice_inputs(indices, profile_names, profiles, clocks)
                conversion_factors = None
                if conversion_profiles:
                    (conversion_factors,) = _slice_inputs(indices, profile_names, conversion_profiles, clocks)
                terminal_value = None
                if profile_names[indices[-1]] in water_values:
                    last = indices[-1:]
                    (values,) = _slice_inputs(last, profile_names, water_values, clocks)
                    terminal_value = values[0]
                if storage_interpolation is not None:
                    next_names, weights = storage_interpolation
                    next_values = _slice_inputs(indices, next_names, storage_profiles, clocks)
                    for i, (values, following) in enumerate(zip(inputs[5:], next_values, strict=True)):
                        weight = weights[int(i >= 3)]
                        values += weight[indices, None] * (following - values)
                demand, availability, _, lower, upper, inflow = inputs[:6]
                storage_bounds = inputs[6:] if dated_storage else None
                targets = None
                maximum = optimizer.energy_limit
                if dated_storage:
                    charge, discharge, minimum, energy = storage_bounds
                    if (np.any(charge < 0) or np.any(charge > optimizer.charge_limit) or np.any(discharge < 0)
                            or np.any(discharge > optimizer.discharge_limit) or np.any(minimum < 0)
                            or np.any(minimum > energy) or np.any(energy > optimizer.energy_limit)):
                        raise ValueError(f"Invalid dated storage limits at {timeline[offset].isoformat()}")
                    np.maximum(minimum, reservoir_reserve[indices], out=minimum)
                    if offset == 0 and config.get("initialize_dated_storage"):
                        initial[reservoir] = (minimum[0, reservoir] + energy[0, reservoir]) / 2
                        initial[~reservoir] = minimum[0, ~reservoir]
                    if len(target_penalties):
                        target = np.where(legacy_target_columns & (minute[indices, None] == 45), minimum, 0.0)
                        minimum[:, legacy_target_columns] = 0.0
                        if explicit_targets:
                            (profile_target,) = _slice_inputs(indices, profile_names, explicit_targets, clocks)
                            profile_target[~target_active[indices]] = 0.0
                            target += profile_target
                        if np.any(target):
                            penalty = target_cost
                            if target_costs_by_profile:
                                labels = profile_names[indices]
                                penalty = np.broadcast_to(target_cost, target.shape).copy()
                                for label in target_costs_by_profile.keys() & set(labels):
                                    penalty[labels == label] = target_costs_by_profile[label]
                            targets = target, penalty
                    storage_roundoff = max(storage_roundoff, _reconcile_storage_roundoff(
                        minimum, energy, inflow, charge, initial, charge_efficiency,
                    ))
                    maximum = energy[n - 1]
                if relieved_columns.size:
                    _relax_fixed_schedules(lower, upper, relieved_columns, forward_relief, reverse_relief)
                if ((not signed_market_demand and np.any(demand < 0)) or np.any(availability < 0) or np.any(inflow < 0)
                        or np.any(inflow[:, ~reservoir] != 0) or np.any(lower > upper)):
                    raise ValueError(f"Invalid scenario limits or inflows at {timeline[offset].isoformat()}")
                daily_limits = (_daily_activation_limits(profile_names[indices], quarter[indices], daily_hours,
                                                         used_daily_quarters) if daily_hours else ())
                weighted_limits = (_daily_activation_limits(profile_names[indices], quarter[indices], weighted_daily_hours,
                                                             used_daily_weighted_hours, DailyWeightedActivationLimit)
                                   if weighted_daily_hours else ())
                carbon_budget = carbon._replace(remaining=max(0.0, carbon.remaining - used_carbon)) if carbon else None
                key = (len(indices), initial.tobytes(), *(array.tobytes() for array in inputs)) if use_cache else None
                if use_cache and (len(target_penalties) or water_values):
                    key += (tuple(array.tobytes() for array in targets) if targets is not None else None,
                            terminal_value.tobytes() if terminal_value is not None else None)
                if use_cache and (daily_limits or weighted_limits):
                    key += (daily_limits, weighted_limits)
                if use_cache and carbon_budget is not None:
                    key += (carbon_budget,)
                if use_cache and conversion_factors is not None:
                    key += (conversion_factors.tobytes(),)
                cached = cache.get(key) if use_cache else None
                if cached is None:
                    result = None
                    if use_hourly_equivalence and timeline[offset].minute == 0:
                        result = _solve_identical_hours(optimizer, inputs[:6], initial, storage_bounds, targets,
                                                        terminal_value, daily_limits, certify_response, weighted_limits,
                                                        carbon_budget, conversion_factors)
                        hourly_windows += int(result is not None)
                    if result is None:
                        try:
                            result = optimizer.solve(*inputs[:6], initial, storage_bounds=storage_bounds,
                                                     reservoir_targets=targets, terminal_value=terminal_value,
                                                     daily_activation_limits=daily_limits,
                                                     certify_demand_response_with_lp=certify_response,
                                                     daily_weighted_activation_limits=weighted_limits,
                                                     corridor_budget=carbon_budget, conversion_factors=conversion_factors)
                        except ValueError as error:
                            if dated_storage:
                                failure = output / f"failed-window-{timeline[offset].strftime('%Y%m%dT%H%MZ')}.npz"
                                snapshots = dict(zip(fields, inputs, strict=True))
                                if targets is not None:
                                    snapshots.update(reservoir_minimum_target_mwh=targets[0],
                                                     reservoir_minimum_penalty_eur_per_mwh=targets[1])
                                if terminal_value is not None:
                                    snapshots[TERMINAL_VALUE_FIELD] = terminal_value
                                if daily_limits:
                                    snapshots["daily_activation_limits"] = np.asarray(daily_limits)
                                if weighted_limits:
                                    snapshots["daily_weighted_activation_limits"] = np.asarray(weighted_limits)
                                if conversion_factors is not None:
                                    snapshots[CONVERSION_FACTOR_FIELD] = conversion_factors
                                np.savez_compressed(failure, **snapshots, initial_mwh=initial,
                                                    scenario_sha256=settings["scenario_sha256"])
                            recovery = ""
                            if compact and offset:
                                stack.close()
                                saved = _save_compact_checkpoint(temp, output, settings, committed_progress)
                                recovery = f"\nResume from {saved}."
                            raise ValueError(f"{timeline[offset].isoformat()}: {error}{recovery}") from error
                    solved += 1
                    window = solved
                    if len(target_penalties) and targets is None:
                        result[RESERVOIR_DEFICIT_FIELD] = np.zeros_like(result["energy"])
                    if compact:
                        market_inputs = dict(zip(MARKET_INPUT_FIELDS, (demand, availability, lower, upper), strict=True))
                        if conversion_factors is not None:
                            market_inputs[CONVERSION_FACTOR_FIELD] = conversion_factors
                        if dated_storage:
                            market_inputs.update(zip(DATED_STORAGE_FIELDS, storage_bounds, strict=True))
                        if len(target_penalties):
                            market_inputs["reservoir_minimum_target_mwh"] = (targets[0] if targets is not None
                                                                              else np.zeros_like(result["energy"]))
                        if target_costs_by_profile:
                            market_inputs["reservoir_minimum_penalty_eur_per_mwh"] = (
                                np.where(targets[0] != 0, targets[1], 0.0) if targets is not None
                                else np.zeros_like(result["energy"])
                            )
                        if record_water_values:
                            market_inputs[TERMINAL_VALUE_FIELD] = (
                                terminal_value if terminal_value is not None else optimizer.retained_value
                            )
                        with archive.open(f"windows/{window}.npz", "w") as member:
                            np.savez(member, **{field: result[field] for field in window_fields}, **market_inputs,
                                     initial_mwh=initial, inflow_mw=inflow)
                    if use_cache:
                        cache[key] = (result, window)
                        if len(cache) > 64:
                            cache.popitem(last=False)
                    mixed_integer += int(result["repriced"])
                    certified_response_windows += int(result.get("demand_response_lp_certified", False))
                    certified_storage_windows += int(result.get("storage_lp_certified", False))
                else:
                    result, window = cached
                    cache.move_to_end(key)
                    reused += 1
                data = {field: result[field][:n] for field in window_fields}
                if conversion_factors is not None:
                    data[CONVERSION_FACTOR_FIELD] = conversion_factors[:n]
                if compact:
                    index.writerow((timeline[offset].strftime("%Y-%m-%dT%H:%M:%SZ"), n, window))
                else:
                    batch.append((data, [demand[:n], availability[:n], lower[:n], upper[:n]]))
                    if len(batch) == 30 or offset + n == len(timeline):
                        combined = {field: np.concatenate([item[0][field] for item in batch]) for field in data}
                        tables = [np.concatenate(parts) for parts in zip(*(item[1] for item in batch), strict=True)]
                        periods = timeline[batch_start:offset + n]
                        _export_periods(streams, periods, combined, market, stores, *tables, identity=identity)
                        batch, batch_start = [], offset + n
                initial = np.clip(data["energy"][-1], 0, maximum)
                initial[np.abs(initial) <= 1e-8] = 0
                full = np.abs(initial - maximum) <= 1e-8
                initial[full] = maximum[full]
                unserved += float(data["unserved"][:, electricity].sum() * HOURS)
                for name, columns in carriers.items():
                    for field, amount in _carrier_energy_totals(data, columns).items():
                        carrier_totals[name][field] += amount
                if carbon is not None:
                    used_carbon += carbon.used(data["exchange"], HOURS)
                    if used_carbon > carbon.remaining + CORRIDOR_BUDGET_TOLERANCE:
                        raise ValueError("Committed synthetic fuel production exceeds the annual carbon budget")
                if len(target_penalties):
                    target_deficit += data[RESERVOIR_DEFICIT_FIELD].sum(axis=0)
                    np.maximum(target_peak, data[RESERVOIR_DEFICIT_FIELD].max(axis=0), out=target_peak)
                for field in BALANCE_FIELDS:
                    artificial_balance[field] += float(data[field][:, electricity].sum() * HOURS)
                artificial_intervals += int(np.any((data[BALANCE_FIELDS[0]][:, electricity]
                                                     + data[BALANCE_FIELDS[1]][:, electricity]) > 1e-5, axis=1).sum())
                maximum_residual = max(maximum_residual, result["residual"])
                maximum_integer_gap = max(maximum_integer_gap, result.get("integer_objective_gap_eur", 0.0))
                generation = data["generation"][:, renewable]
                renewable_mwh += float(generation.sum() * HOURS)
                renewable_value += float((generation * data["price"][:, zone_for_offer[renewable]]).sum() * HOURS)
                for kind, columns in response_bands.items():
                    response_mwh[kind] += float(data["generation"][:, columns].sum() * HOURS)
                next_daily_quarters = {}
                for limit in daily_limits:
                    if limit.start >= n:
                        break
                    committed = limit._replace(stop=min(limit.stop, n)).active_quarters(data["generation"])
                    limited_hours[offers.index[limit.offer]] += committed * HOURS
                    if n < limit.stop:
                        earlier = used_daily_quarters.get(limit.offer, 0) if limit.start == 0 else 0
                        next_daily_quarters[limit.offer] = earlier + committed
                used_daily_quarters = next_daily_quarters
                next_weighted_hours = {}
                for limit in weighted_limits:
                    if limit.start >= n:
                        break
                    committed = limit._replace(stop=min(limit.stop, n)).used_hours(data["generation"], availability[:n], HOURS)
                    weighted_hours[offers.index[limit.offer]] += committed
                    if n < limit.stop:
                        earlier = used_daily_weighted_hours.get(limit.offer, 0) if limit.start == 0 else 0
                        next_weighted_hours[limit.offer] = earlier + committed
                used_daily_weighted_hours = next_weighted_hours
                if compact and offset + n < len(timeline):
                    committed_progress = {
                        "offset": offset + n, "initial": initial.tolist(), "solved": solved, "reused": reused,
                        "mixed_integer": mixed_integer, "hourly_windows": hourly_windows, "unserved": unserved,
                        "maximum_residual": maximum_residual, "artificial_balance": artificial_balance,
                        "artificial_intervals": artificial_intervals, "renewable_mwh": renewable_mwh,
                        "renewable_value": renewable_value, "response_mwh": response_mwh,
                        "used_daily_quarters": used_daily_quarters, "limited_demand_response_hours": limited_hours,
                        "used_daily_weighted_hours": used_daily_weighted_hours,
                        "weighted_demand_response_hours": weighted_hours,
                        "maximum_integer_gap": maximum_integer_gap,
                        "certified_response_windows": certified_response_windows,
                        "storage_roundoff": storage_roundoff, "target_deficit": target_deficit.tolist(),
                        "target_peak": target_peak.tolist(),
                        "runtime_seconds": perf_counter() - began + progress.get("runtime_seconds", 0),
                    }
                    for name, amounts in carrier_totals.items():
                        committed_progress[f"{name}_balance"] = amounts
                    if carriers:
                        committed_progress["certified_storage_windows"] = certified_storage_windows
                    if carbon is not None:
                        committed_progress["synthetic_co2_used_tonnes"] = used_carbon
                    _record_compact_progress(temp, settings, committed_progress, archive_stream, index_stream)
        report = {
            "study": "conditional_chronological_scenario", "name": config["name"], "basis": config["basis"],
            "variants": list(variants),
            "fixed_schedule_relief_mw": fixed_relief,
            "start": start.isoformat(), "end_exclusive": stop.isoformat(), "intervals": len(timeline),
            "areas": areas, "offers": len(offers), "corridors": len(corridors), "storage_units": len(stores),
            "lookahead_hours": lookahead_hours, "commit_hours": 24, "solved_windows": solved,
            "exact_repeated_windows": reused, "mixed_integer_repriced_windows": mixed_integer,
            "end_storage_mwh": dict(zip(stores.index, initial.tolist(), strict=True)),
            "market_unserved_mwh": unserved, "max_balance_residual": maximum_residual,
            "market_unmodelled_generation_mwh": artificial_balance["unmodelled_generation_mw"],
            "market_unmodelled_absorption_mwh": artificial_balance["unmodelled_absorption_mw"],
            "market_artificial_balance_intervals": artificial_intervals,
            "renewable_generation_mwh": renewable_mwh,
            "renewable_capture_price_eur_per_mwh": renewable_value / renewable_mwh if renewable_mwh else None,
            "zonal_scenario_only": True, "scenario_sha256": settings["scenario_sha256"],
            "export_format": "window_archive_v1" if compact else "csv",
            "runtime_seconds": perf_counter() - began + progress.get("runtime_seconds", 0),
        }
        if identity is not None:
            report["planning_assignment"] = assignment
        for name, columns in carriers.items():
            report[f"{name}_areas"] = market.areas[columns].tolist()
            report[f"{name}_balance"] = carrier_totals[name]
        if config["market"].get("prosumer_parent_areas"):
            report["prosumer_parent_areas"] = config["market"]["prosumer_parent_areas"]
        if carriers:
            report["storage_lp_certified_windows"] = certified_storage_windows
        if carbon is not None:
            report["synthetic_fuel_carbon_tonnes"] = {"limit": carbon.remaining, "used": used_carbon}
        if dated_storage:
            report["dated_storage_limits"] = True
            report["max_storage_bound_roundoff_mwh"] = storage_roundoff
        if envelope is not None:
            report["storage_minimum_envelope_utc"] = {"start": reserve_start.isoformat(),
                                                       "end_exclusive": reserve_end.isoformat()}
        if storage_interpolation is not None:
            report["interpolated_storage_between_phases"] = True
            report["dated_energy_limit_clock"] = "quarter_end"
        if use_hourly_equivalence:
            report["equivalent_hourly_lp_windows"] = hourly_windows
        if len(target_penalties):
            report["reservoir_minimum_targets"] = {
                name: {"penalty_eur_per_mwh": float(target_cost[i]), "total_checkpoint_deficit_mwh": float(target_deficit[i]),
                       "maximum_checkpoint_deficit_mwh": float(target_peak[i])}
                for i, name in enumerate(stores.index) if target_columns[i]
            }
        if target_years:
            report["reservoir_minimum_target_year_by_profile"] = target_years
        if declared_target_costs:
            report["reservoir_minimum_penalty_eur_per_mwh_by_profile"] = declared_target_costs
        if declared_water_values:
            report["reservoir_terminal_value_eur_per_mwh_by_profile"] = declared_water_values
        if signed_market_demand:
            report["signed_market_demand"] = True
        if response_bands:
            report["demand_response_activation_mwh"] = response_mwh
        if limited_hours:
            report["duration_limited_demand_response_hours"] = limited_hours
            report["demand_response_daily_clock"] = "UTC"
            report["demand_response_lp_certified_windows"] = certified_response_windows
            report["demand_response_mip_relative_gap_tolerance"] = DEMAND_RESPONSE_MIP_REL_GAP
            report["maximum_integer_objective_gap_eur"] = maximum_integer_gap
        if weighted_hours:
            report["weighted_demand_response_hours"] = weighted_hours
            report["demand_response_daily_clock"] = "UTC"
        if "opening_demand_response_usage" in config:
            report["opening_demand_response_usage"] = config["opening_demand_response_usage"]
        (temp / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        for name in (*filenames, "summary.json"):
            (temp / name).replace(output / name)
    return report


def _read_archive_index(root, summary):
    if summary.get("export_format") != "window_archive_v1":
        raise ValueError("The source scenario needs to use the compact window archive format")
    archived_start, archived_stop = map(_quarter_hour, (summary["start"], summary["end_exclusive"]))
    calendar = pd.read_csv(root / INDEX_NAME, dtype={"intervals": int, "window": int})
    calendar["utc_start"] = pd.to_datetime(calendar.utc_start, format="ISO8601", utc=True)
    calendar["utc_end"] = calendar.utc_start + pd.to_timedelta(calendar.intervals * 15, unit="min")
    if (calendar.empty or not calendar.intervals.between(1, PER_DAY).all()
            or not calendar.window.between(1, summary["solved_windows"]).all()
            or calendar.intervals.sum() != summary["intervals"]
            or calendar.utc_start.iat[0] != archived_start or calendar.utc_end.iat[-1] != archived_stop
            or not calendar.utc_start.iloc[1:].reset_index(drop=True).equals(
                calendar.utc_end.iloc[:-1].reset_index(drop=True))):
        raise ValueError("The scenario archive index must cover the original timeline without gaps or overlaps")
    return calendar


def _load_archive_window(archive, window, fields, has_balance_fields):
    with np.load(BytesIO(archive.read(f"windows/{window}.npz")), allow_pickle=False) as payload:
        if has_balance_fields:
            return {name: payload[name] for name in fields}
        arrays = {name: payload[name] for name in fields if name not in BALANCE_FIELDS}
        arrays.update({name: np.zeros_like(arrays["unserved"]) for name in BALANCE_FIELDS if name in fields})
        return arrays


def export_scenario_archive(scenario_dir, input_path, output, first, end, *, planning_registry=None):
    """Reconstruct standard quarter-hour CSV exports for a selected archive window."""
    root, output = Path(scenario_dir), Path(output)
    if output.resolve() == root.resolve():
        raise ValueError("The export output must differ from the solved scenario directory")
    summary = json.loads((root / "summary.json").read_text(encoding="utf-8"))
    calendar = _read_archive_index(root, summary)
    raw = Path(input_path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != summary["scenario_sha256"]:
        raise ValueError("The input configuration must match the solved scenario")
    start, stop, archived_start, archived_stop = map(_quarter_hour, (first, end, summary["start"], summary["end_exclusive"]))
    if not archived_start <= start < stop <= archived_stop:
        raise ValueError("The export window must be nonempty and within the solved scenario")

    config = json.loads(raw)
    identity = None
    if planning_registry is not None or "planning_assignment" in summary:
        from euroenergy.planning_identity import REGISTRY, bind_scenario, read_identity

        identity = read_identity(planning_registry if planning_registry is not None else REGISTRY)
        if _apply_variants(config, tuple(summary["variants"])):
            raise ValueError("Planning export requires unmodified transfer limits")
        assignment = bind_scenario(identity, config, archived_start, archived_stop)
        if summary.get("planning_assignment", assignment) != assignment:
            raise ValueError("Planning registry differs from the solved archive")
    market = _scenario_market(config, archived_start)
    stores = _stores(config.get("storage", {}))
    selected = calendar.loc[calendar.utc_start.lt(stop) & calendar.utc_end.gt(start)]
    window_fields = (*WINDOW_FIELDS, RESERVOIR_DEFICIT_FIELD) if summary.get("reservoir_minimum_targets") else WINDOW_FIELDS
    if market.variable_columns.size:
        window_fields = (*window_fields, CONVERSION_FACTOR_FIELD)
    filenames = tuple(f"{name}.csv.gz" for name in EXPORTS)
    report = {name: summary[name] for name in ("name", "basis", "variants", "areas", "offers", "corridors",
                                               "storage_units", "scenario_sha256", "zonal_scenario_only")}
    report.update(study="conditional_chronological_scenario_export", start=start.isoformat(),
                  end_exclusive=stop.isoformat(), intervals=int((stop - start) / pd.Timedelta(minutes=15)),
                  export_format="csv")
    if identity is not None:
        report["planning_assignment"] = assignment
    for name, columns in _additional_carriers(market).items():
        report[f"{name}_areas"] = market.areas[columns].tolist()
    if config["market"].get("prosumer_parent_areas"):
        report["prosumer_parent_areas"] = config["market"]["prosumer_parent_areas"]
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="scenario-export-", dir=output) as temp:
        temp = Path(temp)
        with ExitStack() as stack:
            archive = stack.enter_context(ZipFile(root / ARCHIVE_NAME))
            streams = {name: stack.enter_context(gzip.open(temp / filename, "wt", compresslevel=3,
                                                          encoding="utf-8", newline=""))
                       for name, filename in zip(EXPORTS, filenames, strict=True)}
            cached_window, arrays = None, {}
            for entry in selected.itertuples(index=False):
                periods = pd.date_range(entry.utc_start, periods=entry.intervals, freq="15min")
                within = (periods >= start) & (periods < stop)
                if entry.window != cached_window:
                    arrays = _load_archive_window(archive, entry.window, (*window_fields, *MARKET_INPUT_FIELDS),
                                                   "market_artificial_balance_intervals" in summary)
                    cached_window = entry.window
                data = {name: arrays[name][:entry.intervals][within] for name in window_fields}
                inputs = [arrays[name][:entry.intervals][within] for name in MARKET_INPUT_FIELDS]
                _export_periods(streams, periods[within], data, market, stores, *inputs, identity=identity)
        (temp / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        for name in (*filenames, "summary.json"):
            (temp / name).replace(output / name)
    return report
