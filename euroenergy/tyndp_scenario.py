"""Assemble a TYNDP 2026 zonal dispatch case from the published reference inputs."""

import json
import re
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.eraa_bridge import ANCHORS, HYDRO_STORAGE, THERMAL
from euroenergy.scenario_run import DATED_STORAGE_FIELDS
from euroenergy.sources import _sha256
from euroenergy.tyndp_reference import BASE_WEATHER, HOURS, PUBLISHED_WEATHER, YEARS


WEATHER_TECH = {"Wind_Onshore": "Wind_Onshore", "Wind_Offshore_Hub": "Wind_Offshore", "Wind_Offshore_Radial": "Wind_Offshore",
                "Solar_PV_Utility": "Solar_PV_Utility", "Solar_PV_Rooftop": "Solar_PV_Rooftop",
                "Solar_Thermal": "CSP_noStorage_0h_dispatched"}
ERAA_WIND_SOLAR = {
    "Wind onshore": "Wind_Onshore", "Wind offshore": "Wind_Offshore", "Wind offshore fixed": "Wind_Offshore",
    "Wind offshore floating": "Wind_Offshore", "Solar (PV)": "Solar PV farm", "Solar roof-top PV": "Solar PV rooftop",
    "Solar PV utility non-tracking": "PV_utility_fixed", "Solar PV utility tracking": "PV_utility_tracking",
    "Solar PV rooftop industrial": "PV_industrial_rooftop", "Solar PV rooftop residential": "PV_residential_rooftop",
    "Solar (thermal)": "CSP_noStorage_0h_dispatched", "Solar thermal without storage": "CSP_noStorage_0h_dispatched",
    "Solar thermal with storage": "CSP_withStorage_7h_dispatched",
}
ERAA_BATTERIES = {"Battery", "Battery residential", "Battery utility scale"}


def _expand_hydro(frame, column, *, total, between_weeks=None):
    if frame.empty or column not in frame:
        return None
    native = frame.loc[frame[column].notna()].sort_values("period")
    if not len(native):
        return None
    periods = native.native_period.unique()
    if periods.tolist() == ["day"]:
        width = np.full(365, 24)
    elif periods.tolist() == ["week"]:
        width = np.r_[np.full(52, 168), 24]
    else:
        raise ValueError(f"Unknown hydro time scale for {column}")
    if native.period.tolist() != list(range(1, len(width) + 1)):
        raise ValueError(f"Expected a complete hydro source year for {column}")
    values = native[column].to_numpy(dtype=float)
    if between_weeks is not None and periods.tolist() == ["week"]:
        hourly = np.full(sum(width), between_weeks)
        hourly[np.r_[0, np.cumsum(width[:-1])]] = values
        return hourly
    return np.repeat(values / width if total else values, width)


def _by_technology(frame):
    return {key: block for key, block in frame.groupby(["node", "technology"], sort=False)}


def _storage_profiles(stores, inflows, constraints, *, power_scale=1000, minimum_column="MIN_RES",
                      maximum_column="MAX_RES", conflicting_bounds=None, weekly_checkpoints=False):
    profiles, definitions, missing = {}, {}, []
    for row in stores.itertuples(index=False):
        key = (row.node, row.technology)
        identifier = ":".join(key)
        battery = row.technology == "Battery"
        pumping = row.technology in ("HOL", "HCL")
        efficiency = float(np.sqrt(row.reported_efficiency)) if battery else 1.0
        charge, discharge, maximum, minimum, inflow = row.charge_mw, row.discharge_mw, row.energy_mwh, 0.0, 0.0
        if row.technology in ("HPI", "HRI", "HOL"):
            if key in inflows:
                inflow = _expand_hydro(inflows[key], "source_value", total=True)
            else:
                missing.append(identifier)
        if key in constraints:
            for column, installed in (("MAX_TURB", row.discharge_mw), ("MAX_PUMP", row.charge_mw)):
                values = _expand_hydro(constraints[key], column, total=False)
                if values is not None:
                    if power_scale == 1 and column == "MAX_PUMP" and np.all(values <= 0):
                        values = -values
                    if np.any(values < 0):
                        raise ValueError(f"Invalid hydro power limit in {identifier} {column}")
                    limited = np.minimum(installed, values * power_scale)
                    if column == "MAX_TURB":
                        discharge = limited
                    else:
                        charge = limited
            for column, is_minimum in ((minimum_column, True), (maximum_column, False)):
                between_weeks = float(not is_minimum) if weekly_checkpoints else None
                values = _expand_hydro(constraints[key], column, total=False, between_weeks=between_weeks)
                if values is not None:
                    if (values < 0).any() or (values > 1).any():
                        raise ValueError(f"Invalid reservoir fraction in {identifier} {column}")
                    if is_minimum:
                        minimum = row.energy_mwh * values
                    else:
                        maximum = row.energy_mwh * values
        inconsistent = np.asarray(minimum > maximum)
        if np.any(inconsistent) and conflicting_bounds is not None:
            conflicting_bounds[identifier] = int(inconsistent.sum())
            minimum = np.where(inconsistent, 0.0, minimum)
            maximum = np.where(inconsistent, row.energy_mwh, maximum)
        definitions[identifier] = {
            "area": row.node, "kind": "battery" if battery else "reservoir", "charge_mw": row.charge_mw,
            "discharge_mw": row.discharge_mw, "energy_mwh": row.energy_mwh, "charge_efficiency": 0.8 if pumping else efficiency,
            "discharge_efficiency": efficiency, "retained_value_eur_per_mwh": 0.0 if battery else 30.0,
            "cycling_cost_eur_per_mwh": 0.01,
        }
        profiles[identifier] = dict(zip(("inflow_mw", *DATED_STORAGE_FIELDS), (inflow, charge, discharge, minimum, maximum), strict=True))
    return definitions, profiles, missing


