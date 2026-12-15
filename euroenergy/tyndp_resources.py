"""Cross-check unmatched NT+ renewable and hydro inputs against the published model outputs."""

import argparse
from collections import Counter
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.planning_evidence import REFERENCE, resource_gaps
from euroenergy.sources import _sha256
from euroenergy.tyndp_hourly import _dashboard_series
from euroenergy.tyndp_reference import BASE_WEATHER, SOURCE_CLOCK, _read_book
from euroenergy.tyndp_scenario import weather_coverage


COVERAGE = "b86925dbef4fa5e2039503a12e73459a831bb0751aab940739d6fe4a1baa5579"
FILES = {
    "Hydro-Inflow.zip": "4540e3e87f6dd0669fad246ed032ced7e545203c3527ea52e752dc0a62c8d6a1",
    "NT+_TimeSeriesDashboard.zip": "593e6cbc3cf86115a06a3eaceecae773b42db9ec288ae3eb0300721e9385aefa",
    "NT+_KPI_Dashboard.xlsx": "019592da14626c8452e16f452e98c1e3afc880a4a6e4913f498dba6df70cda6e",
    "PEMMDB_2.X.zip": "cc438759c5c877624e5b67271568d651d425cb8ea3d0dd9445a6f808cac532ee",
    "PECD.zip": "2c2552c31cfad9ca7e7a10939e308a2ca0aa804953d3a789fadfb1cc7ca40f95",
}
LABELS = {
    "Solar_Thermal": "Solar CSP (Thermal)", "Solar_Thermal_Storage": "Solar CSP (Thermal)",
    "Solar_PV_Utility": "Solar (Photovoltaic)", "Wind_Onshore": "Wind Onshore",
    "Wind_Offshore_Radial": "Wind Offshore", "HRR": "Run-of-River",
    "HRI": "Reservoir", "HOL": "Pump Storage - Open Loop (turbine)",
}


def dashboard_entry(installed, headers, node, technology):
    """Match only the electricity market at the exact node. Preserve blanks and absent categories."""
    if (installed[0][0], installed[1][0], headers[5][1], headers[6][1]) != ("Name", "Zone", "Market Zone", "Category"):
        raise ValueError(f"Unrecognized dashboard header for {node}")
    label = LABELS[technology]
    columns = [i for i, (scope, area) in enumerate(zip(*installed[:2], strict=True))
               if (scope, area) == ("E-Market", node)]
    capacity = [row for row in installed[2:] if row[0] == label + " [GW_e]"]
    series = [i for i, (area, category) in enumerate(zip(headers[5], headers[6], strict=True))
              if (area, category) == (node, label + " [MW_e]")]
    if len(columns) > 1 or len(capacity) > 1 or len(series) > 1:
        raise ValueError(f"Ambiguous input/output correspondence for {node} {label}")
    mw = capacity[0][columns[0]] if capacity and columns else None
    if mw is not None and (not np.isfinite(mw) or mw < 0):
        raise ValueError(f"Invalid dashboard capacity for {node} {label}")
    if not columns and not series:
        status = "zone_not_listed"
    elif mw is None and not series:
        status = "product_not_listed_for_zone"
    elif mw is not None and series:
        status = "capacity_and_series_listed"
    else:
        status = "partial_evidence"
    return {"status": status, "dashboard_category": label, "dashboard_mw": None if mw is None else round(mw * 1000, 6),
            "hourly_column_present": bool(series)}


def _csp_source(raw, year, node):
    member = f"PEMMDB_2.X/{year}/PEMMDB_{node}_NationalTrends_{year}.xlsx"
    with closing(_read_book(raw / "PEMMDB_2.X.zip", member)) as book:
        rows = list(book["Solar"].iter_rows(max_row=16, max_col=2, values_only=True))
    labels = ["Installed capacities Thermal Solar (GW):", "Installed capacities Solar Thermal with Storage (GW):",
              "Storage capacities Solar Thermal with Storage (GWh):"]
    cells = [rows[i] for i in (7, 14, 15)]
    if rows[3][1] != node or [k for k, _ in cells] != labels or any(not np.isfinite(v) or v <= 0 for _, v in cells):
        raise ValueError(f"Invalid solar thermal capacity, units or area in {member}")
    return {"thermal_mw": cells[0][1] * 1000, "storage_equipped_mw": cells[1][1] * 1000,
            "reported_storage_mwh": cells[2][1] * 1000}


def _kpi(sheet, year, weather):
    rows = list(sheet.iter_rows(max_row=53, values_only=True))
    columns = [i for i, key in enumerate(zip(rows[2], rows[3], strict=True)) if key == (year, weather)]
    if (len(columns) != 1 or rows[4][0] != "Installed Capacity [GW]" or rows[47][0] != "Generation [TWh]"
            or rows[9][1:3] != ("Solar CSP", "I") or rows[52][1:3] != ("Solar CSP", "R")):
        raise ValueError(f"Unexpected KPI layout in {sheet.title} {year}")
    column = columns[0]
    return {"kpi_mw": None if rows[9][column] is None else rows[9][column] * 1000,
            "kpi_mwh": None if rows[52][column] is None else rows[52][column] * 1_000_000}


