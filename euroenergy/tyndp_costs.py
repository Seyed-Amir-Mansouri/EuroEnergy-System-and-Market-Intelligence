"""Audit the published TYNDP 2026 thermal cost assumptions."""

import json
import math
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from euroenergy.sources import _sha256
from euroenergy.tyndp_reference import YEARS


MODEL_FUELS = frozenset({"Nuclear", "Lignite G1", "Lignite G2", "Lignite G3", "Lignite G4", "Hard coal",
                         "Hydrogen", "Gas", "Light oil", "Heavy oil", "Oil shale"})
REFERENCE_FUELS = frozenset({"Natural Gas", "Biomethane", "Synthetic Methane", "Crude oil"})
CARBON = "CO2 price"
LIGNITE_GROUPS = ({"BG", "MK", "CZ"}, {"SK", "DE", "RS", "PL", "ME", "UKNI", "BA", "IE"},
                  {"SI", "RO", "HU"}, {"GR", "TR"})
BLEND_COMPONENTS = ("Natural gas", "Biomethane", "E-methane (imports)", "E-methane (domestic)")
SOURCE_FILES = ("TYNDP2026Scenarios_Fuel_CO2_Prices.xlsx", "PEMMDB_CommonData.xlsx",
                "CO2_emission_factors_in_TYNDP2026.xlsx")


def pricing_fuel(node, fuel):
    if fuel != "Lignite":
        return fuel
    country = node if node == "UKNI" else node[:2]
    for index, areas in enumerate(LIGNITE_GROUPS, 1):
        if country in areas:
            return f"Lignite G{index}"
    raise ValueError(f"No regional TYNDP lignite price for {node}")


def _number(value, label):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"Missing or nonnumeric TYNDP input for {label}") from None
    if not math.isfinite(number):
        raise ValueError(f"Nonfinite TYNDP input for {label}")
    return number


def _require_years(row, label):
    if tuple(row) != YEARS:
        raise ValueError(f"{label} must cover the four dated TYNDP anchors in order")


def _read_price_workbook(book):
    nt, detail = book["NT"], book["Gasblend_calculation"]
    _require_years(next(nt.iter_rows(min_row=4, max_row=4, min_col=4, max_col=7, values_only=True)), "Fuel prices")
    prices = {}
    unit = None
    for raw_unit, _, fuel, *values in nt.iter_rows(min_row=5, max_col=7, values_only=True):
        if not isinstance(fuel, str):
            continue
        unit = raw_unit or unit
        expected_unit = "€/ton" if fuel == CARBON else "€/net GJ"
        if unit != expected_unit or fuel in prices:
            raise ValueError(f"Unexpected or repeated TYNDP price units for {fuel}")
        prices[fuel] = tuple(_number(value, fuel) for value in values)
        if fuel == CARBON:
            break
    if set(prices) != MODEL_FUELS | REFERENCE_FUELS | {CARBON}:
        raise ValueError("The TYNDP workbook has an incomplete or unexpected commodity inventory")

    def components(first, heading):
        source = detail.iter_rows(min_row=first, max_row=first + 4, min_col=2, max_col=6, values_only=True)
        name, *years = next(source)
        if name != heading:
            raise ValueError(f"Expected the published gas-blend section {heading}")
        _require_years(years, heading)
        values = {row[0]: tuple(_number(value, row[0]) for value in row[1:]) for row in source}
        if set(values) != set(BLEND_COMPONENTS):
            raise ValueError(f"Incomplete gas-blend components for {heading}")
        return values

    shares = components(11, "Shares")
    component_prices = components(18, "Gas prices (€/Gj)")
    summary = nt.iter_rows(min_row=24, max_row=27, min_col=2, max_col=6, values_only=True)
    title, *years = next(summary)
    if title != "Shares for gas calculation":
        raise ValueError("Missing gas-blend share summary in the NT sheet")
    _require_years(years, title)
    summary = {row[0]: row[1:] for row in summary}
    summary_labels = ("Natural gas", "Biomethane", "E-methane")
    if set(summary) != set(summary_labels):
        raise ValueError("Incomplete gas-blend share summary in the NT sheet")
    blended = []
    for index, year in enumerate(YEARS):
        weights = [shares[fuel][index] for fuel in BLEND_COMPONENTS]
        if any(not 0 <= weight <= 1 for weight in weights) or not math.isclose(sum(weights), 1, abs_tol=1e-10):
            raise ValueError(f"Gas-blend shares do not sum to one in {year}")
        if not np.allclose([_number(summary[name][index], name) for name in summary_labels],
                           [weights[0], weights[1], sum(weights[2:])], rtol=0, atol=1e-10):
            raise ValueError(f"Gas-blend shares differ across TYNDP sheets in {year}")
        cost = sum(share * component_prices[fuel][index] for share, fuel in zip(weights, BLEND_COMPONENTS, strict=True))
        if not math.isclose(cost, prices["Gas"][index], rel_tol=0, abs_tol=1e-9):
            raise ValueError(f"Gas blend does not reproduce the published NT price in {year}")
        blended.extend((year, fuel, share, component_prices[fuel][index])
                       for share, fuel in zip(weights, BLEND_COMPONENTS, strict=True))
    return prices, blended