def _condition_on_published_outputs(path, native_and_ev, power, technology, *, fixed_ev=None, market_nodes=None,
                                   prosumer_load=None, electrolyzer_capacity=None):
    evidence = {"regional_load_apportionment": [], "regional_prosumer_apportionment": [], "unmatched_load": [],
                "regional_electrolyzer_apportionment": [], "nuclear_nodes": [], "added_load_mwh": 0.0}
    signs = {"fixed_load": 1, "electrolyzer_load": 1, "prosumer_exchange": 1, "ev_charge": 1, "ev_discharge": -1}
    prosumer_areas, ev_areas = set(), set()
    demand = native_and_ev.copy()
    market_nodes = set(native_and_ev) if market_nodes is None else market_nodes
    prosumer_load = prosumer_load or {}
    electrolyzer_capacity = electrolyzer_capacity or {}
    with np.load(path, allow_pickle=False) as archive:
        for key in archive:
            node, kind = key.split(":")
            if kind not in signs:
                continue
            addition = signs[kind] * archive[key]
            direct = node in market_nodes
            parts = [node] if direct else [area for area in native_and_ev if len(node) == 2 and area.startswith(node)]
            if not parts:
                if np.any(addition):
                    evidence["unmatched_load"].append(key)
                continue
            if kind == "prosumer_exchange":
                prosumer_areas.update(parts)
            if kind in {"ev_charge", "ev_discharge"}:
                ev_areas.update(parts)
            if not np.any(addition):
                continue
            if direct:
                demand[node] = demand.get(node, 0.0) + addition
            else:
                weights = np.array([native_and_ev[area] for area in parts])
                if kind == "prosumer_exchange" and all(area in prosumer_load for area in parts):
                    zonal_prosumer = np.array([prosumer_load[area] for area in parts])
                    if np.all((zonal_prosumer.sum(axis=0) > 0) | (addition == 0)):
                        weights = zonal_prosumer
                        evidence["regional_prosumer_apportionment"].append(key)
                if kind == "electrolyzer_load" and all(area in electrolyzer_capacity for area in parts):
                    zonal_capacity = np.array([electrolyzer_capacity[area] for area in parts], dtype=float)
                    total_capacity = zonal_capacity.sum()
                    if total_capacity > 0 and np.all((addition >= 0) & (addition <= total_capacity)):
                        weights = zonal_capacity[:, None]
                        evidence["regional_electrolyzer_apportionment"].append(key)
                regional = weights.sum(axis=0)
                if np.any((regional <= 0) & (addition != 0)):
                    raise ValueError(f"{key}: no regional native demand to allocate the hourly load")
                shares = np.divide(weights, regional, out=np.zeros_like(weights), where=regional > 0)
                for area, share in zip(parts, shares, strict=True):
                    demand[area] = demand[area] + share * addition
                evidence["regional_load_apportionment"].append(key)
            evidence["added_load_mwh"] += float(addition.sum())
        for offer, kind in technology.items():
            node = offer.split(":", 1)[0]
            if node in prosumer_areas and offer.endswith(":Solar_PV_Rooftop"):
                power[offer] = 0.0
            if kind != "Nuclear" or f"{node}:nuclear_output" not in archive:
                continue
            generation = archive[f"{node}:nuclear_output"]
            weeks = [generation[i:i + 168] for i in range(0, len(generation), 168)]
            availability = np.concatenate([np.full(len(week), max(week.max(), 0.0)) for week in weeks])
            power[offer] = np.minimum(power[offer], availability)
            evidence["nuclear_nodes"].append(node)
    if fixed_ev:
        for area in ev_areas & fixed_ev.keys():
            demand[area] = demand[area] - fixed_ev[area]
            evidence["added_load_mwh"] -= float(fixed_ev[area].sum())
    evidence["prosumer_exchange_areas"] = sorted(prosumer_areas)
    evidence["official_ev_areas"] = sorted(ev_areas)
    evidence["total_market_net_injection_mwh"] = {
        area: float(-series[series < 0].sum()) for area, series in demand.items() if (series < 0).any()
    }
    return demand, evidence


