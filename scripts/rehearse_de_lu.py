"""Exercise the frozen DE-LU pipeline with generated inputs in an isolated directory."""

import argparse
from datetime import timedelta
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import de_lu_release as policy
from euroenergy.day_ahead import run_forecast_archive
from euroenergy.forecast_benchmark import ACTUAL, run_forecast_benchmark
from euroenergy.forecast_preflight import run_forecast_preflight
from euroenergy.sources import _sha256


def synthetic_inputs(root):
    root.mkdir(exist_ok=False, parents=True)
    market = {"available_at_utc": "2025-12-01T00:00Z", "areas": ["DE-LU"],
              "offers": {"base": "DE-LU"}, "corridors": {}}
    calendar, history, weather = [], [], []
    for day in pd.date_range("2025-12-25", "2026-05-10"):
        first = day.tz_localize(policy.ZONE).tz_convert("UTC")
        end = (day + timedelta(days=1)).tz_localize(policy.ZONE).tz_convert("UTC")
        quarters = pd.date_range(first, end, inclusive="left", freq="15min")
        clock = (day - timedelta(hours=12)).tz_localize(policy.ZONE).tz_convert("UTC")
        cutoff = clock - timedelta(hours=1)
        if str(day.date()) == "2026-04-28":
            clock += timedelta(minutes=20)
        issued = clock + timedelta(hours=1)
        angle = np.arange(len(quarters))*2*np.pi/96
        price = 41.0 + 5*np.sin(angle) + day.dayofyear % 7
        history.append(pd.DataFrame({
            "utc_start": quarters, "area": policy.AREA, ACTUAL: price, "published_at_utc": issued,
            "available_at_utc": issued, "revision_id": "generated-1", "native_minutes": 15,
            "source_ref": "generated test fixture", "availability_basis": "operator_publication",
        }))
        if first < policy.TRAIN:
            continue
        folder = root / str(day.date())
        folder.mkdir()
        (folder / "market.json").write_text(json.dumps(market))
        shared = pd.DataFrame({"utc_start": quarters, "available_at_utc": cutoff, "published_at_utc": cutoff,
                               "native_minutes": 15, "revision_id": "fixture", "source_ref": "synthetic"})
        shared.assign(area=policy.AREA, demand_mw=190+np.sin(angle)).to_csv(folder / "demand.csv", index=False)
        shared.assign(offer="base", available_mw=250, offer_eur_per_mwh=44).to_csv(folder / "offers.csv", index=False)
        (folder / "corridors.csv").write_text("utc_start,available_at_utc,border,lower_mw,upper_mw\n")
        calendar.append({"start_utc": first, "end_utc": end, "auction_close_utc": clock,
                         "as_of_utc": cutoff, "inputs": folder.name})
        for i, feature in enumerate(policy.WEATHER):
            weather.append(shared.assign(area=policy.AREA, feature=feature,
                                         value=12 + np.cos(angle+i) + day.dayofyear % (i+3)))
    pd.concat(weather).to_csv(root / "weather.csv", index=False)
    pd.DataFrame(calendar).to_csv(root / "calendar.csv", index=False)
    prices = pd.concat(history)
    prices.to_csv(root / "revisions.csv", index=False)
    prices[["utc_start", "area", ACTUAL, "native_minutes"]].to_csv(root / "evaluation.csv", index=False)
    source = root / "synthetic.txt"
    source.write_text("Generated timestamps for exercising code only. No official records or market measurements.")
    documents = [{"file": source.name, "issuer": "SYNTHETIC", "reference": "Test fixture",
                  "sha256": _sha256(source)}]
    proof = {
        "purpose": "synthetic_rehearsal",
        "schema_version": 1, "area": policy.AREA, "market": "SDAC", "last_delivery": "2026-05-10",
        "closures": {"basis": "certified_noon_exceptions", "first_delivery": "2026-01-01",
                     "noon_confirmed_on_all_other_days": True, "exceptions": {"2026-04-28": "2026-04-27T10:20Z"},
                     "documents": documents, "calendar_sha256": _sha256(root / "calendar.csv")},
        "prices": {"basis": "original_and_all_revisions", "first_delivery": "2025-12-25",
                   "documents": documents, "revisions_sha256": _sha256(root / "revisions.csv")},
    }
    (root / "evidence.json").write_text(json.dumps(proof, indent=2))


