"""Normalize dated TYNDP 2026 generation and storage capacities and thermal marginal costs."""

import json
import math
import re
from contextlib import closing
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pandas as pd
import numpy as np

from euroenergy.sources import _sha256
from euroenergy.tyndp_reference import BASE_WEATHER, SOURCE_CLOCK, YEARS


LIGNITE_GROUPS = ({"BG", "MK", "CZ"}, {"SK", "DE", "RS", "PL", "ME", "UKNI", "BA", "IE"},
                  {"SI", "RO", "HU"}, {"GR", "TR"})
RENEWABLE_LABELS = {
    "Installed capacities Onshore wind e-market (GW)": "Wind_Onshore",
    "Installed capacities Offshore wind e-market - hub ready (GW)": "Wind_Offshore_Hub",
    "Installed capacities Offshore wind e-market - radial (GW)": "Wind_Offshore_Radial",
    "Installed capacities Photovoltaic e-market (GW)": "Solar_PV_Utility",
    "Installed capacities Rooftop (GW)": "Solar_PV_Rooftop",
    "Installed capacities Thermal Solar (GW)": "Solar_Thermal",
    "Installed capacities Solar Thermal with Storage (GW)": "Solar_Thermal_Storage",
}
HYDRO_LABELS = {
    "Run of River": "HRR", "Pondage": "HPI", "Reservoir": "HRI",
    "Pump Storage (open loop, with natural inflows)": "HOL", "Pure Pump Storage (closed loop, no natural inflows)": "HCL",
}


def _fuel_assumptions(reader, root, year):
    fuel_path = root / "TYNDP2026Scenarios_Fuel_CO2_Prices.xlsx"
    common_path = root / "PEMMDB_CommonData.xlsx"
    factors_path = root / "CO2_emission_factors_in_TYNDP2026.xlsx"
    with closing(reader(fuel_path, read_only=True, data_only=True)) as book:
        rows = book["NT"].iter_rows(min_row=4, max_col=7, values_only=True)
        column = next(rows).index(year)
        prices = {}
        for row in rows:
            label = row[2]
            if isinstance(label, str):
                prices[label] = float(row[column])
            if label == "CO2 price":
                break
    with closing(reader(common_path, read_only=True, data_only=True)) as book:
        common = {(row[2], row[3].lower()): (float(row[5]), float(row[7]))
                  for row in book["Common Data"].iter_rows(min_row=9, max_row=35, max_col=8, values_only=True)}
    with closing(reader(factors_path, read_only=True, data_only=True)) as book:
        rows = book["CO2 emission factor"].iter_rows(min_row=3, max_col=9, values_only=True)
        column = next(rows).index(f"NT{year}")
        factors = {(row[2], row[3].lower()): float(row[column]) for row in rows if isinstance(row[1], int)}
    if set(common) != set(factors):
        raise ValueError(f"TYNDP common data and emissions technology IDs differ for {year}")
    return prices, common, factors, (fuel_path, common_path, factors_path)


def _thermal_cost(node, fuel, plant_type, prices, common, factors, *, biofuel_fraction=0.0, biofuel_price=None):
    efficiency, variable = common[fuel, plant_type]
    factor = factors[fuel, plant_type]
    if fuel == "Lignite":
        country = node if node == "UKNI" else node[:2]
        group = next((index for index, areas in enumerate(LIGNITE_GROUPS, 1) if country in areas), None)
        if group is None:
            raise ValueError(f"No regional TYNDP lignite price for {node}")
        fuel = f"Lignite G{group}"
    if (not 0 < efficiency <= 1 or not all(math.isfinite(value) for value in (variable, factor, prices[fuel], prices["CO2 price"]))):
        raise ValueError(f"Invalid thermal offer parameters for {node}/{fuel}/{plant_type}")
    primary_price = prices[fuel]
    secondary_price = primary_price if biofuel_price is None else float(biofuel_price)
    if not 0 <= biofuel_fraction <= 1 or not math.isfinite(secondary_price):
        raise ValueError(f"Invalid biofuel offer parameters for {node}/{fuel}/{plant_type}")
    fuel_cost = 3.6 * ((1 - biofuel_fraction) * primary_price + biofuel_fraction * secondary_price) / efficiency
    carbon_cost = 3.6 * factor / 1000 * prices["CO2 price"] / efficiency * (1 - biofuel_fraction)
    return fuel_cost, carbon_cost, variable, fuel_cost + carbon_cost + variable