def _weather_receipt(folder, year, weather, *, year_field="target_year"):
    receipt = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    if (receipt.get(year_field), receipt.get("weather_scenario")) != (year, weather):
        raise ValueError(f"{folder}: expected inputs for {year}/{weather}")
    return receipt


def planning_profiles(path, *, renewable):
    """Validate the native standard year before any weather or demand interpolation."""
    profiles = {}
    with np.load(path, allow_pickle=False) as archive:
        if not archive.files or len(set(archive.files)) != len(archive.files):
            raise ValueError(f"Empty or duplicate planning profiles in {path}")
        for key in archive.files:
            node, _, technology = key.partition(":")
            if (not re.fullmatch(r"[A-Z0-9]{4}(?:_OFF)?", node) or (renewable and not technology)
                    or (not renewable and key != node)):
                raise ValueError(f"Unexpected planning profile identifier {key} in {path}")
            profile = archive[key]
            if (profile.shape != (len(HOURS),) or not np.isfinite(profile).all() or (profile < 0).any()
                    or (renewable and (profile > 1).any())):
                raise ValueError(f"Invalid hourly planning profile {key} in {path}")
            profiles[key] = profile
    return profiles


def weather_coverage(unmatched):
    """Keep ambiguous CSP storage subcategories separate from unmatched generation ratings."""
    overlays, other = {}, {}
    for key, mw in unmatched.items():
        if not np.isfinite(mw) or mw < 0:
            raise ValueError(f"Invalid unmatched capacity for {key}")
        if key.endswith(":Solar_Thermal_Storage"):
            overlays[key] = mw
        else:
            other[key] = mw
    return {"unmatched_excluding_csp_storage_mw": round(sum(other.values()), 3),
            "csp_storage_rows_with_unverified_additivity_mw": overlays}


