"""Audit the physical feasibility of committed compact scenario results."""

import hashlib
import json
from functools import lru_cache
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

import numpy as np
import pandas as pd
from scipy import sparse

from euroenergy.chronological import CORRIDOR_BUDGET_TOLERANCE, HOURS
from euroenergy.replay import _quarter_hour
from euroenergy.scenario_response_audit import BUDGET_KEYS, DemandResponseAudit
from euroenergy.scenario_run import (
    ARCHIVE_NAME, BALANCE_FIELDS, CONVERSION_FACTOR_FIELD, DATED_STORAGE_FIELDS, INDEX_NAME, TERMINAL_VALUE_FIELD,
    _additional_carriers, _apply_variants,
    _carrier_energy_totals, _load_archive_window, _profile_clocks, _read_archive_index, _scenario_market,
    _slice_inputs, _stores, _synthetic_carbon_budget, _terminal_water_profiles, _timeline_profiles, _variable_conversion_profiles,
)
from euroenergy.scenario_target_audit import PENALTY, ReservoirTargetAudit
from euroenergy.sources import _sha256


TOLERANCE = 1e-5
AREA_FIELDS = ("demand", "unserved", *BALANCE_FIELDS)
STORE_FIELDS = ("energy", "charge", "discharge", "inflow_mw", "spill")
ENERGY_TOTALS = {
    "unserved": "unserved_mwh",
    **{field: field.removesuffix("_mw") + "_mwh" for field in BALANCE_FIELDS},
}
METRICS = {
    "max_market_balance_residual_mw": ("market balance", "MW"),
    "max_market_bound_difference_mw": ("market bound", "MW"),
    "max_storage_balance_residual_mwh": ("storage energy balance", "MWh"),
    "max_energy_bound_difference_mwh": ("storage energy bound", "MWh"),
    "max_storage_power_bound_difference_mw": ("storage power bound", "MW"),
    "max_simultaneous_storage_mw": ("simultaneous storage charge and discharge", "MW"),
    "max_interwindow_energy_difference_mwh": ("storage carryover", "MWh"),
}


def _max_excess(*differences):
    return max(float(values.max(initial=0)) for values in differences)


def _committed_data(archive, window, intervals, widths, stored_artificial, record_water_values=False):
    extra = (TERMINAL_VALUE_FIELD,) if record_water_values else ()
    data = _load_archive_window(archive, window, (*widths, "initial_mwh", *extra), stored_artificial)
    for name, width in widths.items():
        values = data[name]
        if values.ndim != 2 or values.shape[0] < intervals or values.shape[1] != width:
            raise ValueError(f"{name} must cover {intervals} committed quarters and {width} columns")
        data[name] = values[:intervals]
    if data["initial_mwh"].shape != (widths["energy"],):
        raise ValueError("initial_mwh must contain one opening state per storage asset")
    for name, values in data.items():
        if not np.isfinite(values).all():
            raise ValueError(f"{name} contains non-finite values in the committed window")
    return data


def _archived_terminal_values(config, stores, index, lookahead_hours):
    profiles = config["profiles"]
    values, recorded = _terminal_water_profiles(config.get("reservoir_terminal_value_eur_per_mwh_by_profile", {}),
                                                profiles, stores)
    if not recorded:
        return None
    if not isinstance(lookahead_hours, int) or lookahead_hours < 24:
        raise ValueError("An archive with dated terminal water values must declare its lookahead hours")
    step = pd.Timedelta(minutes=15)
    periods = pd.DatetimeIndex(index.utc_start + pd.Timedelta(hours=lookahead_hours) - step)
    last = index.utc_end.iat[-1] - step
    periods = periods.where(periods <= last, last)
    labels = _timeline_profiles(config["phases"], profiles, periods)
    eligible = np.flatnonzero(pd.Index(labels).isin(values))
    expected = np.tile(stores.retained_value_eur_per_mwh.to_numpy(), (len(index), 1))
    if eligible.size:
        (selected_values,) = _slice_inputs(eligible, labels, values, _profile_clocks(periods, annual_days=True))
        expected[eligible] = selected_values
    return expected


