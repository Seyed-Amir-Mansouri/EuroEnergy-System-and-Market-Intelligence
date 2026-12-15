"""Normalize published ERAA inputs for the pilot's 2026 and 2028 scenario anchors."""

import json
import re
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.sources import _sha256
from euroenergy.tyndp_reference import SOURCE_CLOCK, _read_book
from euroenergy.tyndp_supply import _thermal_cost


ANCHORS = {
    2026: ("Demand%20data.zip", "NTCs.zip", "Dashboard_raw_data.zip", "WS1", "gross", ""),
    2028: ("ERAA_2025_DemandData.zip", "ERAA_2025_NTCs.zip", "ERAA_2025_Dashboard_RawData.zip", "WS01", "total", "_National Trends"),
}
TARGET_DASHBOARD = "ERAA_2025_DashboardRawData1/Dashboard Raw Data"
THERMAL = {"Gas": ("Gas", "ccgt present 1"), "Natural gas": ("Gas", "ccgt present 1"), "Oil": ("Heavy oil", "old 1"),
           "Nuclear": ("Nuclear", "-"), "Hard coal": ("Hard coal", "old 2"), "Lignite": ("Lignite", "old 2"),
           "Light oil": ("Light oil", "-"), "Heavy oil": ("Heavy oil", "old 1"), "Shale oil": ("Oil shale", "old"),
           "Hydrogen": ("Hydrogen", "ccgt")}
HYDRO_STORAGE = {"Reservoir": "HRI", "Pondage": "HPI", "Open loop pumping": "HOL", "Closed loop pumping": "HCL"}


def _demand(path, year, weather, product, suffix):
    pattern = re.compile(rf"(.+)/([A-Z0-9_]+)_Demand_{product}_{year}{re.escape(suffix)}\.csv")
    profiles = {}
    with ZipFile(path) as archive:
        for member in sorted(archive.namelist()):
            match = pattern.fullmatch(member)
            if not match:
                continue
            node = match[2]
            with archive.open(member) as stream:
                rows = pd.read_csv(stream, usecols=["Date", weather])
            date_text = rows.Date.astype("string").str.replace(r"(\d{2})-(\d{2})-(\d{2})$", r"\1:\2:\3", regex=True)
            begins = pd.to_datetime(date_text, format="ISO8601")
            if (len(rows) not in (8760, 8784) or begins.iat[0].strftime("%m-%d %H:%M") != "01-01 00:00"
                    or begins.iat[-1].strftime("%m-%d %H:%M") != "12-31 23:00"
                    or not begins.diff().iloc[1:].eq(pd.Timedelta(hours=1)).all()):
                raise ValueError(f"Invalid ERAA hourly demand calendar in {member}")
            demand = rows[weather].to_numpy(dtype=float)
            if node in profiles or not np.isfinite(demand).all() or (demand < 0).any():
                raise ValueError(f"Invalid or duplicate ERAA demand profile in {member}")
            profiles[node] = demand
    if not profiles:
        raise ValueError(f"No ERAA {year} {product} demand matches {weather}")
    return profiles


def _transfers(path, year):
    member = (f"NTCs/PEMMDB_NationalTrends_NTCs Consolidated TY{year}.xlsx" if year == 2026
              else f"NTCs/NTCs Consolidated TY{year}.xlsx")
    profiles = {}
    with closing(_read_book(path, member)) as book:
        for electrical_type in ("HVAC", "HVDC"):
            sheet = book[electrical_type]
            _, origins, destinations = sheet.iter_rows(min_row=8, max_row=10, values_only=True)
            rows = list(sheet.iter_rows(min_row=17, values_only=True))
            begins = pd.date_range(f"{year}-01-01", f"{year + 1}-01-01", inclusive="left", freq="h")
            expected = list(zip(begins.strftime("%d.%m."), begins.hour + 1, strict=True))
            if [r[:2] for r in rows] != expected:
                raise ValueError(f"Invalid ERAA {year} {electrical_type} delivery clock")
            for col, (origin, destination) in enumerate(zip(origins[2:], destinations[2:], strict=True), 2):
                if origin is None or destination is None:
                    continue
                identifier = f"{electrical_type}:{origin}:{destination}"
                limits = np.array([row[col] for row in rows], dtype=float)
                if identifier in profiles or not np.isfinite(limits).all():
                    raise ValueError(f"Invalid or duplicated ERAA NTC: {identifier}")
                profiles[identifier] = limits
    return profiles