def _year_inputs(root, year, weather, *, hourly_root=None, weekly_checkpoints=False, daily_demand_response=False,
                 source_demand=False):
    suffix = f"{year}-{weather.lower()}"
    supply_suffix = str(year) if weather == BASE_WEATHER[year] else suffix
    reference, resource, supply = (root / f"tyndp-{suffix}", root / f"tyndp-weather-{suffix}",
                                   root / f"tyndp-supply-{supply_suffix}")
    source_coverage = _weather_receipt(reference, year, weather)
    _weather_receipt(resource, year, weather)
    _weather_receipt(supply, year, weather)
    nodes = set(pd.read_csv(reference / "nodes.csv").node)
    corridors = pd.read_csv(reference / "corridors.csv")
    thermal = pd.read_csv(supply / "thermal_offers.csv")
    renewable = pd.read_csv(supply / "renewable_capacity.csv")
    stores = pd.read_csv(supply / "storage_capacity.csv")
    demand = planning_profiles(reference / "demand_hourly_mw.npz", renewable=False)
    additional_demand_path = reference / "fixed_ev_hourly_mw.npz"
    if source_demand:
        additional_demand_path = reference / "source_prosumer_and_ev_hourly_mw.npz"
        receipt = source_coverage.get("source_prosumer_and_ev")
        if not receipt or _sha256(additional_demand_path) != receipt["sha256"]:
            raise ValueError(f"{year}/{weather}: reimport verified source prosumer and EV loads")
    additional_demand = {}
    if additional_demand_path.is_file():
        with np.load(additional_demand_path, allow_pickle=False) as inputs:
            additional_demand = dict(inputs.items())
        for node, load in additional_demand.items():
            demand[node] = demand.get(node, 0.0) + load
    factors = planning_profiles(resource / "renewable_capacity_factors.npz", renewable=True)
    inflows = _by_technology(pd.read_csv(resource / "hydro_inflows.csv"))
    constraints = _by_technology(pd.read_csv(resource / "hydro_constraints.csv"))

    areas = nodes | set(demand) | set(thermal.node) | set(renewable.node) | set(stores.node)
    skipped_corridors = corridors.loc[~corridors.origin.isin(areas) | ~corridors.destination.isin(areas)]
    corridors = corridors.drop(skipped_corridors.index)
    power, costs, technology, missing_weather = {}, {}, {}, {}
    fixed_reductions = {}
    for row in thermal.itertuples(index=False):
        identifier = f"{row.node}:{row.fuel}:{row.plant_type}"
        reduction = getattr(row, "fixed_reduction_pct", 0.0)
        if not 0 <= reduction <= 100:
            raise ValueError(f"Invalid fixed generation reduction for {identifier}")
        removed = row.installed_mw * reduction / 100
        if removed:
            fixed_reductions[identifier] = removed
        power[identifier], costs[identifier], technology[identifier] = (
            row.installed_mw - removed, row.offer_eur_per_mwh, row.fuel
        )
    for row in renewable.itertuples(index=False):
        identifier = f"{row.node}:{row.technology}"
        if row.technology == "HRR":
            inputs = inflows.get((row.node, row.technology))
            availability = None if inputs is None else np.minimum(row.installed_mw, _expand_hydro(inputs, "source_value", total=True))
            kind = "hydro"
        else:
            factor = factors.get(f"{row.node}:{WEATHER_TECH.get(row.technology, '')}")
            availability = None if factor is None else row.installed_mw * factor
            kind = "wind" if row.technology.startswith("Wind") else "solar"
        if availability is None:
            missing_weather[identifier] = row.installed_mw
            continue
        power[identifier], costs[identifier], technology[identifier] = availability, 0.0, kind

    hourly_offers = supply / "other_supply_offers.csv"
    hourly_power = supply / "other_supply_hourly_mw.npz"
    surplus_path = resource / "shared_renewable_surplus_mw.npz"
    excluded_surplus = {}
    if surplus_path.is_file():
        with np.load(surplus_path, allow_pickle=False) as archive:
            for name in archive:
                node, _, resource_kind = name.split(":")
                if node in areas:
                    power[name], costs[name], technology[name] = archive[name], 0.0, "solar" if resource_kind == "Solar" else "wind"
                else:
                    excluded_surplus[name] = float(archive[name].sum())
    if hourly_offers.is_file() != hourly_power.is_file():
        raise ValueError(f"Incomplete other supply files for {year}")
    if hourly_offers.is_file():
        with np.load(hourly_power, allow_pickle=False) as archive:
            for row in pd.read_csv(hourly_offers).itertuples(index=False):
                power[row.offer] = archive[row.offer]
                costs[row.offer], technology[row.offer] = row.offer_eur_per_mwh, row.technology
                if row.technology.endswith("demand response"):
                    node = row.offer.split(":", 1)[0]
                    power[row.offer] = np.minimum(power[row.offer], demand.get(node, 0.0))

    prosumer_path = reference / "prosumer_load_hourly_mw.npz"
    electrolyzer_path = reference / "electrolyzer_grid_capacity_mw.csv"
    prosumer_load, electrolyzer_capacity = {}, {}
    if hourly_root is not None:
        conditioned_folder = hourly_root / f"tyndp-hourly-{supply_suffix}"
        _weather_receipt(conditioned_folder, year, weather, year_field="year")
        conditioned_path = conditioned_folder / "official_hourly.npz"
        if source_coverage.get("prosumer_load_nodes"):
            with np.load(prosumer_path, allow_pickle=False) as archive:
                prosumer_load = dict(archive.items())
        if source_coverage.get("electrolyzer_grid_capacity_nodes"):
            capacity = pd.read_csv(electrolyzer_path).set_index("node", verify_integrity=True)["capacity_mw"]
            if not np.isfinite(capacity).all() or capacity.lt(0).any():
                raise ValueError(f"Invalid {year} grid-connected electrolyzer capacities")
            electrolyzer_capacity = capacity.to_dict()
        demand, conditioning = _condition_on_published_outputs(conditioned_path, demand, power, technology,
                                                              fixed_ev=additional_demand, market_nodes=areas,
                                                              prosumer_load=prosumer_load,
                                                              electrolyzer_capacity=electrolyzer_capacity)

    restricted_paths = ()
    daily_hours = {}
    if daily_demand_response:
        restricted_paths = (supply / "limited_demand_response_offers.csv",
                            supply / "limited_demand_response_hourly_mw.npz")
        if not all(path.is_file() for path in restricted_paths):
            raise ValueError(f"Reimport TYNDP {year} supply to get the duration-limited demand-response bands")
        bands = pd.read_csv(restricted_paths[0])
        with np.load(restricted_paths[1], allow_pickle=False) as archive:
            for row in bands.itertuples(index=False):
                node = row.offer.split(":", 1)[0]
                if row.offer in power or node not in areas:
                    raise ValueError(f"Invalid duration-limited demand-response offer {row.offer}")
                power[row.offer] = np.minimum(archive[row.offer], np.maximum(demand.get(node, 0.0), 0.0))
                costs[row.offer], technology[row.offer] = row.offer_eur_per_mwh, row.technology
                daily_hours[row.offer] = row.max_daily_hours

    definitions, storage, missing_inflows = _storage_profiles(stores, inflows, constraints,
                                                              weekly_checkpoints=weekly_checkpoints)
    paths = [root / name / target for name, targets in [
        (reference.name, ("summary.json", "nodes.csv", "corridors.csv", "demand_hourly_mw.npz")),
        (resource.name, ("summary.json", "renewable_capacity_factors.npz", "hydro_inflows.csv", "hydro_constraints.csv")),
        (supply.name, ("summary.json", "thermal_offers.csv", "renewable_capacity.csv", "storage_capacity.csv")),
    ] for target in targets]
    if hourly_offers.is_file():
        paths.extend((hourly_offers, hourly_power))
    if additional_demand_path.is_file():
        paths.append(additional_demand_path)
    if surplus_path.is_file():
        paths.append(surplus_path)
    if prosumer_load:
        paths.append(prosumer_path)
    if electrolyzer_capacity:
        paths.append(electrolyzer_path)
    paths.extend(restricted_paths)
    evidence = {"year": year, "weather": weather.lower(), "unmatched_weather_capacity_mw": missing_weather,
                "weather_coverage": weather_coverage(missing_weather),
                "stores_without_inflow": missing_inflows, "omitted_cross_border_corridors": skipped_corridors[["origin", "destination"]].values.tolist(),
                "shared_renewable_surplus_outside_market_nodes_mwh": excluded_surplus, "thermal_fixed_reduction_mw": fixed_reductions,
                "input_sha256": {str(path.relative_to(root)): _sha256(path) for path in paths}}
    if hourly_root is not None:
        evidence["conditioning_from_published_outputs"] = {
            **conditioning, "hourly_input_sha256": _sha256(conditioned_path),
            "hourly_receipt_sha256": _sha256(conditioned_path.with_name("summary.json")),
        }
    if source_demand:
        evidence["source_prosumer_and_ev_added_mwh"] = float(sum(load.sum() for load in additional_demand.values()))
    if daily_demand_response:
        evidence["demand_response_max_daily_hours"] = daily_hours
    return areas, demand, corridors, power, costs, technology, definitions, storage, evidence


