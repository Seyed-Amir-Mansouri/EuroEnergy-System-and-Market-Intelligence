"""Import official NT+ hourly outputs for independent comparisons and conditional inputs."""

import json
import re
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from euroenergy.sources import _sha256
from euroenergy.tyndp_reference import BASE_WEATHER, HOURS, _read_book


PRODUCTS = {"Native Demand [MW_e]": "native_load", "Fixed Demand [MW_e]": "fixed_load",
            "Electrolyzers to H2 Zone 2 [MW_e]": "electrolyzer_load", "Nuclear [MW_e]": "nuclear_output",
            "Others non-renewable [MW_e]": "other_non_res_output",
            "Marginal Cost [€/MWh_e]": "price", "Energy Not Served [MW_e]": "unserved",
            "Demand Side Response [MW_e]": "demand_response", "EV charge (load) [MW_e]": "ev_charge",
            "EV discharge (gen.) [MW_e]": "ev_discharge"}
EXCHANGES = {"E-Market to Prosumer [MW_e]": "prosumer_exchange"}


def _dashboard_series(sheet, member, products):
    zone, category = sheet.iter_rows(min_row=6, max_row=7, values_only=True)
    if zone[1] != "Market Zone" or category[1] != "Category":
        raise ValueError(f"{member}: missing dashboard zone or category headers")
    columns = {i: (area, products[label]) for i, (area, label) in enumerate(zip(zone, category, strict=True))
               if i >= 2 and isinstance(area, str) and label in products}
    if not columns:
        return {}
    values = list(sheet.iter_rows(min_row=11, max_col=max(columns) + 1, values_only=True))
    if [row[0] for row in values] != list(range(1, len(HOURS) + 1)):
        raise ValueError(f"{member}: invalid dashboard hourly clock")
    series = {}
    for column, key in columns.items():
        vector = np.array([row[column] for row in values], dtype=float)
        if not np.isfinite(vector).all():
            raise ValueError(f"{member}: invalid dashboard series {key}")
        if key[1] == "price" and key in series:
            raise ValueError(f"{member}: repeated prices for {key[0]}")
        series[key] = series.get(key, 0.0) + vector
    return series


def import_tyndp_hourly(source, output, year):
    """Archive separately identified dispatch outputs for one published weather case."""
    source, output = Path(source), Path(output)
    if year not in BASE_WEATHER:
        raise ValueError("Select an NT+ planning year")
    weather = BASE_WEATHER[year]
    pattern = re.compile(rf"NT\+_TimeSeriesDashboard/{year}/Weather scenario {weather[2:]}/[A-Z]+_TimeSeriesDashboard_TY{year}_{weather}_SoS\.xlsx")
    with ZipFile(source) as archive:
        selected = sorted(member for member in archive.namelist() if pattern.fullmatch(member))
    if not selected:
        raise ValueError(f"No official hourly workbooks for {year}/{weather}")
    combined = {}
    for member in selected:
        with closing(_read_book(source, member)) as workbook:
            market = _dashboard_series(workbook["E-Market"], member, PRODUCTS)
            if not market:
                raise ValueError(f"{member}: dashboard has no matching E-Market series")
            exchange = _dashboard_series(workbook["Exchanges"], member, EXCHANGES) if "Exchanges" in workbook else {}
            for key, series in {**market, **exchange}.items():
                if key in combined and not np.array_equal(combined[key], series):
                    raise ValueError(f"{member}: ambiguous dashboard series {key}")
                combined[key] = series
    output.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output / "official_hourly.npz", **{f"{zone}:{product}": series
                                                            for (zone, product), series in combined.items()})
    result = {"year": year, "weather_scenario": weather, "workbooks": selected, "hours": len(HOURS),
              "series_by_product": {kind: sum(product == kind for _, product in combined)
                                    for kind in {**PRODUCTS, **EXCHANGES}.values()},
              "input_sha256": _sha256(source)}
    (output / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return result