def _generation(path, year):
    if year == 2026:
        with closing(_read_book(path, "Dashboard_raw data/GenerationCapacities.xlsx")) as book:
            rows = book.active.values
            table = pd.DataFrame(list(rows), columns=None)
        table.columns = table.iloc[0]
        table = table.iloc[1:].rename(columns={"MARKET_NODE": "node", "TARGET_YEAR": "year", "TECHNOLOGY": "technology",
                                                "CAPACITY_MW": "capacity_mw", "STATUS": "market_status", "DATA_VERSION": "version"})
        final = "Final"
    else:
        member = f"{TARGET_DASHBOARD}/GenerationCapacities.csv"
        with ZipFile(path) as archive, archive.open(member) as stream:
            table = pd.read_csv(stream, encoding="utf-8-sig").rename(columns={"Market_Node": "node", "Target year": "year",
                "Technology": "technology", "Value": "capacity_mw", "Operational_Status": "market_status", "data_version": "version"})
        final = "ERAA 2025 final"
    return table.loc[table.year.eq(year) & table.version.eq(final), ["node", "technology", "capacity_mw", "market_status"]]


def _resources(path, year, weather):
    factors, inflows, constraints = {}, [], []
    pattern = re.compile(rf"([A-Z0-9_]+)_(CapacityFactors|Hydro_Inflows|Hydro_Constraints)_(.+)_{year}\.csv")
    with ZipFile(path) as archive:
        for member in sorted(archive.namelist()):
            match = pattern.fullmatch(Path(member).name)
            if not match or not member.startswith("PECD - RES/"):
                continue
            node, kind, technology = match.groups()
            if technology == "CSP_withStorage_7h_preDispatch":
                continue
            with archive.open(member) as stream:
                if kind == "CapacityFactors":
                    frame = pd.read_csv(stream, skiprows=10, usecols=lambda col: col in {"Date", "Hour", weather})
                else:
                    frame = pd.read_csv(stream)
            if kind == "CapacityFactors":
                if weather not in frame or frame[weather].isna().all():
                    continue
                if list(frame[["Date", "Hour"]].itertuples(index=False, name=None)) != SOURCE_CLOCK:
                    raise ValueError(f"Invalid ERAA PECD hourly clock in {member}")
                values = frame[weather].to_numpy(dtype=float)
                identifier = f"{node}:{technology}"
                if identifier in factors or not np.isfinite(values).all() or np.any((values < 0) | (values > 1)):
                    raise ValueError(f"Invalid or repeated capacity factors in {member}")
                factors[identifier] = values
            else:
                period = frame.columns[0]
                if period == "DAY" and isinstance(frame[period].iat[0], str):
                    dates = pd.to_datetime(frame[period], format="%Y-%m-%d")
                    expected = pd.date_range(dates.iat[0].normalize().replace(month=1, day=1), periods=365)
                    if not pd.DatetimeIndex(dates).equals(expected):
                        raise ValueError(f"Invalid ERAA hydro calendar in {member}")
                    frame[period] = np.arange(1, 366)
                if period not in ("DAY", "WEEK") or sorted(frame[period]) != list(range(1, len(frame) + 1)):
                    raise ValueError(f"Invalid ERAA hydro calendar in {member}")
                frame = frame.rename(columns={period: "period"}).assign(native_period=period.lower(), node=node, technology=technology)
                if kind == "Hydro_Inflows" and weather in frame and not frame[weather].isna().all():
                    if not np.isfinite(frame[weather]).all() or frame[weather].lt(0).any():
                        raise ValueError(f"Invalid ERAA hydro inflow in {member}")
                    inflows.append(frame[["node", "technology", "native_period", "period", weather]].rename(columns={weather: "source_value"}))
                if kind == "Hydro_Constraints":
                    constraints.append(frame)
    if not factors or not inflows:
        raise ValueError(f"No dated renewable or hydro input for ERAA {year}")
    return factors, pd.concat(inflows, ignore_index=True), pd.concat(constraints, ignore_index=True) if constraints else pd.DataFrame()


