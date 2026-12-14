"""Extend a dated NT+ electricity case with an input-based hydrogen market."""

import json
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.sources import _sha256
from euroenergy.tyndp_costs import CARBON
from euroenergy.tyndp_reference import HOURS, SOURCE_CLOCK, _electrolyzer_links, _read_book, published_weather
from euroenergy.tyndp_supply import _fuel_assumptions


SYNTHETIC_FUEL_NAMES = {"sng": "sng", "e_liquids": "e-liquids"}
# The published Slovak dashboard assigns both hydrogen heat pumps to SK00RETE.
HEAT_PROSUMER_AREAS = {"SK0E": "SK00", "SK0W": "SK00"}


def _hydrogen_node(name):
    return f"H2:{name}"


def _source_rows(path, member, columns, *, sheet=None):
    with closing(_read_book(path, member)) as book:
        rows = (book[sheet] if sheet else book.active).iter_rows(max_col=len(columns), values_only=True)
        if next(rows) != columns:
            raise ValueError(f"{member}: unexpected hydrogen input columns")
        return [row for row in rows if row[0] is not None]


def _weather_demand(path, member, weather, *, sheets=None):
    values = {}
    with closing(_read_book(path, member)) as book:
        for sheet in book if sheets is None else (book[name] for name in sorted(sheets)):
            header = next(sheet.iter_rows(min_row=11, max_row=11, values_only=True))
            if header[:2] != ("Date", "Hour") or header.count(weather) != 1:
                raise ValueError(f"{member}/{sheet.title}: unexpected clock or weather case")
            column = header.index(weather)
            rows = list(sheet.iter_rows(min_row=12, max_col=column + 1, values_only=True))
            if [row[:2] for row in rows] != SOURCE_CLOCK:
                raise ValueError(f"{member}/{sheet.title}: invalid hydrogen demand clock")
            series = np.array([row[column] for row in rows], dtype=float)
            if np.isnan(series).all():
                continue
            if not np.isfinite(series).all() or (series < 0).any():
                raise ValueError(f"{member}/{sheet.title}: invalid hydrogen demand")
            values[sheet.title] = series.tolist()
    return values


def _prosumer_wheeling(path):
    rows = _source_rows(
        path, "Line-data/WHEELING_CHARGES.xlsx", (
            "NODE", "WHEELING CHARGE eMARKET - PROSUMER [€/MWh]", "WHEELING CHARGE PROSUMER - eMARKET [€/MWh]",
        ), sheet="Prosumer",
    )
    costs = {node: (float(forward), float(reverse)) for node, forward, reverse in rows}
    if len(costs) != len(rows) or not np.isfinite(list(costs.values())).all() or np.any(np.asarray(list(costs.values())) < 0):
        raise ValueError("Invalid or repeated prosumer wheeling charges")
    return costs


