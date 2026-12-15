"""Cross-check national observations and settlement allocation without filling missing demand."""

import json

import numpy as np
import pandas as pd

from euroenergy.history import _series_frame
from euroenergy.nordic_evidence import clocks, proof
from euroenergy.replay_archive import verify_replay_sources
from euroenergy.sources import _sha256, market_folder


def difference(national, total):
    """Report only common measurements on the original UTC support."""
    if (not national.index.equals(total.index) or not national.index.is_unique or not national.index.is_monotonic_increasing
            or not np.isfinite(total).all() or not np.isfinite(national.dropna()).all()
            or national.dropna().empty or total.le(0).any() or national.lt(0.).any()):
        raise ValueError("Invalid national or zonal observations")
    delta = (total - national).dropna()
    return {"common_intervals": len(delta), "mean_absolute_difference_mw": round(float(delta.abs().mean()), 6),
            "max_absolute_difference_mw": round(float(delta.abs().max()), 6),
            "mean_zonal_minus_national_mw": round(float(delta.mean()), 6)}


def swedish_displacement(national, settlement, actual):
    """Energy assigned to a different area, with each transfer counted once."""
    if (national.empty or not national.index.equals(pd.date_range(national.index[0], periods=len(national), freq="15min"))
            or not national.index.equals(settlement.index) or not national.index.equals(actual.index)
            or not settlement.columns.is_unique or not actual.columns.is_unique
            or set(settlement) != set(actual)
            or not np.isfinite(settlement.to_numpy()).all() or not np.isfinite(actual.to_numpy()).all()
            or not np.isfinite(national).all() or settlement.sum(axis=1).le(0.).any()
            or actual.lt(0.).any().any() or settlement.lt(0.).any().any()
            or not np.allclose(national, actual.sum(axis=1), atol=1e-6, rtol=0)):
        raise ValueError("Swedish reallocation must preserve national demand")
    estimated = settlement.div(settlement.sum(axis=1), axis=0).mul(national, axis=0)
    return float((actual - estimated).abs().to_numpy().sum() / 8)


def compare(data, window, span, actuals, settlements, gross):
    first, end = span["calibration_start"], span["end_exclusive"]
    full, study = clocks(span)
    archive = verify_replay_sources(data, first, end, separate_prices=True)
    control = proof("nordic-national-controls-2026")["windows"][window]
    absent = [r for r in archive["sources"] if r["status"] != "available"]
    if (archive["manifest_sha256"] != control["base_manifest_sha256"] or archive["status_counts"] != control["base_status"]
            or absent != control["unavailable_inputs"]):
        raise ValueError("Different national control archives or missing source requests")
    sources = {r["source_id"]: r for r in archive["sources"]}
    folder = market_folder(data, first, end)
    summary = {}
    for country in ("NO", "SE", "DK", "IT", "BG"):
        name = f"public_power/{country}.json"
        source = sources[name]
        raw = json.loads((folder / name).read_bytes())
        payload, = [v["data"] for v in raw["production_types"] if v["name"] == "Load"]
        frame, minutes = _series_frame(raw, {"Load": payload}, full)
        if (minutes != (60 if country == "BG" else 15) or minutes != source["native_minutes"] or source["unit"] != "MW"
                or source["geography"] != country or source["sha256"] != _sha256(folder / name)):
            raise ValueError(f"Incorrect national load units, time base, file or area for {country}")
        load = frame.Load.loc[study]
        missing = [t.isoformat() for t in load.index[load.isna()]]
        expected = []
        if window == "october" and country in ("BG", "DK"):
            expected = control["load_evidence"]["countries"][country]["unresolved_quarters_utc"]
        if (missing != expected or not np.isfinite(load.dropna()).all() or load.lt(0).any()
                or frame.Load.iloc[:672].isna().any()):
            raise ValueError(f"Different or invalid national load for {country}")
        entry = summary[country] = {
            "source": name, "source_sha256": source["sha256"], "reuse": source["reuse"],
            "native_minutes": minutes, "native_intervals": int(load.count()) * 15 // minutes,
            "observed_quarters": int(load.count()), "missing_utc": missing,
            "observed_mwh": round(float(load.sum()) / 4, 6),
        }
        if country in actuals:
            observed = pd.DataFrame({z: b.load.loc[study] for z, b in actuals[country].items()})
            entry["entsoe_a65"] = difference(load, observed.sum(axis=1, skipna=False))
            if country == "SE":
                moved = swedish_displacement(load, settlements[country].loc[study], observed)
                if window == "august":
                    benchmark = proof("august-2026-nordic-replay")["swedish_demand"]
                    if (abs(moved - benchmark["reallocated_mwh"]) > 1e-6
                            or entry["observed_mwh"] != benchmark["swedish_load_mwh"]):
                        raise ValueError("Swedish reallocation differs from the frozen replay")
                entry["reallocated_mwh"] = round(moved, 6)
        if country in settlements:
            volumes = settlements[country].loc[study]
            entry["esett_exp15"] = difference(load, volumes.sum(axis=1, skipna=False))
        if country == "DK":
            # Never compute a national hour using fewer than four valid quarters.
            hourly = load.resample("h").sum(min_count=4) / 4
            entry["energinet_gross_hourly"] = difference(hourly, gross.loc[hourly.index].sum(axis=1, skipna=False))
    return {"base_manifest_sha256": archive["manifest_sha256"], "status": archive["status_counts"],
            "unavailable_inputs": absent, "evaluation_demand": summary}