def spain_envelope(capacity, hourly, factors):
    """Compare two interpretations. Dispatch can fall below availability due to curtailment."""
    mw, extra = capacity["thermal_mw"], capacity["storage_equipped_mw"]
    if (capacity["kpi_mw"] != mw or capacity["dashboard_mw"] != mw or hourly.shape != (8760,)
            or factors.shape != hourly.shape or not np.isfinite(hourly).all() or not np.isfinite(factors).all()
            or np.any((factors < 0) | (factors > 1)) or np.any((hourly < 0) | (hourly > mw + 1e-5))
            or not np.isclose(capacity["kpi_mwh"], hourly.sum(), rtol=0, atol=1e-3)):
        raise ValueError("Spanish CSP capacity, generation, clock or profile disagrees with the source")
    result = {"source_hours": len(hourly), "published_generation_mwh": round(float(hourly.sum()), 3)}
    rounded = np.round(factors, 3) * mw
    result["three_decimal_factor_diagnostic"] = {
        "hours_above_rounded_availability": int(np.sum(hourly > rounded + 1e-4)),
        "hours_equal_within_0_0001_mw": int(np.sum(np.abs(hourly - rounded) <= 1e-4)),
        "maximum_excess_mw": round(float(np.maximum(hourly - rounded, 0).max()), 6),
    }
    for key, rating in (("thermal_total", mw), ("add_storage_rating", mw + extra)):
        available = factors * rating
        result[key] = {"disagreement_with_published_rating_mw": round(rating - mw, 3),
                       "availability_mwh": round(float(available.sum()), 3),
                       "hours_dispatch_above_availability": int(np.sum(hourly > available + 1e-4)),
                       "maximum_excess_mw": round(float(np.maximum(hourly - available, 0).max()), 6),
                       "dispatch_above_availability_mwh": round(float(np.maximum(hourly - available, 0).sum()), 3)}
    return result


def compare_year(raw, root, entry, kpis):
    year, weather = entry["year"], entry["weather"].upper()
    if BASE_WEATHER[year] != weather:
        raise ValueError("Unexpected conditioned weather case")
    factors = root / f"tyndp-weather-{year}-{weather.lower()}/renewable_capacity_factors.npz"
    if _sha256(factors) != entry["input_sha256"][f"{factors.parent.name}\\{factors.name}"]:
        raise ValueError(f"Different planning resource profiles for {year}")
    with np.load(factors, allow_pickle=False) as profiles:
        gaps = resource_gaps(raw, entry, profiles.files)
        spain = profiles["ES00:CSP_noStorage_0h_dispatched"]
    with ZipFile(raw / "PECD.zip") as archive:
        path = f"PECD/{year}/ES00_CapacityFactors_CSP_noStorage_0h_dispatched_{year}.csv"
        table = pd.read_csv(BytesIO(archive.read(path)), skiprows=10)
        if list(zip(table.Date, table.Hour, strict=True)) != SOURCE_CLOCK or not np.array_equal(table[weather], spain):
            raise ValueError("The Spanish CSP factors must match the original PECD source clock and values")
    reviewed = {}
    countries = sorted({key[:2] for key in gaps})
    for country in countries:
        member = (f"NT+_TimeSeriesDashboard/{year}/Weather scenario {weather[2:]}/"
                  f"{country}_TimeSeriesDashboard_TY{year}_{weather}_SoS.xlsx")
        with closing(_read_book(raw / "NT+_TimeSeriesDashboard.zip", member)) as book:
            installed = list(book["Installed Capacity"].values)
            headers = list(book["E-Market"].iter_rows(max_row=7, values_only=True))
            for key, gap in gaps.items():
                if not key.startswith(country):
                    continue
                node, technology = key.split(":")
                reviewed[key] = {**gap, **dashboard_entry(installed, headers, node, technology)}
                if technology != "Solar_Thermal_Storage":
                    continue
                row = reviewed[key]
                row.update(_csp_source(raw, year, node), **_kpi(kpis[country], year, weather))
                if not np.isclose(row["storage_equipped_mw"], row["unmatched_mw"], rtol=0, atol=1e-6):
                    raise ValueError("Reported CSP storage rating disagrees with the original input")
                if node == "ES00":
                    dispatch = _dashboard_series(book["E-Market"], member, {"Solar CSP (Thermal) [MW_e]": "csp"})
                    row["hourly_check"] = spain_envelope(row, dispatch[(node, "csp")], spain)
    if set(reviewed) != set(gaps):
        raise ValueError("Not all resource gaps were checked")
    return {"weather": weather, "workbooks": len(countries), "coverage": weather_coverage(entry["unmatched_weather_capacity_mw"]),
            "by_dashboard_status": dict(Counter(item["status"] for item in reviewed.values())), "gaps": reviewed}


def build(raw, case, output):
    from openpyxl import load_workbook

    manifest = case / "continuous-inputs/coverage.json"
    if _sha256(manifest) != COVERAGE:
        raise ValueError("Changed planning control coverage")
    coverage = json.loads(manifest.read_bytes())
    if (coverage["scenario_sha256"] != REFERENCE or _sha256(case / "continuous-inputs/scenario.json") != REFERENCE
            or [item["year"] for item in coverage["annual_inputs"][2:]] != list(BASE_WEATHER)):
        raise ValueError("Expected the six-year planning control")
    for filename, sha in FILES.items():
        if _sha256(raw / filename) != sha:
            raise ValueError(f"Unreviewed source {filename}")
    report = {"schema_version": 1, "edition": "TYNDP 2026 Scenarios", "purpose": "published_model_comparison",
              "scenario_sha256": REFERENCE, "coverage_sha256": COVERAGE, "input_sha256": FILES, "years": {}}
    with closing(load_workbook(raw / "NT+_KPI_Dashboard.xlsx", data_only=True, read_only=True)) as book:
        for entry in coverage["annual_inputs"][2:]:
            year = entry["year"]
            report["years"][str(year)] = compare_year(raw, case / "reference-root", entry, book)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=Path("data/raw/tyndp-2026"))
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = build(args.raw, args.case, args.output)
    print(sum(len(row["gaps"]) for row in result["years"].values()), "resource entries checked")