def _add_hybrid_heat(config, root, year, weather, methane_eur_per_gj):
    heat_zip = root / "Heat.zip"
    market, profile = config["market"], config["profiles"][str(year)]
    electricity = set(market["areas"]) - set(market["hydrogen_areas"]) - set(market.get("synthetic_fuel_areas", ()))
    wheeling = _prosumer_wheeling(root / "Line-data.zip")
    configurations = {}
    coverage = {"fuel_cases": {}, "unmapped_heat_demands": {}, "unmatched_boiler_paths": {}, "mapped_prosumer_areas": {},
                "prosumer_model": "Parent market with input wheeling charge"}
    for fuel, product in (("H2", "Hydrogen"), ("CH4", "Methane")):
        demand = _weather_demand(root / "Demand.zip", f"Demand/{year}/Thermal_energy_{product}_{year}.xlsx", weather)
        pump_rows = _source_rows(heat_zip, f"Heat/HHP_{fuel}_HEATPUMPS.xlsx", (
            "YEAR", "NODE", "NODE_FROM", "NODE_TO", "BACKUP_CARRIER", "HP_NAME", "MAX_CAPACITY [GJ/h]", "SCENARIO",
        ))
        boiler_rows = _source_rows(heat_zip, f"Heat/HHP_{fuel}_BOILERS.xlsx", (
            "YEAR", "NODE", "E_NODE_CONNECTED", "NODE_FROM", "NODE_TO", "BACKUP_CARRIER", "BOILER_NAME",
            "MAX_CAPACITY [GJ/h]", f"{fuel}_BOILER_HEAT_RATE [GJ/GJ]", "SCENARIO",
        ))
        selected_pumps = list(dict.fromkeys(row for row in pump_rows if row[0] == year and row[-1] == "All"))
        selected_boilers = list(dict.fromkeys(row for row in boiler_rows if row[0] == year and row[-1] == "All"))
        pumps = {row[3]: row for row in selected_pumps}
        if len(pumps) != len(selected_pumps):
            raise ValueError(f"{year}/{fuel}: competing heat pump definitions for the same heat node")
        boilers = {}
        for row in selected_boilers:
            boilers.setdefault(row[4], []).append(row)
        device_names = ({row[5]: row[3] for row in selected_pumps} if fuel == "H2"
                        else {row[6]: row[4] for row in selected_boilers})
        mapped = 0
        covered_mwh = 0.0
        for device, raw in demand.items():
            heat_load = np.asarray(raw) / 3.6
            if not np.any(heat_load):
                continue
            destination = device_names.get(device)
            if destination not in pumps or destination not in boilers:
                coverage["unmapped_heat_demands"][device] = {
                    "reason": "No matching heat pump and boiler pair in the planning-year templates",
                    "demand_mwh_heat": float(heat_load.sum()),
                }
                continue
            _, node, prosumer, _, pump_fuel, _, pump_limit, _ = pumps[destination]
            if pump_fuel != fuel or pump_limit != 99999:
                raise ValueError(f"{device}: incompatible hybrid heat source properties")
            market_area = HEAT_PROSUMER_AREAS.get(node, node)
            if market_area not in electricity:
                coverage["unmapped_heat_demands"][device] = {
                    "reason": "No matching modeled electricity area", "electricity_area": market_area,
                    "demand_mwh_heat": float(heat_load.sum()),
                }
                continue
            if market_area not in wheeling:
                raise ValueError(f"{node}: active heat pump requires a published prosumer wheeling charge")
            if market_area != node:
                coverage["mapped_prosumer_areas"][node] = market_area
            pathways = {}
            for _, boiler_node, connected, origin, _, boiler_fuel, name, limit, rate, _ in boilers[destination]:
                if (boiler_node != node or connected != prosumer or boiler_fuel != fuel or name in pathways
                        or limit != 99999 or not np.isfinite(rate) or rate < 1):
                    raise ValueError(f"{device}: incompatible hybrid boiler source properties")
                hydrogen = _hydrogen_node(origin) if fuel == "H2" else None
                if hydrogen is not None and hydrogen not in market["hydrogen_areas"]:
                    coverage["unmatched_boiler_paths"][name] = hydrogen
                else:
                    pathways[name] = hydrogen, float(rate)
            zone = f"heat:{destination}"
            if zone in configurations:
                raise ValueError(f"{device}: duplicate heat balance {zone}")
            configurations[zone] = (market_area, pathways, heat_load, wheeling[market_area][0])
            mapped += 1
            covered_mwh += heat_load.sum()
        coverage["fuel_cases"][fuel] = {"mapped_zones": mapped, "modeled_heat_demand_mwh": float(covered_mwh)}
    if not configurations:
        raise ValueError(f"{year}/{weather}: no hybrid heat demand is connected to the modeled market")
    factors = _weather_demand(heat_zip, f"Heat/COP_{year}.xlsx", weather,
                              sheets={node for node, *_ in configurations.values()})
    conversion_profiles = {}
    market["heat_areas"] = list(configurations)
    market["areas"].extend(configurations)
    for zone, (node, pathways, load, charge) in configurations.items():
        cop = np.round(np.asarray(factors[node]), 3)
        if (cop <= 0).any():
            raise ValueError(f"{node}: invalid rounded heat pump conversion factors")
        pump = f"heat:pump:{zone.removeprefix('heat:')}"
        market["corridors"][pump] = [node, zone]
        market["conversion_links"][pump] = {
            "efficiency": 1.0, "cost_eur_per_mwh_received": 0.0, "cost_eur_per_mwh_drawn": charge,
        }
        conversion_profiles[pump] = cop.tolist()
        profile["demand_mw"][zone] = load.tolist()
        profile["lower_mw"][pump], profile["upper_mw"][pump] = 0.0, (load / cop).tolist()
        for name, (hydrogen, rate) in pathways.items():
            boiler = f"heat:boiler:{name}"
            if hydrogen is None:
                market["offers"][boiler] = zone
                config["technology"][boiler] = "methane heat boiler"
                profile["available_mw"][boiler] = load.tolist()
                profile["offer_eur_per_mwh"][boiler] = 3.6 * methane_eur_per_gj * rate
            else:
                market["corridors"][boiler] = [hydrogen, zone]
                market["conversion_links"][boiler] = {"efficiency": 1.0 / rate, "cost_eur_per_mwh_received": 0.0}
                profile["lower_mw"][boiler], profile["upper_mw"][boiler] = 0.0, (load * rate).tolist()
    market["variable_conversions"] = list(conversion_profiles)
    config["conversion_factors_by_profile"] = {str(year): conversion_profiles}
    config["name"] += "_and_hybrid_heat"
    config["basis"] += " Weather-dependent electric heat pumps compete with methane and hydrogen boilers."
    return {
        **coverage, "heat_archive_sha256": _sha256(heat_zip), "cop_rounding_decimal_places": 3,
        "methane_reference_eur_per_mwh_fuel": 3.6 * methane_eur_per_gj,
        "hydrogen_boiler_rate_basis": "Published input heat rate in GJ of hydrogen per GJ of delivered heat",
    }