def _plant_tables(book, node, assumptions):
    thermal, renewable, storage = [], [], []
    fuel = None
    for row in book["Thermal"].iter_rows(min_row=12, max_col=41, values_only=True):
        label, variant, capacity, units, biofuel_units, biofuel_usage, category = row[:7]
        if category != "number of must run units":
            continue
        fuel = label or fuel
        if not capacity or float(capacity) <= 0:
            continue
        plant_type = (variant or "-").lower()
        capacity = float(capacity)
        reduction = float(row[38] or 0)
        if not 0 <= reduction <= 100:
            raise ValueError(f"Invalid fixed generation reduction for {node}/{fuel}/{plant_type}")
        fraction = float(biofuel_usage or 0) / 100
        if not fraction:
            cost = _thermal_cost(node, fuel, plant_type, *assumptions)
            thermal.append((node, fuel, plant_type, capacity, *cost, 0.0, reduction))
            continue
        units, biofuel_units = float(units or 0), float(biofuel_units or 0)
        if not 0 < biofuel_units <= units or not (units.is_integer() and biofuel_units.is_integer()):
            raise ValueError(f"Invalid biofuel unit counts for {node}/{fuel}/{plant_type}")
        # PEMMDB reports group capacity and unit counts. Split mixed groups by unit share.
        biofuel_capacity = capacity * biofuel_units / units
        biofuel_offer = plant_type
        if biofuel_units < units:
            thermal.append((node, fuel, plant_type, capacity - biofuel_capacity,
                            *_thermal_cost(node, fuel, plant_type, *assumptions), 0.0, reduction))
            biofuel_offer = f"{plant_type} biofuel"
        cost = _thermal_cost(node, fuel, plant_type, *assumptions, biofuel_fraction=fraction, biofuel_price=row[40])
        thermal.append((node, fuel, biofuel_offer, biofuel_capacity, *cost, fraction, reduction))
    for sheet in ("Wind", "Solar"):
        for label, capacity in book[sheet].iter_rows(min_row=8, max_col=2, values_only=True):
            if label and label.strip().rstrip(":") in RENEWABLE_LABELS and capacity and float(capacity) > 0:
                renewable.append((node, RENEWABLE_LABELS[label.strip().rstrip(":")], float(capacity) * 1000))
    hydro = {technology: {} for technology in HYDRO_LABELS.values()}
    for label, capacity in book["Hydro"].iter_rows(min_row=9, max_col=2, values_only=True):
        if not label or not capacity:
            continue
        category, _, name = label.partition(" - Total ")
        if category in HYDRO_LABELS:
            hydro[HYDRO_LABELS[category]][name] = float(capacity)
    if hydro["HRR"]:
        renewable.append((node, "HRR", hydro["HRR"].get("turbining capacity (MW)", 0.0)))
    for technology in ("HPI", "HRI", "HOL", "HCL"):
        limits = hydro[technology]
        if limits:
            storage.append((node, technology, limits.get("pumping capacity (MW)", 0.0),
                            limits.get("turbining capacity (MW)", 0.0), 1000 * limits.get("reservoir capacity (GWh)", 0.0), None))
    for row in book["Battery"].iter_rows(min_row=8, max_col=7, values_only=True):
        if row[0] == "Battery Utility Scale" and row[4] and float(row[4]) > 0:
            storage.append((node, "Battery", float(row[3]), float(row[2]), float(row[4]), float(row[6])))
    return thermal, renewable, storage


def _read_hourly(sheet, node, start, columns):
    read = sheet.iter_rows(min_row=start, max_col=max(columns) + 1, values_only=True)
    rows = list(read)
    if [row[:2] for row in rows] != SOURCE_CLOCK:
        raise ValueError(f"Invalid hourly clock in {node}/{sheet.title}")
    series = np.array([[row[column] for column in columns] for row in rows], dtype=float)
    if not np.isfinite(series).all() or (series < 0).any():
        raise ValueError(f"Invalid hourly supply in {node}/{sheet.title}")
    return series.T


def _other_supply(book, node, weather):
    result = []
    sheet = book["Other RES"]
    _, capacity = next(sheet.iter_rows(min_row=8, max_row=8, max_col=2, values_only=True))
    if capacity and float(capacity) > 0:
        availability, = _read_hourly(sheet, node, 11, [2])
        result.append((f"{node}:other-res", "other RES", 0.0, availability))

    sheet = book["Other Non-RES"]
    header = list(sheet.iter_rows(min_row=8, max_row=18, values_only=True))
    labels, capacities, costs, early, late = (header[i] for i in (0, 1, 5, 8, 9))
    columns = [i for i, capacity in enumerate(capacities[2:], 2) if isinstance(capacity, (float, int)) and capacity > 0
               and isinstance(early[i], str) and isinstance(late[i], str) and early[i] <= weather <= late[i]]
    if columns:
        profile = _read_hourly(sheet, node, 19, columns)
        for col, values in zip(columns, profile, strict=True):
            identifier = f"{node}:other-non-res:{labels[col]}"
            result.append((identifier, "other non-RES", float(costs[col]), values))
    return result


def _demand_response(book, node, weather):
    sheet = book["DSR"]
    labels, capacities, _, durations, costs, early, late = sheet.iter_rows(
        min_row=8, max_row=14, max_col=13, values_only=True,
    )
    columns = [i for i, capacity in enumerate(capacities[2:], 2) if isinstance(capacity, (float, int))
               and capacity > 0 and isinstance(early[i], str) and isinstance(late[i], str) and early[i] <= weather <= late[i]]
    offers, limited = [], []
    if columns:
        profiles = _read_hourly(sheet, node, 16, columns)
        for i, available in zip(columns, profiles, strict=True):
            label = "administrative demand response" if "Artificial" in labels[i] else "demand response"
            duration = durations[i]
            if not isinstance(duration, (int, float)) or not 0 <= duration <= 24:
                raise ValueError(f"Invalid daily demand-response duration in {node}/{labels[i]}")
            offer = f"{node}:dsr:{labels[i]}", label, float(costs[i])
            if duration == 24:
                offers.append((*offer, available))
            else:
                limited.append((*offer, capacities[i], duration, available))
    return offers, limited


