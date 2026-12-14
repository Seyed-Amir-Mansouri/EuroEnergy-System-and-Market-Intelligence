"""Read TYNDP 2026 National Trends+ electricity demand and dated reference transfers."""

import json
import re
from contextlib import closing
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.sources import _sha256


PUBLISHED_WEATHER = {
    2030: ("WS003", "WS021", "WS029"),
    2035: ("WS032", "WS037", "WS059"),
    2040: ("WS065", "WS071", "WS077"),
    2050: ("WS091", "WS092", "WS106"),
}
YEARS = tuple(PUBLISHED_WEATHER)
BASE_WEATHER = {year: cases[0] for year, cases in PUBLISHED_WEATHER.items()}
HOURS = pd.date_range("2007-01-01", "2008-01-01", freq="h", inclusive="left")
SOURCE_CLOCK = list(zip(HOURS.strftime("%d.%m."), HOURS.hour + 1, strict=True))
WEATHER_NAME = re.compile(
    r"(?:(?P<node>[A-Z0-9_]+)_CapacityFactors_(?P<technology>Wind_Onshore|Wind_Offshore|CSP_noStorage_0h_dispatched)_\d{4}"
    r"|Solar PV (?P<solar>Rooftop|Utility) (?P<solar_node>[A-Z0-9_]+))\.csv"
)


def published_weather(year, weather=None):
    """Resolve the default or validate an explicit published reference case."""
    if year not in PUBLISHED_WEATHER:
        raise ValueError("Select an NT+ planning year")
    weather = BASE_WEATHER[year] if weather is None else weather
    if weather not in PUBLISHED_WEATHER[year]:
        raise ValueError(f"No published NT+ weather case {year}/{weather}")
    return weather


def _read_book(path, member):
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise ValueError('Install the workbook reader with pip install -e ".[metered]"') from None
    with ZipFile(path) as archive:
        return load_workbook(BytesIO(archive.read(member)), read_only=True, data_only=True)


def _nodes(path):
    nodes = {}
    with closing(_read_book(path, "Nodes/LIST OF NODES.xlsx")) as book:
        for sheet, kind in (("Electricity", "onshore"), ("Electricity_Offshore", "offshore")):
            for value, in book[sheet].iter_rows(min_row=2, max_col=1, values_only=True):
                if value:
                    if value in nodes:
                        raise ValueError(f"Duplicated electricity node: {value}")
                    nodes[value] = kind
    return nodes


def _corridors(path, year):
    rows = []
    with closing(_read_book(path, "Line-data/ReferenceGrid_Electricity.xlsx")) as book:
        values = book[f"Year_{year}"].iter_rows(max_col=5, values_only=True)
        if next(values)[3:5] != ("Summary Direction 1", "Summary Direction 2"):
            raise ValueError("The TYNDP reference grid directional summary columns changed")
        for border, _, _, direct, reverse in values:
            if not border:
                continue
            origin, destination = border.split("-")
            if not origin or not destination or origin == destination:
                raise ValueError(f"Invalid electricity corridor: {border}")
            limits = np.array([direct, reverse], dtype=float)
            if not np.isfinite(limits).all() or (limits < 0).any():
                raise ValueError(f"Missing or negative directional transfer limit: {border}")
            rows.append((origin, destination, -limits[1], limits[0]))
    corridors = pd.DataFrame(rows, columns=["origin", "destination", "lower_mw", "upper_mw"])
    if corridors.empty or corridors.duplicated(["origin", "destination"]).any():
        raise ValueError("Expected unique directional pairs in the TYNDP reference grid")
    return corridors


def _demand(path, year, weather, nodes, product):
    member = f"Demand/{year}/{product} {year}.xlsx"
    demand = {}
    with closing(_read_book(path, member)) as book:
        for sheet in book:
            if nodes.get(sheet.title) != "onshore":
                raise ValueError(f"Unknown electricity demand node: {sheet.title}")
            header = next(sheet.iter_rows(min_row=11, max_row=11, values_only=True))
            if header[:2] != ("Date", "Hour") or header.count(weather) != 1:
                raise ValueError(f"{year}/{sheet.title}: missing unique {weather} demand column")
            col = header.index(weather)
            rows = list(sheet.iter_rows(min_row=12, max_col=col + 1, values_only=True))
            if [row[:2] for row in rows] != SOURCE_CLOCK:
                raise ValueError(f"{year}/{sheet.title}: expected each hour of the source's standard-year clock")
            values = np.asarray([row[col] for row in rows], dtype=float)
            if np.isfinite(values).all() and (values >= 0).all():
                demand[sheet.title] = values
            elif not np.isnan(values).all():
                raise ValueError(f"{year}/{sheet.title}: incomplete or invalid {weather} demand")
    if not demand:
        raise ValueError(f"No electricity market demand for {year}/{weather}")
    return demand