def _import_offers(path, year):
    rows = _source_rows(path, "Hydrogen/H2 IMPORTS GENERATORS PROPERTIES.xlsx", (
        "YEAR", "SCENARIO", "CORRIDOR", "NODE FROM", "NODE TO", "MAX CAPACITY [MW]",
        "OFFER QUANTITY [MW]", "OFFER PRICE [€/MWh]", "MAX ENERGY YEAR [GWh]", "Type", "Fuel", "CORRIDOR_YEAR",
    ))
    with closing(_read_book(path, "Hydrogen/H2 IMPORT PROFILES.xlsx")) as book:
        source = book.active.values
        header = next(source)
        if not header or header[0] != "Hour":
            raise ValueError("Unexpected clock in hydrogen import availability profiles")
        by_hour = list(source)
        if [row[0] for row in by_hour] != list(range(1, len(HOURS) + 1)):
            raise ValueError("Hydrogen import profiles require the standard 8,760-hour clock")
    offers = {}
    for target, scenario, name, origin, destination, rating, quantity, price, budget, _, _, profile in rows:
        if (target, scenario) != (year, "All"):
            continue
        if budget is not None:
            raise ValueError(f"{name}: annual import quotas require an intertemporal budget")
        if (rating, quantity) == ("TIME-SERIES-DATA", "TIME-SERIES-DATA"):
            if header.count(profile) != 1:
                raise ValueError(f"{name}: missing or repeated hourly hydrogen import profile")
            index = header.index(profile)
            cap = np.asarray([row[index] for row in by_hour], dtype=float)
        else:
            cap = np.asarray(min(float(rating), float(quantity)))
        if not np.isfinite(cap).all() or np.any(cap < 0) or not np.isfinite(float(price)) or name in offers:
            raise ValueError(f"{name}: invalid hydrogen import offer")
        offers[name] = (destination, cap.tolist(), float(price), f"{origin}-{destination}")
    return offers


def _reforming_offers(path, year, methane_price):
    rows = _source_rows(path, "Hydrogen/SMR.xlsx", (
        "Object", "Name", "Fuels", "NODE", "YEAR", "SCENARIO", "CAPACITY [MW]",
        "HEAT RATE [GJ/MWh]", "VO&M CHARGE [€/MWh]", "CCS", "COUNTRY",
    ))
    offers = {}
    for _, name, fuel, node, target, scenario, capacity, heat_rate, variable_cost, _, _ in rows:
        if (target, scenario) == (year, "All") and capacity > 0:
            offers[f"reformer:{node}:{name}"] = (node, float(capacity), methane_price * heat_rate + variable_cost, fuel)
    rows = _source_rows(path, "Hydrogen/PYROLISIS.xlsx", (
        "COUNTRY", "NODE", "YEAR", "SCENARIO", "CAPACITY [MW]", "HEAT RATE [GJ/MWh] (pr H2)",
        "VO&M CHARGE [€/MWh]",
    ))
    for _, node, target, scenario, capacity, heat_rate, variable_cost in rows:
        if (target, scenario) == (year, "All") and capacity > 0:
            offers[f"pyrolysis:{node}"] = (node, float(capacity), methane_price * heat_rate + variable_cost, "pyrolysis")
    return offers