def preflight(root, evaluate):
    return run_forecast_preflight(
        root / "calendar.csv", root / "revisions.csv", root / ("check.json" if evaluate else "inputs.json"),
        policy.TRAIN, policy.END, area=policy.AREA, min_lead_minutes=60, feature_archive=root / "weather.csv",
        selection_start=policy.SELECT, holdout_start=policy.HOLDOUT, operator_evidence=root / "evidence.json",
        forecasts=root / "forecast/forecasts.csv" if evaluate else None,
        evaluation_path=root / "evaluation.csv" if evaluate else None,
    )


def exercise(root):
    synthetic_inputs(root)
    status = preflight(root, False)
    if not status["ready"] or status["evaluation_price_intervals"] is not None:
        raise ValueError(status["issues"][:4])
    print("Synthetic input preflight passed. Generating 130 daily forecasts.", flush=True)
    run_forecast_archive(root / "calendar.csv", root / "forecast")
    check_generated_benchmark(root)


def rehearsal_summary(root):
    """Report exercise coverage without presenting generated prices as market evidence."""
    def read(name):
        return json.loads((root / name).read_bytes())

    checked = read("check.json")
    result = read("benchmark/forecast_metrics.json")
    area = result["areas"][policy.AREA]
    selection = result["pre_holdout_model_selection"]
    if (result["release_purpose"] != "synthetic_rehearsal" or area["accepted"] is not False
            or area["matched_intervals"] != 2688 or selection["matched_intervals"] != 2684
            or len(area["metrics"]) != 9 or set(selection["mae_eur_per_mwh"]) != set(area["metrics"])
            or result["source_sha256"]["release_preflight"] != _sha256(root / "check.json")
            or checked["ready"] is not True or checked["evaluation_price_intervals"] != 12476
            or read("inputs.json")["evaluation_price_intervals"] is not None):
        raise ValueError("Incomplete or inconsistent generated rehearsal")
    return {
        "schema_version": 1, "purpose": result["release_purpose"], "accepted": area["accepted"],
        "input_preflight_read_evaluation": False, "auction_days": read("forecast/forecast_archive.json")["forecasts"],
        "price_intervals_with_prefix": checked["release_evidence"]["price_intervals_with_prefix"],
        "initial_training_quarters": selection["training_intervals"],
        "selection_quarters": selection["matched_intervals"], "generated_evaluation_quarters": area["matched_intervals"],
        "missing_lag_intervals": checked["missing_lag_intervals"], "models_and_benchmarks": sorted(area["metrics"]),
        "source_sha256": result["source_sha256"],
        "generated_comparison_sha256": _sha256(root / "benchmark/forecast_comparison.csv"),
    }


def check_generated_benchmark(root):
    status = preflight(root, True)
    if not status["ready"]:
        raise ValueError(status["issues"][:4])
    run_forecast_benchmark(
        root / "forecast/forecasts.csv", root / "revisions.csv", root / "benchmark",
        policy.HOLDOUT, policy.END, training_start=policy.TRAIN, selection_start=policy.SELECT,
        required_area=policy.AREA, min_lead_minutes=60, market_timezone=policy.ZONE,
        feature_archive=root / "weather.csv", persistence_weather_features=policy.WEATHER,
        weather_analog_price=True, weather_analog_holidays=sorted(policy.HOLIDAYS),
        evaluation_path=root / "evaluation.csv", release_preflight=root / "check.json",
    )
    (root / "exercise.json").write_text(json.dumps(rehearsal_summary(root), indent=2) + "\n", encoding="utf-8")
    print("Generated records only. Verified 2,688 matched quarters, seven models and both persistence series.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    exercise(parser.parse_args().output)