def _electrolyzer_grid_capacity(path, year):
    with closing(_read_book(path, "P2G/P2G_emarket_template.xlsx")) as book:
        rows = book["TEMPLATE"].iter_rows(max_col=6, values_only=True)
        if next(rows) != ("YEAR", "SCENARIO", "NODE_FROM", "NODE_TO", "LINE_NAME", "MAX_FLOW [MW]"):
            raise ValueError("The TYNDP grid-connected electrolyzer capacity columns changed")
        values = [(node, line, capacity) for target, scenario, node, _, line, capacity in rows
                  if target == year and scenario == "All"]
    grid = pd.DataFrame(values, columns=["node", "line", "capacity_mw"])
    capacity = pd.to_numeric(grid["capacity_mw"], errors="coerce")
    if (grid.empty or grid[["node", "line"]].isna().any().any() or grid["line"].duplicated().any()
            or not np.isfinite(capacity).all() or capacity.lt(0).any()):
        raise ValueError(f"Invalid or incomplete {year} grid-connected electrolyzer capacities")
    return grid.assign(capacity_mw=capacity).groupby("node")["capacity_mw"].sum()


def import_tyndp_reference(archive_root, output, year, weather, *, prosumer_loads=False):
    """Export demand in MW and reference transfer limits with their source footprints."""
    root, output = Path(archive_root), Path(output)
    if year not in YEARS or output.resolve() == root.resolve():
        raise ValueError("Select a TYNDP reference year and a separate output directory")
    node_path, line_path, demand_path = (root / name for name in ("Nodes.zip", "Line-data.zip", "Demand.zip"))
    nodes = _nodes(node_path)
    corridors = _corridors(line_path, year)
    demand = _demand(demand_path, year, weather, nodes, "ELECTRICITY_MARKET")
    fixed_ev = _demand(demand_path, year, weather, nodes, "EV_FIXED_LOAD_PROFILES_ELECTRICITY_MARKET")
    prosumer = {}
    if prosumer_loads:
        loads = _demand(demand_path, year, weather, nodes, "ELECTRICITY_PROSUMER")
        ev = _demand(demand_path, year, weather, nodes, "EV_FIXED_LOAD_PROFILES_ELECTRICITY_PROSUMER")
        prosumer = {node: load + ev.get(node, 0.0) for node, load in loads.items()}
    p2g_path = root / "P2G.zip"
    capacity = _electrolyzer_grid_capacity(p2g_path, year) if p2g_path.is_file() else None
    unlisted = sorted((set(corridors.origin) | set(corridors.destination)) - set(nodes))
    summary = {
        "study": "tyndp_2026_nt_plus_reference_inputs", "target_year": year, "weather_scenario": weather,
        "source_clock": "Standard year beginning 1 January, source hours numbered 1 to 24",
        "demand_kind": "Electricity market demand (ELECTRICITY_MARKET workbook)", "demand_node_count": len(demand),
        "demand_hours_per_node": len(HOURS), "demand_total_mwh": float(sum(series.sum() for series in demand.values())),
        "fixed_ev_demand_nodes": len(fixed_ev), "fixed_ev_demand_mwh": float(sum(series.sum() for series in fixed_ev.values())),
        "nodes_without_demand": sorted(set(nodes) - set(demand)), "electricity_nodes": len(nodes),
        "corridor_nodes_absent_from_node_workbook": unlisted,
        "corridors": len(corridors), "corridors_with_nonzero_limits": int(corridors[["lower_mw", "upper_mw"]].ne(0).any(axis=1).sum()),
        "input_sha256": {path.name: _sha256(path) for path in (node_path, line_path, demand_path)},
    }
    output.mkdir(parents=True, exist_ok=True)
    corridors.to_csv(output / "corridors.csv", index=False)
    pd.Series(nodes, name="type").rename_axis("node").to_csv(output / "nodes.csv")
    np.savez_compressed(output / "demand_hourly_mw.npz", **demand)
    np.savez_compressed(output / "fixed_ev_hourly_mw.npz", **fixed_ev)
    if prosumer:
        np.savez_compressed(output / "prosumer_load_hourly_mw.npz", **prosumer)
        summary["prosumer_load_nodes"] = sorted(prosumer)
        summary["prosumer_load_source"] = ["ELECTRICITY_PROSUMER", "EV_FIXED_LOAD_PROFILES_ELECTRICITY_PROSUMER"]
    if capacity is not None:
        capacity.to_csv(output / "electrolyzer_grid_capacity_mw.csv")
        summary["electrolyzer_grid_capacity_nodes"] = capacity.index.tolist()
        summary["input_sha256"][p2g_path.name] = _sha256(p2g_path)
    (output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return summary


def _shared_renewable_surplus(path, year, weather):
    """Read the electricity surplus remaining after the source's hydrogen allocation."""
    series = {}
    pattern = re.compile(rf"SRES/{year}/SRES_([A-Z0-9_]+)_{year}_(WindOn|WindOff|Solar)\.csv")
    with ZipFile(path) as archive:
        for member in sorted(archive.namelist()):
            match = pattern.fullmatch(member)
            if not match:
                continue
            with archive.open(member) as stream:
                frame = pd.read_csv(stream, skiprows=10, usecols=["Date", "Hour", weather])
            if list(frame[["Date", "Hour"]].itertuples(index=False, name=None)) != SOURCE_CLOCK:
                raise ValueError(f"{member}: invalid hourly surplus clock")
            output = frame[weather].to_numpy(dtype=float)
            if not np.isfinite(output).all() or (output < 0).any():
                raise ValueError(f"{member}: invalid renewable surplus")
            series[f"{match[1]}:sres:{match[2]}"] = output
    return series


def import_tyndp_weather(archive_root, output, year, weather):
    """Export hourly PECD capacity factors and native-period hydro data for one weather case."""
    root, output = Path(archive_root), Path(output)
    if year not in YEARS or output.resolve() == root.resolve():
        raise ValueError("Select a TYNDP reference year and a separate output directory")
    pecd, hydro = root / "PECD.zip", root / "Hydro-Inflow.zip"
    factors, missing, inflows, constraints = {}, [], {}, {}
    with ZipFile(pecd) as archive:
        for member in sorted(archive.namelist()):
            path = Path(member)
            if not member.startswith(f"PECD/{year}/"):
                continue
            names = WEATHER_NAME.fullmatch(path.name)
            if names is None:
                continue
            node = names["node"] or names["solar_node"]
            technology = names["technology"] or f"Solar_PV_{names['solar']}"
            key = f"{node}:{technology}"
            with archive.open(member) as stream:
                frame = pd.read_csv(stream, skiprows=10, usecols=lambda col: col in {"Date", "Hour", weather})
            if weather not in frame or frame[weather].isna().all():
                missing.append(key)
                continue
            if list(frame[["Date", "Hour"]].itertuples(index=False, name=None)) != SOURCE_CLOCK:
                raise ValueError(f"{member}: expected each hour of the source's standard-year clock")
            capacity = frame[weather].to_numpy(dtype=float)
            if not np.isfinite(capacity).all() or np.any((capacity < 0) | (capacity > 1)):
                raise ValueError(f"{member}: capacity factors must be finite values from zero to one")
            if key in factors:
                raise ValueError(f"Duplicate capacity-factor series: {key}")
            factors[key] = capacity

    hydro_name = re.compile(r"([A-Z0-9_]+)_Hydro_(Inflows|Constraints)_(H[A-Z]{2})_\d{4}\.csv")
    with ZipFile(hydro) as archive:
        for member in sorted(archive.namelist()):
            path = Path(member)
            if len(path.parts) != 4 or path.parts[0] != "Hydro-Inflow" or path.parts[2] != str(year):
                continue
            names = hydro_name.fullmatch(path.name)
            if names is None:
                continue
            node, data_type, technology = names.groups()
            with archive.open(member) as stream:
                frame = pd.read_csv(stream)
            native_period = frame.columns[0]
            if native_period not in ("DAY", "WEEK") or frame[native_period].tolist() != list(range(1, len(frame) + 1)):
                raise ValueError(f"{member}: expected consecutive native day or week numbers")
            frame = frame.rename(columns={native_period: "period"}).assign(native_period=native_period.lower())
            if data_type == "Inflows" and weather in frame:
                columns = ["native_period", "period", weather]
                values = frame[columns].copy().rename(columns={weather: "source_value"})
                if values.source_value.isna().all():
                    continue
                if not np.isfinite(values.source_value).all() or (values.source_value < 0).any():
                    raise ValueError(f"{member}: incomplete or invalid inflow for {weather}")
                inflows[(node, technology)] = values
            elif data_type == "Constraints":
                constraints[(node, technology)] = frame
    if not factors or not inflows or not constraints:
        raise ValueError(f"Incomplete PECD or hydro data for {year}/{weather}")
    output.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output / "renewable_capacity_factors.npz", **factors)
    for name, sources in (("hydro_inflows", inflows), ("hydro_constraints", constraints)):
        rows = [frame.assign(node=node, technology=technology) for (node, technology), frame in sources.items()]
        pd.concat(rows, ignore_index=True).to_csv(output / f"{name}.csv", index=False)
    result = {
        "target_year": year, "weather_scenario": weather, "renewable_hourly_series": len(factors),
        "renewable_series_without_selected_weather": missing, "hydro_inflow_series": len(inflows),
        "hydro_constraint_series": len(constraints), "input_sha256": {path.name: _sha256(path) for path in (pecd, hydro)},
    }
    surplus_path = root / "SRES.zip"
    if surplus_path.is_file():
        surplus = _shared_renewable_surplus(surplus_path, year, weather)
        if not surplus:
            raise ValueError(f"No shared renewable surplus for {year}/{weather}")
        np.savez_compressed(output / "shared_renewable_surplus_mw.npz", **surplus)
        result["shared_renewable_surplus_series"] = len(surplus)
        result["input_sha256"][surplus_path.name] = _sha256(surplus_path)
    (output / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return result