def _shared_renewable_hydrogen(path, p2g_path, year, weather, hydrogen_areas):
    rows = _source_rows(p2g_path, "P2G/P2G_SRES_Lines_template.xlsx", (
        "YEAR", "SCENARIO", "NODE_FROM", "NODE_TO", "LINE_NAME", "MAX_FLOW [MW]",
        "LOSS_INCREMENT", "WHEELING_CHARGE [€/MWh]",
    ), sheet="TEMPLATE")
    offers = {}
    with ZipFile(path) as source:
        members = {member for member in source.namelist()
                   if member.startswith(f"SRES/{year}/") and member.endswith("_SumGenH2.csv")}
        used = set()
        for target, scenario, _, destination, name, rated, loss, cost in rows:
            if (target, scenario) != (year, "All") or loss is None or rated <= 0 or _hydrogen_node(destination) not in hydrogen_areas:
                continue
            member = f"SRES/{year}/SRES_{destination}_{year}_SumGenH2.csv"
            if member in used or name in offers or not 0 <= loss < 1:
                raise ValueError(f"{name}: invalid or ambiguous shared renewable profile")
            with source.open(member) as stream:
                frame = pd.read_csv(stream, skiprows=10, usecols=["Date", "Hour", weather])
            if list(frame[["Date", "Hour"]].itertuples(index=False, name=None)) != SOURCE_CLOCK:
                raise ValueError(f"{member}: the shared electrolyzer profile has the wrong standard-year clock")
            electrical_input = frame[weather].to_numpy(dtype=float)
            if not np.isfinite(electrical_input).all() or np.any(electrical_input < 0):
                raise ValueError(f"{member}: invalid shared electrolyzer input")
            offers[name] = (destination, (np.minimum(electrical_input, rated) * (1 - loss)).tolist(), float(cost))
            used.add(member)
    return offers, sorted(members - used)


def _dedicated_renewable_hydrogen(p2g_path, factors_path, year, weather):
    source = json.loads(factors_path.with_name("summary.json").read_bytes())
    if (source.get("target_year"), source.get("weather_scenario")) != (year, weather):
        raise ValueError("Dedicated renewable proxy factors must match the planning year and weather")
    generators = _source_rows(p2g_path, "P2G/P2G_DRES_Generator_template.xlsx", (
        "YEAR", "SCENARIO", "NODE", "NAME", "CAPACITY [MW]", "RATING_FACTOR",
    ), sheet="TEMPLATE")
    links = _source_rows(p2g_path, "P2G/P2G_DRES_Lines_template.xlsx", (
        "YEAR", "SCENARIO", "NODE_FROM", "NODE_TO", "LINE_NAME", "MAX_FLOW [MW]",
        "LOSS_INCREMENT", "WHEELING_CHARGE [€/MWh]",
    ), sheet="TEMPLATE")
    generation, proxy_files, unmatched = {}, {}, []
    with np.load(factors_path, allow_pickle=False) as factors:
        for target, scenario, node, name, rated, source_profile in generators:
            if (target, scenario) != (year, "All") or not rated:
                continue
            area = node.removesuffix("_DRES")
            technology = name.removeprefix(f"{node}_")
            kind = {"Wind_Onshore": "Wind_Onshore", "Wind_Offshore": "Wind_Offshore",
                    "Solar": "Solar_PV_Utility"}.get(technology)
            key = f"{area}:{kind}"
            if key not in factors:
                unmatched.append(source_profile)
                continue
            capacity = factors[key]
            if (capacity.shape != (len(HOURS),) or not np.isfinite(capacity).all()
                    or (capacity < 0).any() or (capacity > 1).any() or rated < 0):
                raise ValueError(f"{name}: invalid dedicated renewable proxy generation inputs")
            generation[node] = generation.get(node, 0.0) + rated * capacity
            proxy_files[source_profile] = key
    connections = {}
    for target, scenario, node, destination, name, rated, loss, cost in links:
        if (target, scenario) != (year, "All") or not rated:
            continue
        if not 0 <= loss < 1 or rated < 0:
            raise ValueError(f"{name}: invalid dedicated renewable conversion link")
        connections.setdefault(node, []).append((destination, name, float(rated), 1 - loss, float(cost)))
    return generation, connections, proxy_files, unmatched