def _eraa_corridors(path):
    directions = {}
    with np.load(path, allow_pickle=False) as archive:
        for name in archive:
            _, origin, destination = name.split(":")
            key = origin, destination
            directions[key] = directions.get(key, 0.0) + archive[name]
    pairs = sorted({tuple(sorted(key)) for key in directions})
    return pd.DataFrame(
        [(a, b, -directions.get((b, a), 0.0), directions.get((a, b), 0.0)) for a, b in pairs],
        columns=["origin", "destination", "lower_mw", "upper_mw"],
    )


def eraa_market_generation(generation):
    """Apply the same market eligibility and technology keys to dispatch and storage audits."""
    market = generation.loc[generation.market_status.isin({"Market", "Available on market"})
                            & generation.capacity_mw.gt(0)]
    return market.assign(technology=market.technology.replace(dict.fromkeys(ERAA_BATTERIES, "Battery")))


def _bridge_inputs(root, year, *, hydro_archive=None):
    folder = root / f"eraa-{year}"
    demand_path, ntc_path, factor_path = (folder / f"{name}.npz" for name in (
        "demand_hourly_mw", "ntc_hourly_mw", "renewable_capacity_factors"))
    generation_path, cost_path, capacity_path, inflow_path, constraint_path = (folder / f"{name}.csv" for name in (
        "generation_capacity", "thermal_costs", "storage_capacity", "hydro_inflows", "hydro_constraints"))
    demand = planning_profiles(demand_path, renewable=False)
    # Both ERAA editions list Ukraine as outside the modeled system, although the demand archive includes it.
    outside_scope = {node: float(profile.sum()) for node, profile in demand.items() if node == "UA00"}
    for node in outside_scope:
        del demand[node]
    factors = planning_profiles(factor_path, renewable=True)
    corridors = _eraa_corridors(ntc_path)
    generation = eraa_market_generation(pd.read_csv(generation_path))
    reference_cost = pd.read_csv(cost_path).set_index(["node", "technology"]).offer_eur_per_mwh
    storage_capacity = pd.read_csv(capacity_path).set_index(["node", "technology"])
    split = None
    if hydro_archive is not None:
        from euroenergy.eraa_hydro import resolve_closed_loop

        if year != 2026:
            raise ValueError("The reviewed hydro split applies only to the 2026 ERAA anchor")
        generation, split = resolve_closed_loop(hydro_archive, folder, generation, storage_capacity, corridors)
    inflows = _by_technology(pd.read_csv(inflow_path))
    constraints = _by_technology(pd.read_csv(constraint_path)) if constraint_path.is_file() else {}
    areas = set(demand) | set(generation.node) | set(corridors.origin) | set(corridors.destination)
    power, costs, technology, missing_weather, omitted, fallback = {}, {}, {}, {}, {}, []
    storage_rows = []
    storage_kinds = {**HYDRO_STORAGE, **dict.fromkeys(ERAA_BATTERIES, "Battery")}
    for (node, kind), capacity in generation.groupby(["node", "technology"]).capacity_mw.sum().items():
        identifier = f"{node}:{kind}"
        if kind in storage_kinds:
            if (node, kind) in storage_capacity.index:
                row = storage_capacity.loc[(node, kind), :]
                charge = row.charge_mw
                if pd.isna(charge):
                    charge = capacity if kind == "Battery" else 0.0
                    if kind == "Battery":
                        fallback.append(identifier)
                storage_rows.append((node, storage_kinds[kind], charge, capacity, row.energy_mwh, 0.92))
            else:
                omitted[identifier] = capacity
            continue
        if (node, kind) in reference_cost:
            availability, cost, label = capacity, reference_cost[node, kind], THERMAL[kind][0]
        elif kind in ERAA_WIND_SOLAR:
            availability = factors.get(f"{node}:{ERAA_WIND_SOLAR[kind]}")
            if availability is None and kind in ("Solar (PV)", "Solar roof-top PV"):
                availability = factors.get(f"{node}:LFSolarPV")
                if availability is not None:
                    fallback.append(identifier)
            if availability is None:
                missing_weather[identifier] = capacity
                continue
            availability, cost, label = availability * capacity, 0.0, "wind" if kind.startswith("Wind") else "solar"
        elif kind == "Run of river" and (node, "HRR") in inflows:
            availability = np.minimum(capacity, _expand_hydro(inflows[node, "HRR"], "source_value", total=True))
            cost, label = 0.0, "hydro"
        else:
            omitted[identifier] = capacity
            continue
        power[identifier], costs[identifier], technology[identifier] = availability, cost, label
    response_path = folder / "explicit_dsr.csv"
    response = pd.read_csv(response_path)
    unrestricted = response.loc[response.maximum_daily_hours.eq(24) & response.capacity_mw.gt(0) & response.node.isin(demand)]
    for (node, cost), capacity in unrestricted.groupby(["node", "price_eur_per_mwh"]).capacity_mw.sum().items():
        identifier = f"{node}:eraa-dsr:{cost}"
        power[identifier], costs[identifier], technology[identifier] = np.minimum(capacity, demand[node]), cost, "demand response"
    stores = pd.DataFrame(storage_rows, columns=["node", "technology", "charge_mw", "discharge_mw", "energy_mwh",
                                                "reported_efficiency"])
    conflicting_bounds = {}
    settings = {"power_scale": 1, "minimum_column": "MIN_RES_TECH", "maximum_column": "MAX_RES_TECH"} if year == 2026 else {}
    definitions, storage, missing_inflows = _storage_profiles(stores, inflows, constraints,
                                                              conflicting_bounds=conflicting_bounds, **settings)
    inputs = [folder / "summary.json", demand_path, ntc_path, factor_path, generation_path, cost_path,
              capacity_path, inflow_path, response_path]
    if constraint_path.is_file():
        inputs.append(constraint_path)
    evidence = {"year": year, "weather": ANCHORS[year][3], "unmatched_weather_capacity_mw": missing_weather,
                "omitted_market_capacity_mw": omitted, "fallback_profile_or_charge": fallback,
                "stores_without_inflow": missing_inflows, "conflicting_reservoir_bound_hours": conflicting_bounds,
                "demand_mwh_outside_eraa_scope": outside_scope, "unrestricted_demand_response_bands": len(unrestricted),
                "input_sha256": {str(path.relative_to(root)): _sha256(path) for path in inputs}}
    if split is not None:
        evidence["closed_loop_split"] = split
    return areas, demand, corridors, power, costs, technology, definitions, storage, evidence