def _commodity_rows(rows, year):
    """Keep the workbook's currency year, physical unit and regional fuel label."""
    version, base = {2026: ("ERAA 2024", 2023), 2028: ("ERAA 2025 final", 2024)}[year]
    prices = {}
    for edition, target, label, unit, value in rows:
        if edition != version or target != year:
            continue
        key = str(label).split(" (")[0]
        denominator = "ton" if key == "CO2 price" else "GJ"
        if (not label or key in prices or unit != f"{base} €/{denominator}"
                or not isinstance(value, (int, float)) or not np.isfinite(value) or value < 0):
            raise ValueError(f"Invalid or duplicate ERAA {year} commodity, unit or price for {label}")
        prices[key] = {"label": label, "unit": unit, "currency_base_year": base, "value": float(value)}
    required = {"CO2 price", "Gas", "Hard coal", "Heavy oil", "Hydrogen", "Light oil", "Nuclear", "Shale oil",
                "Lignite G1", "Lignite G2", "Lignite G3", "Lignite G4"}
    if not required.issubset(prices):
        raise ValueError(f"Missing ERAA {year} prices for {sorted(required - prices.keys())}")
    return prices


def commodity_inputs(price_source, year):
    with closing(_read_book(price_source, f"{TARGET_DASHBOARD}/Commodity Prices.xlsx")) as book:
        sheet = book["Commodity Prices"]
        return _commodity_rows(sheet.iter_rows(min_row=2, max_col=5, values_only=True), year)


def _asset_assumptions(root, dashboard, year, generation):
    price_source = root / "ERAA_2025_Dashboard_RawData.zip"
    common_source = root / ("Common%20data.zip" if year == 2026 else "ERAA_2025_CommonData.zip")
    prices = {name: item["value"] for name, item in commodity_inputs(price_source, year).items()}
    prices["Oil shale"] = prices["Shale oil"]
    with closing(_read_book(common_source, "Common data/Common Data.xlsx")) as book:
        sheet = book["Common Data"]
        rows = [r for r in sheet.iter_rows(max_col=8, values_only=True)
                if isinstance(r[1], int) and isinstance(r[4], str) and "%" in r[4]]
        common = {(r[2], r[3].lower()): (float(r[5]), float(r[7])) for r in rows}
        factors = {(r[2], r[3].lower()): float(r[6]) for r in rows}
    thermal = []
    for row in generation.itertuples(index=False):
        if row.technology not in THERMAL:
            continue
        fuel, plant = THERMAL[row.technology]
        if (fuel, plant) not in common or (fuel, plant) not in factors:
            continue
        if fuel != "Lignite" and fuel not in prices:
            continue
        _, _, _, price = _thermal_cost(row.node, fuel, plant, prices, common, factors)
        thermal.append((row.node, row.technology, price))

    if year == 2026:
        with closing(_read_book(dashboard, "Dashboard_raw data/Storage.xlsx")) as book:
            values = list(book.active.values)
            energy = pd.DataFrame(values[1:], columns=values[0])
            energy = energy.loc[energy.YEAR.eq(year) & energy.DATA_VERSION.eq("Final")].copy()
        energy["technology"] = energy.TYPE_STORAGE.replace({"Market": "Battery", "OL pumping": "Open loop pumping", "CL pumping": "Closed loop pumping"})
        energy["energy_mwh"] = energy.VALUE * energy.UNIT.map({"GWh": 1000, "TWh": 1_000_000})
        with ZipFile(dashboard) as archive, archive.open("Dashboard_raw data/Hydro capacities.csv") as stream:
            pumping = pd.read_csv(stream).query("TARGET_YEAR == @year")
        pumping = pumping.rename(columns={"MARKET_NODE": "node", "TECHNOLOGY": "technology", "MAX PUMPING CAP (MW)": "charge_mw"})
        energy = energy.rename(columns={"MARKET_NODE": "node"})[["node", "technology", "energy_mwh"]]
    else:
        with ZipFile(dashboard) as archive:
            with archive.open(f"{TARGET_DASHBOARD}/Hydro additional information.csv") as stream:
                hydro = pd.read_csv(stream, encoding="utf-8-sig")
            with archive.open(f"{TARGET_DASHBOARD}/Batteries additional information.csv") as stream:
                batteries = pd.read_csv(stream, encoding="utf-8-sig")
        hydro = hydro.loc[hydro.TARGET_YEAR.eq(year) & hydro.data_version.eq("ERAA 2025 final")].rename(columns={
            "MARKET_NODE": "node", "PEMMDB_PLANT_TYPE": "technology", "MAX PUMPING CAP (MW)": "charge_mw"})
        hydro["energy_mwh"] = 1_000_000 * hydro["Storage Capacity [TWh]"]
        battery = batteries.loc[batteries.TARGET_YEAR.eq(year) & batteries.data_version.eq("ERAA 2025 final")
                                & batteries.OP_STAT.eq("Available on market")].rename(columns={
            "MARKET_NODE": "node", "MAX LOAD CAP (MW)": "charge_mw", "STORAGE CAPACITY (MWh)": "energy_mwh"})
        battery = battery.assign(technology="Battery")
        merged = pd.concat([hydro, battery], ignore_index=True)
        energy = merged[["node", "technology", "energy_mwh"]]
        pumping = merged[["node", "technology", "charge_mw"]]
    keys = ["node", "technology"]
    energy = energy.groupby(keys, as_index=False).energy_mwh.sum()
    pumping = pumping.groupby(keys, as_index=False).charge_mw.sum()
    storage = energy.merge(pumping, on=keys, how="left", validate="one_to_one")
    storage = storage.loc[storage.technology.isin({*HYDRO_STORAGE, "Battery"}) & storage.energy_mwh.gt(0)]
    costs = pd.DataFrame(thermal, columns=["node", "technology", "offer_eur_per_mwh"]).drop_duplicates()
    return costs, storage, (price_source, common_source)