def _synthetic_fuel_inputs(demand_zip, hydrogen_zip, year, weather):
    demand = _weather_demand(demand_zip, f"Demand/{year}/SYNTHETIC_FUELS_{year}.xlsx", weather)
    if demand.keys() != SYNTHETIC_FUEL_NAMES.keys() or any(
        not np.all(np.asarray(values) == values[0]) or values[0] <= 0 for values in demand.values()
    ):
        raise ValueError("Synthetic fuel demand requires constant positive SNG and e-liquid profiles")
    generator_rows = _source_rows(hydrogen_zip, "Hydrogen/SYNTHETIC FUEL GENERATORS PROPERTIES.xlsx", (
        "YEAR", "SCENARIO", "GENERATOR (CO2/E-FUELI IMPORTS/SNG IMPORTS)", "MAX CAPACITY [MW]",
        "OFFER QUANTITY [MW]", "OFFER PRICE [€/MWh_h2]", "MAX ENERGY YEAR [GWh] (CO2: ktonnes)",
    ))
    offers = {}
    for target, scenario, fuel, capacity, quantity, price, budget in generator_rows:
        if (target, scenario) != (year, "All"):
            continue
        if (fuel in offers or any(not np.isfinite(value) or value < 0 for value in (capacity, quantity, price, budget))):
            raise ValueError(f"{fuel}: invalid or repeated synthetic fuel offer")
        offers[fuel] = (capacity, quantity, price, budget)
    if offers.keys() != set(SYNTHETIC_FUEL_NAMES.values()) | {"CO2-Synfuels"}:
        raise ValueError("Synthetic fuel market needs SNG imports, e-liquid imports and a CO2 budget")
    # The published methodology specifies unconstrained synthetic fuel imports.
    # With no exports or storage, each node's flat demand is a sufficient import offer.
    import_prices = {}
    for node, fuel in SYNTHETIC_FUEL_NAMES.items():
        capacity, quantity, price, budget = offers[fuel]
        if (capacity, quantity, budget) != (99999, 99999, 99999):
            raise ValueError(f"{fuel}: import entries differ from the documented unconstrained case")
        import_prices[node] = float(price)
    ratios = {}
    for target, scenario, fuel, ratio in _source_rows(hydrogen_zip, "Hydrogen/CO2 SYNTHETIC FUEL RATIOS.xlsx", (
        "YEAR", "SCENARIO", "SYNTHETIC FUEL (E-Fuel i / SNG)", "CO2 - H2 RATIO [kg CO2/MWh H2]",
    )):
        if (target, scenario) != (year, "All"):
            continue
        if fuel in ratios or not np.isfinite(ratio) or ratio <= 0:
            raise ValueError(f"{fuel}: invalid or repeated carbon-to-hydrogen ratio")
        ratios[fuel] = ratio / 1000
    if ratios.keys() != set(SYNTHETIC_FUEL_NAMES.values()):
        raise ValueError("Synthetic fuel carbon ratios need both fuel types")
    routes = {}
    for target, scenario, name, origin, destination, fuel, capacity in _source_rows(
        hydrogen_zip, "Hydrogen/SYNTHETIC FUEL LINES 2026.xlsx", (
            "YEAR", "SCENARIO", "CORRIDOR", "NODE FROM", "NODE TO", "SYNTHETIC FUEL (E-FUEL / SNG)",
            "H2 - SYNTHETIC FUEL MAX CAPACITY [MW_h2]",
        ), sheet="H2 LIMITS",
    ):
        if (target, scenario) != (year, "All"):
            continue
        if (name in routes or SYNTHETIC_FUEL_NAMES.get(destination) != fuel
                or not np.isfinite(capacity) or capacity < 0):
            raise ValueError(f"{name}: invalid or repeated synthetic fuel route")
        routes[name] = (origin, destination, float(capacity), ratios[fuel])
    return demand, import_prices, routes, float(offers["CO2-Synfuels"][-1] * 1000)