def build_tyndp_scenario(reference_root, output, years, *, eraa_bridge=False, conditioned=False, hourly_root=None,
                         weekly_checkpoints=False, daily_demand_response=False, weighted_daily_demand_response=False,
                         weather_scenarios=(), source_demand=False, eraa_hydro_archive=None):
    """Assemble a planning-year dispatch prototype and report unmatched official inputs."""
    root, output = Path(reference_root), Path(output)
    years = sorted(set(years))
    if eraa_hydro_archive is not None and not eraa_bridge:
        raise ValueError("The 2026 hydro split requires the ERAA bridge")
    if not years or set(years) - set(YEARS):
        raise ValueError("Select one or more TYNDP planning years")
    if conditioned and source_demand:
        raise ValueError("Select source prosumer and EV demand or conditioning on published outputs")
    weather_year = {weather: year for year in years for weather in PUBLISHED_WEATHER[year]}
    selected = {}
    for weather in weather_scenarios:
        if weather not in weather_year:
            raise ValueError(f"{weather} is not a published weather case for the selected planning years")
        year = weather_year[weather]
        if year in selected:
            raise ValueError(f"Select only one weather case for {year}")
        selected[year] = weather
    weather_by_year = {year: selected.get(year, BASE_WEATHER[year]) for year in years}
    hourly_root = Path(hourly_root) if hourly_root is not None else root
    daily_demand_response = daily_demand_response or weighted_daily_demand_response
    year_inputs = [_year_inputs(root, year, weather, hourly_root=hourly_root if conditioned else None,
                                weekly_checkpoints=weekly_checkpoints,
                                daily_demand_response=daily_demand_response, source_demand=source_demand)
                   for year, weather in weather_by_year.items()]
    if eraa_bridge:
        year_inputs = [_bridge_inputs(root, year, hydro_archive=eraa_hydro_archive if year == 2026 else None)
                       for year in ANCHORS] + year_inputs
        years = [*ANCHORS, *years]
    areas, technologies, corridors, stores = set(), {}, {}, defaultdict(list)
    for nodes, _, links, _, _, taxonomy, definitions, _, _ in year_inputs:
        areas.update(nodes)
        technologies.update(taxonomy)
        for row in links.itertuples(index=False):
            corridors[f"{row.origin}--{row.destination}"] = [row.origin, row.destination]
        for name, definition in definitions.items():
            stores[name].append(definition)
    areas = sorted(areas)
    storage = {name: {**definitions[0], **{field: max(d[field] for d in definitions)
                                         for field in ("charge_mw", "discharge_mw", "energy_mwh")}}
               for name, definitions in stores.items()}
    profiles, phases = {}, []
    for year, (_, demand, links, power, costs, _, _, limits, _) in zip(years, year_inputs, strict=True):
        lower = {f"{r.origin}--{r.destination}": r.lower_mw for r in links.itertuples(index=False)}
        upper = {f"{r.origin}--{r.destination}": r.upper_mw for r in links.itertuples(index=False)}
        profile = {"demand_mw": {name: demand.get(name, 0.0) for name in areas},
                   "available_mw": {name: power.get(name, 0.0) for name in technologies},
                   "offer_eur_per_mwh": {name: costs.get(name, 0.0) for name in technologies},
                   "lower_mw": {name: lower.get(name, 0.0) for name in corridors},
                   "upper_mw": {name: upper.get(name, 0.0) for name in corridors}}
        for field in ("inflow_mw", *DATED_STORAGE_FIELDS):
            profile[field] = {name: limits.get(name, {}).get(field, 0.0) for name in storage}
        profiles[str(year)] = {field: {name: np.asarray(value).tolist() for name, value in series.items()}
                               for field, series in profile.items()}
        phases.append({"from_utc": f"{year}-01-01T00:00Z", "profiles_by_month": [str(year)] * 12})
    starting = profiles[str(years[0])]
    for name, unit in storage.items():
        low = np.atleast_1d(starting["minimum_energy_mwh"][name])[0]
        high = np.atleast_1d(starting["maximum_energy_mwh"][name])[0]
        unit["initial_mwh"] = float((low + high) / 2) if unit["kind"] == "reservoir" else 0.0

    config = {"name": "tyndp_2026_nt_plus_development", "basis": "TYNDP NT+ electricity-market dispatch prototype from dated market demand, reference transfers, thermal capacities and costs, and matched PECD weather. See source coverage before interpreting the dispatch.",
              "market": {"available_at_utc": "2026-12-03T23:00Z", "areas": areas, "corridors": corridors,
                         "offers": {name: name.split(":", 1)[0] for name in technologies}},
              "technology": technologies, "storage": storage, "profiles": profiles, "phases": phases,
              "weather_scenarios": weather_by_year,
              "aggregate_identical_hours": True, "interpolate_dated_storage": True, "initialize_dated_storage": True}
    response_assumption = ("Demand-response bands with 24-hour availability enter at their published activation price. "
                           "The source's administrative bands are labeled separately.")
    if daily_demand_response:
        if not weighted_daily_demand_response:
            config["certify_demand_response_with_lp"] = True
        budget_key = ("demand_response_max_daily_weighted_hours_by_profile" if weighted_daily_demand_response
                      else "demand_response_max_daily_hours_by_profile")
        config[budget_key] = {
            str(year): inputs[-1]["demand_response_max_daily_hours"]
            for year, inputs in zip(years, year_inputs, strict=True) if "demand_response_max_daily_hours" in inputs[-1]
        }
        if weighted_daily_demand_response:
            response_assumption += (" TYNDP bands with shorter limits enter at their published activation price. "
                                    "Each UTC day's budget counts an interval in proportion to the share of "
                                    "available capacity dispatched.")
        else:
            response_assumption += (" TYNDP bands with shorter limits enter at their published activation price, "
                                    "with every active quarter charged to the corresponding UTC source day's time budget.")
    else:
        response_assumption += " Bands subject to stricter daily use limits are omitted."
    demand_assumption = (
        "The development case uses dated e-market native demand and fixed EV charging profiles when present."
    )
    if source_demand:
        demand_assumption = (
            "The case combines e-market and prosumer native demand in the parent bidding zone. Published fixed EV "
            "battery demand uses the source charging efficiencies. Flexible EV energy follows weekday and weekend "
            "driving profiles. Rooftop PV supplies the parent zone."
        )
    coverage = {"planning_years": years, "source_hours_per_weather_year": len(HOURS), "areas": len(areas),
                "offers": len(technologies), "corridors": len(corridors), "stores": len(storage),
                "annual_inputs": [inputs[-1] for inputs in year_inputs],
                "assumptions": ["Thermal dispatch uses installed MW less the reported fixed generation reduction when supplied. Forced outages and unit commitment are pending.",
                                demand_assumption,
                                "The development case omits unpaired renewable profiles, extra-market transfers and endogenous sector flexibility.",
                                "Hydro uses native inflow totals, reservoir fractions and maximum power. Weekly turbine energy and minimum output constraints are pending.",
                                response_assumption,
                                "For shared renewables with a published residual electricity profile, only the surplus after the source's hydrogen allocation is offered to the electricity market.",
                                "Pump efficiency is 0.8. Reservoirs start midway between the first reachable lower and upper bounds. Battery efficiency uses the first installed year's value (0.92 round trip in ERAA if present).",
                                "Charging and discharging each carry a 0.01 EUR/MWh cycling cost.",
                                "Storage capacities, bounds, and inflows interpolate between the planning dates to maintain physical continuity.",
                                f"This case starts in {years[0]}."]}
    if eraa_bridge:
        coverage["assumptions"].append("The 2026 and 2028 anchors use ERAA 2024 and ERAA 2025 inputs. The bridge uses a representative thermal offer per fuel, available market capacity and summed directional NTCs. Ukraine is outside the scope of both ERAA anchors. The bridge omits unpaired offers and flexible load.")
        coverage["assumptions"].append("Conflicting ERAA reservoir bounds fall back to the installed energy range for their affected hours. Coverage lists every affected store.")
    if conditioned:
        config["name"] += "_conditioned_on_nt_plus_outputs"
        config["signed_market_demand"] = True
        config["basis"] += " The planning phases use published NT+ fixed load, electrolysis, market EV schedules, prosumer exchange and inferred weekly nuclear limits."
        coverage["assumptions"].append(
            "This case conditions on published NT+ model outputs. Aggregate electricity loads default to hourly market demand shares. "
            "Aggregate prosumer exchanges use zonal prosumer demand, including fixed behind-the-meter EV charging, when all series are available. "
            "Aggregate electrolyzer load uses dated zonal grid-connection capacity shares when all zones are covered and the national profile fits those limits. "
            "Hourly e-market EV schedules replace fixed charging where available. Net prosumer exchanges include rooftop PV output, which is removed from direct market supply in those zones. "
            "The nuclear limit is the peak published nuclear dispatch in each source-model week, capped at thermal capacity after fixed reductions."
        )
    if source_demand:
        config["name"] += "_with_source_prosumer_and_ev_demand"
        config["basis"] += " Planning-phase demand includes source-based prosumer load and passenger EV charging."
    if eraa_hydro_archive is not None:
        coverage["assumptions"].append("The 2026 DE00 closed-loop total is split using the DE00 and LUV1 hydro ratings. Market participation is inferred from the aggregate.")
    if weekly_checkpoints:
        coverage["assumptions"].append("The planning phases enforce weekly reservoir level ranges in the first source-model hour of each week. Installed energy bounds remain active between checkpoints.")
    output.mkdir(parents=True, exist_ok=True)
    (output / "scenario.json").write_text(json.dumps(config, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
    coverage["scenario_sha256"] = _sha256(output / "scenario.json")
    (output / "coverage.json").write_text(json.dumps(coverage, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return coverage