def _require_units(sheet, row, columns, expected):
    actual = tuple(sheet.cell(row=row, column=column).value for column in columns)
    if actual != expected:
        raise ValueError(f"Unexpected thermal input units in the {sheet.title} sheet")


def read_tyndp_cost_inputs(reader, root):
    """Validate labels, units and plant IDs before using the published cost inputs."""
    paths = tuple(Path(root) / name for name in SOURCE_FILES)
    with closing(reader(paths[0], read_only=True, data_only=True)) as book:
        prices, blend = _read_price_workbook(book)
    with closing(reader(paths[1], read_only=True, data_only=True)) as book:
        sheet = book["Common Data"]
        _require_units(sheet, 8, (6, 8), ("%", "€/MWh"))
        common = {}
        plant_ids = set()
        for _, number, fuel, technology, _, efficiency, _, variable in sheet.iter_rows(
            min_row=9, max_row=35, max_col=8, values_only=True,
        ):
            if not isinstance(number, int) or not isinstance(fuel, str) or not isinstance(technology, str):
                raise ValueError("Invalid TYNDP technology identifier in the Common Data sheet")
            key = (fuel, technology.lower())
            efficiency, variable = _number(efficiency, key), _number(variable, key)
            if not 0 < efficiency <= 1 or key in common or number in plant_ids:
                raise ValueError(f"Invalid efficiency or repeated TYNDP technology {key}")
            common[key] = (number, efficiency, variable)
            plant_ids.add(number)
    emissions = {}
    with closing(reader(paths[2], read_only=True, data_only=True)) as book:
        sheet = book["CO2 emission factor"]
        _require_units(sheet, 4, (5,), ("kg / Net GJ",))
        years = next(sheet.iter_rows(min_row=3, max_row=3, min_col=6, max_col=9, values_only=True))
        if years != tuple(f"NT{year}" for year in YEARS):
            raise ValueError("Emission factors must cover the four dated TYNDP anchors in order")
        carbon_share = book["Gas Blend"]
        _require_years(next(carbon_share.iter_rows(min_row=3, max_row=3, min_col=4, max_col=7, values_only=True)),
                       "Carbon-bearing gas shares")
        shares = tuple(_number(value, "carbon-bearing gas share") for value in next(
            carbon_share.iter_rows(min_row=4, max_row=4, min_col=4, max_col=7, values_only=True)
        ))
        if any(not 0 <= share <= 1 for share in shares):
            raise ValueError("The published carbon-bearing gas shares must lie between zero and one")
        for _, number, fuel, technology, original, *factors in sheet.iter_rows(min_row=5, max_col=9, values_only=True):
            if not isinstance(number, int):
                continue
            if not isinstance(fuel, str) or not isinstance(technology, str):
                raise ValueError("Invalid TYNDP technology identifier in the emissions sheet")
            key = (fuel, technology.lower())
            if key not in common or common[key][0] != number or key in emissions:
                raise ValueError(f"TYNDP technology identifiers differ between cost and emissions tables for {key}")
            factors = tuple(_number(value, key) for value in factors)
            original = _number(original, key)
            if min(original, *factors) < 0:
                raise ValueError(f"Negative emissions factor for {key}")
            if fuel == "Gas" and not np.allclose(factors, np.asarray(shares) * original, rtol=0, atol=1e-9):
                raise ValueError(f"Gas emissions factors do not reproduce the published carbon-bearing shares for {key}")
            emissions[key] = factors
    if common.keys() != emissions.keys():
        raise ValueError("TYNDP technology identifiers differ between cost and emissions tables")
    return prices, {key: value[1:] for key, value in common.items()}, emissions, blend, shares, paths