def import_tyndp_supply(archive_root, output, year):
    """Export installed generation and storage limits with separate fuel and carbon costs."""
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise ValueError('Install the workbook reader with pip install -e ".[metered]"') from None
    root, output = Path(archive_root), Path(output)
    if year not in YEARS or output.resolve() == root.resolve():
        raise ValueError("Select a TYNDP reference year and a separate output directory")
    source = root / "PEMMDB_2.X.zip"
    prices, common, factors, assumption_paths = _fuel_assumptions(load_workbook, root, year)
    thermal, renewable, storage, nodes = [], [], [], []
    hourly_cost, hourly_capacity = [], {}
    limited_cost, limited_capacity = [], {}
    with ZipFile(source) as archive:
        pattern = re.compile(rf"PEMMDB_2\.X/{year}/PEMMDB_([A-Z0-9_]+)_NationalTrends_{year}\.xlsx")
        for member in sorted(archive.namelist()):
            matched = pattern.fullmatch(member)
            if not matched:
                continue
            node = matched[1]
            with closing(load_workbook(BytesIO(archive.read(member)), read_only=True, data_only=True)) as book:
                offers, renewables, stores = _plant_tables(book, node, (prices, common, factors))
                response, limited = _demand_response(book, node, BASE_WEATHER[year])
                for identifier, technology, cost, available in [*_other_supply(book, node, BASE_WEATHER[year]), *response]:
                    if identifier in hourly_capacity:
                        raise ValueError(f"Repeated hourly supply offer {identifier}")
                    hourly_capacity[identifier] = available
                    hourly_cost.append((identifier, technology, cost))
                for identifier, technology, cost, installed, hours, available in limited:
                    if identifier in hourly_capacity or identifier in limited_capacity:
                        raise ValueError(f"Repeated hourly supply offer {identifier}")
                    limited_capacity[identifier] = available
                    limited_cost.append((identifier, technology, cost, installed, hours))
            nodes.append(node)
            thermal.extend(offers)
            renewable.extend(renewables)
            storage.extend(stores)
    if not thermal or not renewable or not storage:
        raise ValueError(f"The archive has incomplete supply or storage tables for {year}")
    tables = {
        "thermal_offers": pd.DataFrame(thermal, columns=["node", "fuel", "plant_type", "installed_mw",
            "fuel_eur_per_mwh", "carbon_eur_per_mwh", "variable_om_eur_per_mwh", "offer_eur_per_mwh", "biofuel_fraction",
            "fixed_reduction_pct"]),
        "renewable_capacity": pd.DataFrame(renewable, columns=["node", "technology", "installed_mw"]),
        "storage_capacity": pd.DataFrame(storage, columns=["node", "technology", "charge_mw", "discharge_mw",
            "energy_mwh", "reported_efficiency"]),
    }
    output.mkdir(parents=True, exist_ok=True)
    for name, table in tables.items():
        table.to_csv(output / f"{name}.csv", index=False)
    pd.DataFrame(hourly_cost, columns=["offer", "technology", "offer_eur_per_mwh"]).to_csv(output / "other_supply_offers.csv", index=False)
    np.savez_compressed(output / "other_supply_hourly_mw.npz", **hourly_capacity)
    pd.DataFrame(limited_cost, columns=["offer", "technology", "offer_eur_per_mwh", "installed_mw",
                                       "max_daily_hours"]).to_csv(output / "limited_demand_response_offers.csv", index=False)
    np.savez_compressed(output / "limited_demand_response_hourly_mw.npz", **limited_capacity)
    result = {
        "target_year": year, "pemmdb_nodes": nodes, "co2_eur_per_tonne": prices["CO2 price"],
        "row_counts": {name: len(table) for name, table in tables.items()},
        "thermal_capacity_with_biofuel_mw": float(tables["thermal_offers"].loc[
            tables["thermal_offers"].biofuel_fraction.gt(0), "installed_mw"].sum()),
        "thermal_fixed_reduction_mw": float((tables["thermal_offers"].installed_mw
                                            * tables["thermal_offers"].fixed_reduction_pct / 100).sum()),
        "hourly_other_supply_offers": sum(kind in ("other RES", "other non-RES") for _, kind, _ in hourly_cost),
        "unrestricted_demand_response_offers": sum(kind.endswith("demand response") for _, kind, _ in hourly_cost),
        "duration_limited_demand_response_offers": len(limited_cost),
        "duration_limited_demand_response_installed_mw": sum(row[3] for row in limited_cost),
        "weather_scenario": BASE_WEATHER[year],
        "input_sha256": {path.name: _sha256(path) for path in (source, *assumption_paths)},
    }
    (output / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return result
