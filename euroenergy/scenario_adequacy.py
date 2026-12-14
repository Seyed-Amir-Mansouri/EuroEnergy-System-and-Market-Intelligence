"""Screen compact scenario archives for local limits on serving demand."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.chronological import HOURS
from euroenergy.replay import _quarter_hour
from euroenergy.scenario_run import (
    ARCHIVE_NAME, CONVERSION_FACTOR_FIELD, INDEX_NAME, _additional_carriers, _apply_variants, _load_archive_window,
    _read_archive_index, _scenario_market, _stores,
)
from euroenergy.sources import _sha256


TOLERANCE_MW = 1e-5
PEAK_FIELDS = ("demand_mw", "available_generation_mw", "optimistic_net_import_mw", "optimistic_storage_discharge_mw",
               "modeled_unserved_mw", "artificial_generation_mw")


def _storage_supply_envelopes(data, stores, storage_area):
    discharge = data.get("discharge_limit_mw", stores.discharge_mw.to_numpy())
    minimum = data.get("minimum_energy_mwh", 0.0)
    opening = np.vstack((data["initial_mwh"], data["energy"][:-1]))
    usable = np.maximum(0, opening + HOURS * data["inflow_mw"] - minimum)
    energy_limited_power = usable * stores.discharge_efficiency.to_numpy() / HOURS
    rated = np.broadcast_to(discharge, opening.shape) @ storage_area
    return rated, np.minimum(discharge, energy_limited_power) @ storage_area


def screen_scenario_adequacy(scenario_dir, input_path, output):
    """Reconstruct an optimistic supply envelope independently for each market area."""
    root, input_path, output = map(Path, (scenario_dir, input_path, output))
    if output.resolve() == root.resolve():
        raise ValueError("The adequacy output must differ from the scenario directory")
    summary = json.loads((root / "summary.json").read_text(encoding="utf-8"))
    raw = input_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != summary["scenario_sha256"]:
        raise ValueError("The input configuration must match the solved scenario")
    calendar = _read_archive_index(root, summary)
    config = json.loads(raw)
    _apply_variants(config, summary["variants"])
    market = _scenario_market(config, _quarter_hour(summary["start"]))
    areas, offers, corridors = market.areas.tolist(), market.offers, market.corridors
    stores = _stores(config.get("storage", {}))
    if areas != summary["areas"] or len(offers) != summary["offers"] or len(corridors) != summary["corridors"]:
        raise ValueError("The declared market must match the archived area, offer and corridor columns")
    if len(stores) != summary["storage_units"] or not stores.area.isin(areas).all():
        raise ValueError("The declared storage must match the archived storage and modeled areas")

    zone = np.asarray(areas)
    generator_area = (offers.area.to_numpy()[:, None] == zone).astype(float)
    origin_area = (corridors.origin.to_numpy()[:, None] == zone).astype(float)
    destination_area = (corridors.destination.to_numpy()[:, None] == zone).astype(float)
    storage_area = (stores.area.to_numpy()[:, None] == zone).astype(float)
    widths = {"demand": len(areas), "available": len(offers), "lower": len(corridors), "upper": len(corridors),
              "unserved": len(areas), "unmodelled_generation_mw": len(areas),
              "energy": len(stores), "inflow_mw": len(stores)}
    if summary.get("dated_storage_limits"):
        widths.update(discharge_limit_mw=len(stores), minimum_energy_mwh=len(stores))
    if market.variable_columns.size:
        widths[CONVERSION_FACTOR_FIELD] = len(market.variable_columns)

    lower_bound_mwh = np.zeros(len(areas))
    stock_conditioned_mwh = np.zeros(len(areas))
    unserved_mwh = np.zeros(len(areas))
    artificial_generation_mwh = np.zeros(len(areas))
    peak_gap = np.zeros(len(areas))
    peak_inputs = np.full((len(PEAK_FIELDS), len(areas)), np.nan)
    peak_at = np.full(len(areas), None, dtype=object)
    shortage_quarters = np.zeros(len(areas), dtype=int)
    stock_conditioned_quarters = np.zeros(len(areas), dtype=int)
    with ZipFile(root / ARCHIVE_NAME) as archive:
        for (window, intervals), repeats in calendar.groupby(["window", "intervals"], sort=False):
            data = _load_archive_window(archive, window, (*widths, "initial_mwh"),
                                        "market_artificial_balance_intervals" in summary)
            initial = data["initial_mwh"]
            if initial.shape != (len(stores),) or not np.isfinite(initial).all():
                raise ValueError(f"Scenario window {window} must contain one finite opening stock per store")
            for name, width in widths.items():
                values = data[name]
                if values.ndim != 2 or values.shape[0] < intervals or values.shape[1] != width:
                    raise ValueError(f"Scenario window {window} has the wrong dimensions for {name}")
                data[name] = values[:intervals]
                if not np.isfinite(data[name]).all():
                    raise ValueError(f"Scenario window {window} has non-finite values in {name}")
            demand, generation = data["demand"], data["available"] @ generator_area
            max_imports = market.received_mw(data["upper"], data.get(CONVERSION_FACTOR_FIELD)) @ destination_area
            max_imports -= data["lower"] @ origin_area
            unserved, artificial = data["unserved"], data["unmodelled_generation_mw"]
            possible_discharge, stock_limited_discharge = _storage_supply_envelopes(data, stores, storage_area)
            demand_after_generation_and_imports = demand - generation - max_imports
            gap = np.maximum(0, demand_after_generation_and_imports - possible_discharge)
            stock_gap = np.maximum(0, demand_after_generation_and_imports - stock_limited_discharge)
            if (stock_gap > unserved + artificial + TOLERANCE_MW).any():
                raise ValueError(f"Scenario window {window} supplies more load than its opening-stock envelope allows")

            count = len(repeats)
            lower_bound_mwh += gap.sum(axis=0) * HOURS * count
            stock_conditioned_mwh += stock_gap.sum(axis=0) * HOURS * count
            unserved_mwh += unserved.sum(axis=0) * HOURS * count
            artificial_generation_mwh += artificial.sum(axis=0) * HOURS * count
            shortage_quarters += (gap > TOLERANCE_MW).sum(axis=0) * count
            stock_conditioned_quarters += (stock_gap > TOLERANCE_MW).sum(axis=0) * count
            worst_rows = gap.argmax(axis=0)
            worst = gap[worst_rows, np.arange(len(areas))]
            update = (worst > peak_gap) & (worst > TOLERANCE_MW)
            peak_gap[update] = worst[update]
            peak_start = repeats.utc_start.iat[0] + pd.to_timedelta(worst_rows * 15, unit="min")
            peak_at[update] = peak_start[update].strftime("%Y-%m-%dT%H:%M:%SZ")
            evidence = demand, generation, max_imports, possible_discharge, unserved, artificial
            for i, series in enumerate(evidence):
                peak_inputs[i, update] = series[worst_rows[update], np.flatnonzero(update)]

    frame = pd.DataFrame({
        "modeled_unserved_mwh": unserved_mwh, "artificial_generation_mwh": artificial_generation_mwh,
        "minimum_shortfall_mwh": lower_bound_mwh, "quarters_with_minimum_shortfall": shortage_quarters,
        "stock_conditioned_minimum_shortfall_mwh": stock_conditioned_mwh,
        "quarters_with_stock_conditioned_shortfall": stock_conditioned_quarters,
        "peak_minimum_shortfall_mw": peak_gap, "peak_minimum_shortfall_utc": peak_at,
        **dict(zip(PEAK_FIELDS, peak_inputs, strict=True)),
    }, index=pd.Index(areas, name="area"))
    result = {
        "study": "local_supply_envelope", "scenario": summary["name"], "scenario_sha256": summary["scenario_sha256"],
        "window_archive_sha256": _sha256(root / ARCHIVE_NAME), "window_index_sha256": _sha256(root / INDEX_NAME),
        "quarters": int(calendar.intervals.sum()), "areas": len(areas),
        "areas_with_minimum_shortfall": int((peak_gap > TOLERANCE_MW).sum()),
        "modeled_unserved_mwh": float(unserved_mwh.sum()), "artificial_generation_mwh": float(artificial_generation_mwh.sum()),
        "minimum_shortfall_mwh": float(lower_bound_mwh.sum()),
        "stock_conditioned_minimum_shortfall_mwh": float(stock_conditioned_mwh.sum()),
    }
    if not market.electricity.all():
        frame["carrier"] = market.carriers
        fields = (
            "modeled_unserved_mwh", "artificial_generation_mwh", "minimum_shortfall_mwh",
            "stock_conditioned_minimum_shortfall_mwh",
        )
        result.update({field: float(frame.loc[market.electricity, field].sum()) for field in fields})
        for name, mask in _additional_carriers(market).items():
            result[name] = {field: float(frame.loc[mask, field].sum()) for field in fields}
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        table, report = Path(temp) / "scenario_area_adequacy.csv", Path(temp) / "scenario_adequacy.json"
        frame.to_csv(table)
        result["area_adequacy_sha256"] = _sha256(table)
        report.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        for path in (table, report):
            path.replace(output / path.name)
    return result