def _audit_supply_exports(root, year, assumptions, prices, source_hashes):
    folder = Path(root) / f"tyndp-supply-{year}"
    summary_path = folder / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    archived_inputs = summary.get("input_sha256", {})
    if summary.get("target_year") != year or any(archived_inputs.get(name) != digest
                                                   for name, digest in source_hashes.items()):
        raise ValueError(f"Archived supply inputs differ from the audited workbooks for {year}")
    path = folder / "thermal_offers.csv"
    rows = pd.read_csv(path)
    keys = list(zip(rows.fuel, rows.plant_type.str.removesuffix(" biofuel"), strict=True))
    technology = assumptions.reindex(keys).set_axis(rows.index)
    fuel = [pricing_fuel(node, name) for node, name in zip(rows.node, rows.fuel, strict=True)]
    pure_fuel = rows.biofuel_fraction.eq(0)
    expected_fuel = np.asarray([prices[name] for name in fuel]) * 3.6 / technology.efficiency_ncv
    expected_carbon = (3.6 * prices[CARBON] / 1000 * technology.emissions_kg_per_net_gj
                       / technology.efficiency_ncv * (1 - rows.biofuel_fraction))
    residuals = {
        "unblended_fuel": rows.fuel_eur_per_mwh[pure_fuel] - expected_fuel[pure_fuel],
        "carbon": rows.carbon_eur_per_mwh - expected_carbon,
        "variable_om": rows.variable_om_eur_per_mwh - technology.variable_om_eur_per_mwh,
        "total": rows.offer_eur_per_mwh - (
            rows.fuel_eur_per_mwh + rows.carbon_eur_per_mwh + rows.variable_om_eur_per_mwh
        ),
    }
    if rows.empty or any(not np.allclose(residual, 0, atol=1e-8, rtol=0) for residual in residuals.values()):
        raise ValueError(f"Archived thermal costs do not reconcile with the published components for {year}")
    return {"sha256": _sha256(path), "supply_summary_sha256": _sha256(summary_path),
            "thermal_rows": len(rows), "unblended_fuel_rows": int(pure_fuel.sum()),
            "max_absolute_residual_eur_per_mwh": {key: float(diff.abs().max()) if len(diff) else None
                                                  for key, diff in residuals.items()}}


def audit_tyndp_commodities(root, output, *, supply_root=None):
    """Export native commodity units and verify the cost stack used in archived offers."""
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise ValueError('Install the workbook reader with pip install -e ".[metered]"') from None
    root, output = Path(root), Path(output)
    if output.resolve() == root.resolve():
        raise ValueError("Use a separate output directory for the TYNDP commodity audit")
    prices, common, factors, blend, shares, sources = read_tyndp_cost_inputs(load_workbook, root)
    source_hashes = {path.name: _sha256(path) for path in sources}
    commodities, technologies, anchors = [], [], {}
    for index, year in enumerate(YEARS):
        values = {fuel: value[index] for fuel, value in prices.items()}
        parameters = pd.DataFrame(
            [(*key, efficiency, om, factors[key][index]) for key, (efficiency, om) in common.items()],
            columns=["fuel", "plant_type", "efficiency_ncv", "variable_om_eur_per_mwh", "emissions_kg_per_net_gj"],
        ).set_index(["fuel", "plant_type"])
        technologies.append(parameters.reset_index().assign(year=year))
        for fuel, value in values.items():
            native_unit = "EUR/tCO2" if fuel == CARBON else "EUR/net GJ"
            commodities.append((year, fuel, value, native_unit, None if fuel == CARBON else value * 3.6,
                                fuel not in REFERENCE_FUELS))
        anchor = {"blended_gas_eur_per_mwh_thermal": values["Gas"] * 3.6,
                  "natural_gas_reference_eur_per_mwh_thermal": values["Natural Gas"] * 3.6,
                  "co2_eur_per_tonne": values[CARBON], "carbon_bearing_gas_share": shares[index],
                  "ccgt_new_kg_co2_per_net_gj": float(parameters.loc[("Gas", "ccgt new"), "emissions_kg_per_net_gj"])}
        if supply_root is not None:
            anchor["archived_offer_reconciliation"] = _audit_supply_exports(
                supply_root, year, parameters, values, source_hashes,
            )
        anchors[str(year)] = anchor
    tables = {
        "commodity_prices.csv": pd.DataFrame(commodities, columns=[
            "year", "source_label", "published_price", "native_unit", "eur_per_mwh_thermal", "used_in_dispatch"
        ]),
        "gas_blend.csv": pd.DataFrame(blend, columns=["year", "component", "energy_share", "eur_per_net_gj"]),
        "thermal_parameters.csv": pd.concat(technologies, ignore_index=True),
    }
    report = {"scenario": "TYNDP 2026 National Trends+", "currency_base_year": 2024,
              "heating_value_basis": "net", "anchors": anchors, "input_sha256": source_hashes}
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        folder = Path(temp)
        for name, table in tables.items():
            table.to_csv(folder / name, index=False)
        report["output_sha256"] = {name: _sha256(folder / name) for name in tables}
        (folder / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        for name in (*tables, "summary.json"):
            (folder / name).replace(output / name)
    return report