def build_tyndp_hydrogen_scenario(inputs, archive_root, output, year, weather, *, dedicated_factors=None,
                                 synthetic_fuels=False, hybrid_heat=False):
    """Build a coupled dispatch experiment using published hydrogen network inputs."""
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise ValueError('Install the workbook reader with pip install -e ".[metered]"') from None
    weather = published_weather(year, weather)
    inputs, root, output = map(Path, (inputs, archive_root, output))
    if (output / "scenario.json").resolve() == inputs.resolve():
        raise ValueError("Write the coupled case to a separate directory")
    config = json.loads(inputs.read_bytes())
    label = str(year)
    if (config.get("weather_scenarios") != {label: weather} or set(config["profiles"]) != {label}
            or config.get("signed_market_demand") or config["market"].get("hydrogen_areas")
            or config["market"].get("synthetic_fuel_areas") or config["market"].get("heat_areas")):
        raise ValueError("Use a single-year input-based NT+ electricity case with matching weather and date")
    market, profile, stores = config["market"], config["profiles"][label], config["storage"]
    electricity = set(market["areas"])
    h2_areas = set()
    conversion_links = {}
    demand_zip = root / "Demand.zip"
    hydrogen_zip = root / "Hydrogen.zip"
    lines_zip = root / "Line-data.zip"
    p2g_zip = root / "P2G.zip"
    sres_zip = root / "SRES.zip"

    def area(name):
        zone = _hydrogen_node(name)
        h2_areas.add(zone)
        profile["demand_mw"].setdefault(zone, 0.0)
        return zone

    def link(name, origin, destination, lower, upper, *, conversion=None):
        if name in market["corridors"]:
            raise ValueError(f"Duplicated scenario corridor {name}")
        market["corridors"][name] = [origin, destination]
        profile["lower_mw"][name], profile["upper_mw"][name] = lower, upper
        if conversion is not None:
            efficiency, cost = conversion
            conversion_links[name] = {"efficiency": efficiency, "cost_eur_per_mwh_received": cost}

    def offer(name, node, capacity, price, technology):
        if name in market["offers"]:
            raise ValueError(f"Duplicated scenario offer {name}")
        market["offers"][name] = area(node)
        config["technology"][name] = technology
        profile["available_mw"][name], profile["offer_eur_per_mwh"][name] = capacity, price

    direct_demand = {}
    for number in (1, 2):
        values = _weather_demand(demand_zip, f"Demand/{year}/Hydrogen_Zone {number}_{year}.xlsx", weather)
        if direct_demand.keys() & values.keys():
            raise ValueError("Native demand repeats a hydrogen zone across the input workbooks")
        direct_demand.update(values)
    for node, demand in direct_demand.items():
        profile["demand_mw"][area(node)] = demand
    imports = _import_offers(hydrogen_zip, year)
    imported_routes = {spec[3] for spec in imports.values()}
    for name, (node, capacity, price, _) in imports.items():
        offer(f"H2:import:{name}", node, capacity, price, "hydrogen import")
    rows = _source_rows(lines_zip, "Line-data/ReferenceGrid_Hydrogen.xlsx", (
        "Border", "Summary Direction 1", "Summary Direction 2",
    ), sheet=f"Year_{year}")
    for name, forward, reverse in rows:
        if name in imported_routes or (not forward and not reverse):
            continue
        origin, destination = name.split("-")
        link(f"H2:grid:{name}", area(origin), area(destination), -float(reverse or 0), float(forward or 0))

    electrolyzers = _electrolyzer_links(p2g_zip, year)
    unmatched_electrolyzers = []
    destination_by_electricity = {}
    for row in electrolyzers.itertuples(index=False):
        if row.capacity_mw <= 0:
            continue
        if row.node not in electricity:
            unmatched_electrolyzers.append(row.line)
            continue
        link(f"P2G:{row.line}", row.node, area(row.hydrogen_node), 0.0, row.capacity_mw,
             conversion=(1 - row.loss_fraction, row.wheeling_charge_eur_per_mwh))
        destination_by_electricity.setdefault(row.node, set()).add(row.hydrogen_node)
    fuel, common, factors, fuel_paths = _fuel_assumptions(load_workbook, root, year)
    for name, (node, capacity, price, technology) in _reforming_offers(
        hydrogen_zip, year, fuel["Natural Gas"],
    ).items():
        offer(f"H2:{name}", node, capacity, price, technology)
    turbine_connections = {}
    for name, node in list(market["offers"].items()):
        if config["technology"][name] != "Hydrogen":
            continue
        fuel_type = name.split(":", 2)[-1]
        efficiency, variable_cost = common["Hydrogen", fuel_type]
        carbon_cost = 3.6 * factors["Hydrogen", fuel_type] / 1000 * fuel[CARBON] / efficiency
        connected = destination_by_electricity.get(node, set())
        national_node = f"{node[:2]}h2"
        if len(connected) == 1:
            hydrogen_node = next(iter(connected))
        elif _hydrogen_node(national_node) in h2_areas:
            hydrogen_node = national_node
        else:
            raise ValueError(f"{name}: no unique hydrogen supply zone")
        available = np.asarray(profile["available_mw"][name], dtype=float)
        link(f"H2-to-power:{name}", area(hydrogen_node), node, 0.0, (available / efficiency).tolist(),
             conversion=(efficiency, variable_cost + carbon_cost))
        profile["available_mw"][name] = 0.0
        turbine_connections[name] = hydrogen_node

    if config.get("initialize_dated_storage"):
        config["initialize_dated_storage"] = False
        for name, store in stores.items():
            low = np.atleast_1d(profile["minimum_energy_mwh"][name])[0]
            high = np.atleast_1d(profile["maximum_energy_mwh"][name])[0]
            store["initial_mwh"] = float((low + high) / 2 if store["kind"] == "reservoir" else low)
    rows = _source_rows(hydrogen_zip, "Hydrogen/H2 STORAGES.xlsx", (
        "NODE", "Flexibility", "YEAR", "SCENARIO", "H2 ZONE", "CAPACITY [GWh]", "MAX POWER [MW]",
        "MAX LOAD [MW]", "CHARGE EFFICIENCY [%]", "DISCHARGE EFFICIENCY [%]", "Initial SoC [GWh]",
    ))
    for node, kind, target, scenario, _, energy, withdrawal, injection, charge, discharge, initial in rows:
        if (target, scenario) != (year, "All") or not energy:
            continue
        name = f"H2:store:{node}:{kind}"
        if name in stores:
            raise ValueError(f"Duplicate hydrogen storage asset {name}")
        stores[name] = {"area": area(node), "kind": "battery", "charge_mw": injection, "discharge_mw": withdrawal,
                        "energy_mwh": 1000 * energy, "initial_mwh": 1000 * initial,
                        "charge_efficiency": charge / 100, "discharge_efficiency": discharge / 100,
                        "retained_value_eur_per_mwh": 0.0}
        profile["inflow_mw"][name] = 0.0
        for field, value in (("minimum_energy_mwh", 0.0), ("maximum_energy_mwh", 1000 * energy),
                             ("charge_limit_mw", injection), ("discharge_limit_mw", withdrawal)):
            if field in profile:
                profile[field][name] = value
    shared, unpaired_shared = _shared_renewable_hydrogen(sres_zip, p2g_zip, year, weather, h2_areas)
    for name, (node, capacity, price) in shared.items():
        offer(f"H2:shared:{name}", node, capacity, price, "shared renewable hydrogen")
    dedicated_receipt = None
    if dedicated_factors is not None:
        factors_path = Path(dedicated_factors)
        generation, connections, proxy_files, unmatched = _dedicated_renewable_hydrogen(p2g_zip, factors_path, year, weather)
        for node, potential in generation.items():
            lines = connections.get(node, ())
            if not lines or len({(efficiency, price) for _, _, _, efficiency, price in lines}) != 1:
                raise ValueError(f"{node}: expected dedicated links with a common hydrogen yield and operating cost")
            _, _, _, efficiency, cost = lines[0]
            capacity = np.minimum(potential, sum(rating for _, _, rating, _, _ in lines)) * efficiency
            source_node = lines[0][0]
            if len(lines) > 1:
                source_node = f"dedicated:{node}"
                for destination, name, rating, _, _ in lines:
                    link(f"H2:dedicated:{name}", area(source_node), area(destination), 0.0, rating * efficiency)
            offer(f"H2:dedicated:{node}", source_node, capacity.tolist(), cost, "dedicated renewable hydrogen")
        dedicated_receipt = {"proxy_factors_sha256": _sha256(factors_path), "proxy_mapping_by_source_profile": proxy_files,
                             "unmatched_source_profiles": unmatched}
    market["hydrogen_areas"] = sorted(h2_areas)
    market["areas"].extend(market["hydrogen_areas"])
    market["conversion_links"] = conversion_links
    config["name"] += "_with_native_hydrogen_dispatch"
    config["basis"] += " Grid electrolysis and hydrogen-fired power respond to a coupled native hydrogen balance."
    coverage = {
        "year": year, "weather_scenario": weather, "base_scenario_sha256": _sha256(inputs),
        "input_sha256": {file.name: _sha256(file) for file in (demand_zip, hydrogen_zip, lines_zip, p2g_zip, sres_zip, *fuel_paths)},
        "electricity_areas": len(electricity), "hydrogen_areas": len(h2_areas),
        "native_hydrogen_demand_mwh": sum(float(np.sum(series)) for series in direct_demand.values()),
        "unmatched_electrolyzer_links": unmatched_electrolyzers, "turbine_connections": turbine_connections,
        "shared_renewable_hydrogen_available_mwh": {name: float(sum(capacity)) for name, (_, capacity, _) in shared.items()},
        "unpaired_shared_hydrogen_profiles": unpaired_shared,
        "assumptions": [
            "Hydrogen-to-power supply zones use the unique local grid electrolyzer destination or the national hydrogen node.",
            "Reforming and pyrolysis offers include natural gas and variable operating expenses.",
            "Imported hydrogen is offered at the destination with published hourly or rated availability.",
            "Shared renewables use the published partition into electricity surplus and an available electrolyzer input profile.",
            "Residual reformer emissions costs, ramp limits and terminal hydrogen stocks remain open.",
        ],
    }
    if dedicated_receipt is not None:
        coverage["dedicated_renewable_proxy"] = dedicated_receipt
        coverage["assumptions"].append("Dedicated renewable generation uses PECD factors from the matching area and technology.")
    else:
        coverage["assumptions"].append("Dedicated renewable generation requires a matched PECD factor input for this experiment.")
    if synthetic_fuels:
        synthetic_demand, import_prices, routes, capacity = _synthetic_fuel_inputs(demand_zip, hydrogen_zip, year, weather)
        fuel_areas = {node: f"synfuel:{node}" for node in synthetic_demand}
        market["synthetic_fuel_areas"] = list(fuel_areas.values())
        market["areas"].extend(fuel_areas.values())
        for node, zone in fuel_areas.items():
            import_offer = f"synfuel:import:{node}"
            market["offers"][import_offer] = zone
            config["technology"][import_offer] = "synthetic fuel import"
            profile["demand_mw"][zone] = synthetic_demand[node][0]
            profile["available_mw"][import_offer] = synthetic_demand[node][0]
            profile["offer_eur_per_mwh"][import_offer] = import_prices[node]
        rates = {}
        for route, (origin, destination, rating, tonnes_per_mwh) in routes.items():
            if rating == 0:
                continue
            if _hydrogen_node(origin) not in h2_areas:
                raise ValueError(f"{route}: active synthesis route has no hydrogen supply zone")
            name = f"synfuel:production:{route}"
            link(name, _hydrogen_node(origin), fuel_areas[destination], 0.0, rating, conversion=(1.0, 0.0))
            rates[name] = tonnes_per_mwh
        config["synthetic_fuel_carbon"] = {"year": year, "limit_tonnes": capacity, "tonnes_per_mwh_by_corridor": rates}
        config["name"] += "_and_synthetic_fuels"
        config["basis"] += " Domestic synthetic fuel production competes with imports within a shared annual carbon limit."
        coverage["synthetic_fuels"] = {
            "demand_mwh_hydrogen_equivalent": {node: float(sum(values)) for node, values in synthetic_demand.items()},
            "import_eur_per_mwh_hydrogen_equivalent": import_prices,
            "positive_synthesis_routes": len(rates), "listed_synthesis_routes": len(routes),
            "carbon_limit_tonnes": capacity,
            "methodology": "https://2026.entsos-tyndp-scenarios.eu/scenarios-methodology-report/modelling-methodologies/#8-4-hydrogen-and-synthetic-fuel-modelling",
        }
        coverage["assumptions"].append(
            "The rolling dispatch carries the remaining annual carbon budget without a value for reserving it for later seasons."
        )
    else:
        coverage["assumptions"].append("This case excludes synthetic fuel demand.")
    if hybrid_heat:
        coverage["hybrid_heat"] = _add_hybrid_heat(config, root, year, weather, fuel["Natural Gas"])
        coverage["assumptions"].append(
            "Hybrid heat draws power at the parent electricity area's price plus the published prosumer transfer charge. "
            "The methane boiler uses the reference fuel cost. The hydrogen boiler consumes its published input heat rate."
        )
    else:
        coverage["assumptions"].append("This case excludes hybrid heat demand.")
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        scenario, receipt = (Path(temp) / name for name in ("scenario.json", "coverage.json"))
        scenario.write_text(json.dumps(config, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
        coverage["scenario_sha256"] = _sha256(scenario)
        receipt.write_text(json.dumps(coverage, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        scenario.replace(output / scenario.name)
        receipt.replace(output / receipt.name)
    return coverage
