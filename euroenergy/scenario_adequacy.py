"""Screen compact scenario archives for local limits on serving demand."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.chronological import HOURS
from euroenergy.day_ahead import _market_structure
from euroenergy.replay import _quarter_hour
from euroenergy.scenario_run import (
    ARCHIVE_NAME, INDEX_NAME, _apply_variants, _load_archive_window, _read_archive_index, _stores,
)
from euroenergy.sources import _sha256


TOLERANCE_MW = 1e-5
PEAK_FIELDS = ("demand_mw", "available_generation_mw", "optimistic_net_import_mw", "optimistic_storage_discharge_mw",
               "modeled_unserved_mw", "artificial_generation_mw")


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
    areas, offers, corridors, _ = _market_structure(json.dumps(config["market"]), _quarter_hour(summary["start"]))
    stores = _stores(config.get("storage", {}))
    if areas != summary["areas"] or len(offers) != summary["offers"] or len(corridors) != summary["corridors"]:
        raise ValueError("The declared market must match the archived area, offer and corridor columns")
    if len(stores) != summary["storage_units"] or not stores.area.isin(areas).all():
        raise ValueError("The declared storage must match the archived storage and modeled areas")

    zone = np.asarray(areas)
    generator_area = (offers.area.to_numpy()[:, None] == zone).astype(float)
    origin_area = (corridors.origin.to_numpy()[:, None] == zone).astype(float)
    destination_area = (corridors.destination.to_numpy()[:, None] == zone).astype(float)
    storage_power = stores.groupby("area").discharge_mw.sum().reindex(areas, fill_value=0).to_numpy()
    storage_area = (stores.area.to_numpy()[:, None] == zone).astype(float)
    widths = {"demand": len(areas), "available": len(offers), "lower": len(corridors), "upper": len(corridors),
              "unserved": len(areas), "unmodelled_generation_mw": len(areas)}
    if summary.get("dated_storage_limits"):
        widths["discharge_limit_mw"] = len(stores)

    lower_bound_mwh = np.zeros(len(areas))
    unserved_mwh = np.zeros(len(areas))
    artificial_generation_mwh = np.zeros(len(areas))
    peak_gap = np.zeros(len(areas))
    peak_inputs = np.full((len(PEAK_FIELDS), len(areas)), np.nan)
    peak_at = np.full(len(areas), None, dtype=object)
    shortage_quarters = np.zeros(len(areas), dtype=int)
    with ZipFile(root / ARCHIVE_NAME) as archive:
        for (window, intervals), repeats in calendar.groupby(["window", "intervals"], sort=False):
            data = _load_archive_window(archive, window, tuple(widths), "market_artificial_balance_intervals" in summary)
            for name, width in widths.items():
                values = data[name]
                if values.ndim != 2 or values.shape[0] < intervals or values.shape[1] != width:
                    raise ValueError(f"Scenario window {window} has the wrong dimensions for {name}")
                data[name] = values[:intervals]
                if not np.isfinite(data[name]).all():
                    raise ValueError(f"Scenario window {window} has non-finite values in {name}")
            demand, generation = data["demand"], data["available"] @ generator_area
            max_imports = data["upper"] @ destination_area - data["lower"] @ origin_area
            unserved, artificial = data["unserved"], data["unmodelled_generation_mw"]
            possible_discharge = (data["discharge_limit_mw"] @ storage_area if "discharge_limit_mw" in data
                                  else np.broadcast_to(storage_power, demand.shape))
            gap = np.maximum(0, demand - generation - max_imports - possible_discharge)
            if (gap > unserved + artificial + TOLERANCE_MW).any():
                raise ValueError(f"Scenario window {window} supplies more load than its optimistic envelope allows")

            count = len(repeats)
            lower_bound_mwh += gap.sum(axis=0) * HOURS * count
            unserved_mwh += unserved.sum(axis=0) * HOURS * count
            artificial_generation_mwh += artificial.sum(axis=0) * HOURS * count
            shortage_quarters += (gap > TOLERANCE_MW).sum(axis=0) * count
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
    }
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        table, report = Path(temp) / "scenario_area_adequacy.csv", Path(temp) / "scenario_adequacy.json"
        frame.to_csv(table)
        result["area_adequacy_sha256"] = _sha256(table)
        report.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        for path in (table, report):
            path.replace(output / path.name)
    return result