def _window_metrics(data, market, stores, storage_area, dated):
    demand, available, generation = (data[key] for key in ("demand", "available", "generation"))
    lower, upper, exchange = (data[key] for key in ("lower", "upper", "exchange"))
    unserved = data["unserved"]
    injection, absorption = (data[field] for field in BALANCE_FIELDS)
    energy, charge, discharge, inflow, spill = (data[field] for field in STORE_FIELDS)
    initial = data["initial_mwh"]
    maximum, charge_limit, discharge_limit = (stores[field].to_numpy() for field in
                                               ("energy_mwh", "charge_mw", "discharge_mw"))
    minimum = np.zeros_like(maximum)
    if dated:
        minimum, maximum, charge_limit, discharge_limit = (
            data[field] for field in ("minimum_energy_mwh", "maximum_energy_mwh",
                                      "charge_limit_mw", "discharge_limit_mw")
        )
    previous = np.vstack((initial, energy[:-1]))
    stored_change = HOURS * (inflow + charge * stores.charge_efficiency.to_numpy()
                             - discharge / stores.discharge_efficiency.to_numpy())
    reservoir = stores.kind.eq("reservoir").to_numpy()
    zonal_flow = market.balance @ np.column_stack((generation, unserved, exchange)).T
    if market.variable_columns.size:
        columns = market.variable_columns
        adjustment = (data[CONVERSION_FACTOR_FIELD] - market.received_fraction[columns]) * exchange[:, columns]
        np.add.at(zonal_flow, market.variable_destinations, adjustment.T)
    storage_flow = storage_area @ (discharge - charge).T
    return {
        "max_market_balance_residual_mw": _max_excess(np.abs((zonal_flow + storage_flow).T
                                                            + injection - absorption - demand)),
        "max_market_bound_difference_mw": _max_excess(
            -available, lower - upper, -generation, generation - available, lower - exchange, exchange - upper,
            -unserved, unserved - np.maximum(demand, 0), -injection, -absorption, -lower[:, market.directed_corridors],
        ),
        "max_storage_balance_residual_mwh": _max_excess(np.abs(energy - previous + spill - stored_change)),
        "max_energy_bound_difference_mwh": _max_excess(
            -initial, initial - stores.energy_mwh.to_numpy(), -minimum, minimum - maximum,
            maximum - stores.energy_mwh.to_numpy(), minimum - energy, energy - maximum, -spill, spill[:, ~reservoir],
        ),
        "max_storage_power_bound_difference_mw": _max_excess(
            -charge_limit, charge_limit - stores.charge_mw.to_numpy(), -charge, charge - charge_limit,
            -discharge_limit, discharge_limit - stores.discharge_mw.to_numpy(), -discharge, discharge - discharge_limit,
            -inflow, inflow[:, ~reservoir],
        ),
        "max_simultaneous_storage_mw": _max_excess(np.minimum(charge, discharge)),
    }