def _explicit_demand_response(root, year):
    path = root / ("Other%20data.zip" if year == 2026 else "ERAA_2025_OtherData.zip")
    member = f"Other {'data' if year == 2026 else 'Data'}/Explicit DSR detailed.csv"
    with ZipFile(path) as archive, archive.open(member) as stream:
        response = pd.read_csv(stream, encoding="utf-8-sig").rename(columns={
            "MARKET_NODE": "node", "DA activation price (EUR/MWh)": "price_eur_per_mwh",
            "Max hours dispatched per day [h]": "maximum_daily_hours", "MAX CAP (MW)": "capacity_mw",
        })
    response = response.loc[response.TARGET_YEAR.eq(year), ["node", "price_eur_per_mwh", "maximum_daily_hours", "capacity_mw"]]
    return response, path


def import_eraa_anchor(raw_root, output, year):
    """Export each official near-term model input without inferring missing series."""
    root, output = Path(raw_root), Path(output)
    if year not in ANCHORS or root.resolve() == output.resolve():
        raise ValueError("Select the 2026 or 2028 anchor and a separate output directory")
    demand_zip, ntc_zip, dashboard_zip, weather, product, suffix = ANCHORS[year]
    demand_path, ntc_path, dashboard = (root / name for name in (demand_zip, ntc_zip, dashboard_zip))
    demand = _demand(demand_path, year, weather, product, suffix)
    transfers = _transfers(ntc_path, year)
    generation = _generation(dashboard, year)
    if generation.empty or not np.isfinite(generation.capacity_mw.to_numpy(dtype=float)).all():
        raise ValueError(f"No valid capacity rows for the ERAA {year} anchor")
    pecd_path = root / f"ERAA_{2024 if year == 2026 else 2025}_PECDRES.zip"
    factors, inflows, constraints = _resources(pecd_path, year, weather)
    costs, storage, asset_paths = _asset_assumptions(root, dashboard, year, generation)
    response, response_path = _explicit_demand_response(root, year)
    output.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output / "demand_hourly_mw.npz", **demand)
    np.savez_compressed(output / "ntc_hourly_mw.npz", **transfers)
    generation.to_csv(output / "generation_capacity.csv", index=False)
    costs.to_csv(output / "thermal_costs.csv", index=False)
    storage.to_csv(output / "storage_capacity.csv", index=False)
    response.to_csv(output / "explicit_dsr.csv", index=False)
    np.savez_compressed(output / "renewable_capacity_factors.npz", **factors)
    inflows.to_csv(output / "hydro_inflows.csv", index=False)
    if not constraints.empty:
        constraints.to_csv(output / "hydro_constraints.csv", index=False)
    summary = {"target_year": year, "weather_scenario": weather, "demand_kind": product,
               "demand_nodes": len(demand), "demand_profile_lengths": sorted({len(row) for row in demand.values()}),
               "directed_ntcs": len(transfers), "ntc_profile_lengths": sorted({len(row) for row in transfers.values()}),
               "capacity_rows": len(generation),
               "renewable_hourly_series": len(factors), "hydro_inflow_series": int(inflows.groupby(["node", "technology"]).ngroups),
               "explicit_dsr_rows": len(response),
               "input_sha256": {path.name: _sha256(path) for path in (demand_path, ntc_path, dashboard, pecd_path, response_path, *asset_paths)}}
    (output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return summary