def audit_scenario_archive(scenario_dir, input_path, output, *, planning_registry=None):
    """Check committed dispatch and constraints without rerunning the scenario."""
    root, input_path, output = map(Path, (scenario_dir, input_path, output))
    archive_path, index_path, summary_path = (root / name for name in (ARCHIVE_NAME, INDEX_NAME, "summary.json"))
    if output.resolve() in {path.resolve() for path in (root, archive_path, index_path, summary_path, input_path)}:
        raise ValueError("Write the audit report separately from the scenario inputs and archive")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    raw = input_path.read_bytes()
    configuration_sha256 = hashlib.sha256(raw).hexdigest()
    if configuration_sha256 != summary["scenario_sha256"]:
        raise ValueError("The input configuration must match the solved scenario")
    index = _read_archive_index(root, summary)
    config = json.loads(raw)
    fixed_relief = _apply_variants(config, summary.get("variants", []))
    assignment = None
    if planning_registry is not None or "planning_assignment" in summary:
        from euroenergy.planning_identity import REGISTRY, bind_archive, read_identity

        registry = Path(planning_registry) if planning_registry is not None else REGISTRY
        if output.resolve() == registry.resolve() or fixed_relief:
            raise ValueError("Planning audit requires a separate report and unmodified transfer limits")
        assignment = bind_archive(read_identity(registry), config, summary)
    start, stop = map(_quarter_hour, (summary["start"], summary["end_exclusive"]))
    market = _scenario_market(config, start)
    areas, offers, corridors = market.areas.tolist(), market.offers, market.corridors
    electricity = market.electricity if not market.electricity.all() else slice(None)
    carbon = _synthetic_carbon_budget(config, market, start, stop)
    used_carbon = 0.0
    stores = _stores(config.get("storage", {}))
    if areas != summary["areas"] or not stores.area.isin(areas).all():
        raise ValueError("The declared market and storage areas must match the archive")
    for name, size in (("offers", len(offers)), ("corridors", len(corridors)), ("storage_units", len(stores))):
        if name in summary and summary[name] != size:
            raise ValueError(f"The declared number of {name} must match the archive")
    carriers = _additional_carriers(market)
    if any(market.areas[carriers.get(name, np.zeros(len(areas), dtype=bool))].tolist() != summary.get(f"{name}_areas", [])
           for name in ("hydrogen", "synthetic_fuel", "heat")):
        raise ValueError("The declared carrier areas must match the archived market")
    if config["market"].get("prosumer_parent_areas", {}) != summary.get("prosumer_parent_areas", {}):
        raise ValueError("The declared prosumer areas must match the archived market")
    storage_area = sparse.csc_matrix(
        (np.ones(len(stores)), (pd.Index(areas).get_indexer(stores.area), np.arange(len(stores)))),
        shape=(len(areas), len(stores)),
    )
    dated = summary.get("dated_storage_limits", False)
    widths = dict.fromkeys(AREA_FIELDS, len(areas)) | dict.fromkeys(STORE_FIELDS, len(stores))
    widths.update(available=len(offers), generation=len(offers), lower=len(corridors),
                  upper=len(corridors), exchange=len(corridors))
    if dated:
        widths.update(dict.fromkeys(DATED_STORAGE_FIELDS, len(stores)))
    conversion_profiles = _variable_conversion_profiles(config, market)
    if conversion_profiles:
        widths[CONVERSION_FACTOR_FIELD] = len(market.variable_columns)
    targets = ReservoirTargetAudit(config, stores) if config.get(PENALTY) else None
    if targets is not None:
        widths.update(dict.fromkeys(targets.archive_fields, len(stores)))
    stored_artificial = any(f"market_{ENERGY_TOTALS[name]}" in summary for name in BALANCE_FIELDS)
    response = None
    if any(config.get(key) for key in BUDGET_KEYS):
        response = DemandResponseAudit(config, offers.index, index.utc_start.iat[0], index.utc_end.iat[-1])
    water_values = _archived_terminal_values(config, stores, index, summary.get("lookahead_hours"))
    maximum = dict.fromkeys(METRICS, 0.0)
    totals = dict.fromkeys(ENERGY_TOTALS, 0.0)
    carrier_balance = {name: dict.fromkeys(ENERGY_TOTALS.values(), 0.0) for name in carriers}
    previous = None
    with ZipFile(archive_path) as archive:
        @lru_cache(maxsize=64)
        def audit_window(window, intervals):
            data = _committed_data(archive, window, intervals, widths, stored_artificial, water_values is not None)
            return (
                data["initial_mwh"], data["energy"][-1].copy(),
                _window_metrics(data, market, stores, storage_area, dated),
                {name: float(data[name][:, electricity].sum()) * HOURS for name in ENERGY_TOTALS},
                {name: _carrier_energy_totals(data, columns) for name, columns in carriers.items()},
                carbon.used(data["exchange"], HOURS) if carbon is not None else 0.0,
                response.usage(data) if response is not None else None,
                targets.payload(data) if targets is not None else None,
                data.get(TERMINAL_VALUE_FIELD),
                data.get(CONVERSION_FACTOR_FIELD),
            )

        for position, row in enumerate(index.itertuples(index=False)):
            label = f"Scenario window {row.window} at {row.utc_start.isoformat()}"
            try:
                (initial, closing, metrics, energy_totals, carrier_totals, carbon_used, usage, target_payload,
                 terminal, factors) = audit_window(row.window, row.intervals)
            except (BadZipFile, KeyError, ValueError) as error:
                raise ValueError(f"{label}: {error}") from error
            if water_values is not None and not np.array_equal(terminal, water_values[position]):
                raise ValueError(f"{label}: terminal water values differ from the last lookahead quarter")
            if conversion_profiles:
                periods = pd.date_range(row.utc_start, periods=row.intervals, freq="15min")
                names = _timeline_profiles(config["phases"], conversion_profiles, periods)
                (expected,) = _slice_inputs(np.arange(row.intervals), names, conversion_profiles, _profile_clocks(periods))
                if not np.array_equal(factors, expected):
                    raise ValueError(f"{label}: conversion factors differ from the dated inputs")
            if previous is not None:
                maximum["max_interwindow_energy_difference_mwh"] = max(
                    maximum["max_interwindow_energy_difference_mwh"], _max_excess(np.abs(initial - previous))
                )
            previous = closing
            for name, value in metrics.items():
                maximum[name] = max(maximum[name], value)
            for name, value in maximum.items():
                if value > TOLERANCE:
                    description, unit = METRICS[name]
                    raise ValueError(f"{label}: {description} residual {value:g} {unit} exceeds {TOLERANCE:g} {unit}")
            for name, value in energy_totals.items():
                totals[name] += value
            for name, amounts in carrier_totals.items():
                for field, amount in amounts.items():
                    carrier_balance[name][field] += amount
            used_carbon += carbon_used
            if carbon is not None and used_carbon > carbon.remaining + CORRIDOR_BUDGET_TOLERANCE:
                raise ValueError(f"{label}: cumulative carbon use exceeds the annual synthetic fuel budget")
            if response is not None:
                response.append(row.utc_start, usage)
            if targets is not None:
                targets.append(row.utc_start, target_payload)
    for name, amount in totals.items():
        key = f"market_{ENERGY_TOTALS[name]}"
        declared = summary[key] if name == "unserved" or stored_artificial else 0
        if not isclose(amount, declared, rel_tol=1e-12, abs_tol=1e-6):
            raise ValueError(f"Recomputed {key} {amount:g} MWh differs from the declared {declared:g} MWh")
    response_report = response.report(summary) if response is not None else None

    report = {
        "study": "committed_scenario_physical_audit",
        "start": summary["start"], "end_exclusive": summary["end_exclusive"],
        "quarters": int(index.intervals.sum()), "areas": len(areas), "committed_windows": len(index),
        "storage_units": len(stores), "configuration_sha256": configuration_sha256,
        "archive_sha256": _sha256(archive_path), "index_sha256": _sha256(index_path),
        **maximum, "market_unserved_mwh": totals["unserved"],
        "market_artificial_mwh": {ENERGY_TOTALS[name]: totals[name] for name in BALANCE_FIELDS},
    }
    if response_report is not None:
        report["demand_response_budgets"] = response_report
    for carrier, amounts in carrier_balance.items():
        name = f"{carrier}_balance"
        declared = summary.get(name, {})
        if (declared.keys() != amounts.keys()
                or any(not isclose(amount, declared[field], rel_tol=1e-12, abs_tol=1e-6) for field, amount in amounts.items())):
            raise ValueError(f"Recomputed {carrier} energy totals differ from the archive summary")
        report[name] = amounts
    if carbon is not None:
        declared = summary.get("synthetic_fuel_carbon_tonnes", {})
        if (declared.get("limit") != carbon.remaining
                or not isclose(used_carbon, declared.get("used", np.inf), rel_tol=1e-12, abs_tol=1e-6)):
            raise ValueError("Recomputed synthetic fuel carbon tonnes differ from the archive summary")
        report["synthetic_fuel_carbon_tonnes"] = {"limit": carbon.remaining, "used": used_carbon}
    if assignment is not None:
        report["planning_assignment"] = assignment
    if targets is not None:
        report["reservoir_target_checks"] = targets.report(summary)
    if water_values is not None:
        report["terminal_water_value_windows_checked"] = len(index)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        report_path = Path(temp) / "scenario-audit.json"
        report_path.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        report_path.replace(output)
    return report
