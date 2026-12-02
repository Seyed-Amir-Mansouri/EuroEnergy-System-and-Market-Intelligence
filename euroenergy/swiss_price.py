"""Frozen-fit Swiss hourly price benchmark with lagged fundamentals."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.history import AS_OBSERVED, OFFER_PRICES, _read, _series_frame, _swiss_lagged_profile
from euroenergy.replay import _quarter_hour
from euroenergy.sources import MARKET_URL, Download, download, market_folder


TIMEZONE = "Europe/Zurich"
RIDGE_STRENGTH = 0.1
PRICE_FEATURES = ["daily_minus_weekly_eur_per_mwh"]
FUNDAMENTAL_FEATURES = ["forecast_load_mw", "forecast_availability_mw"]


def _complete_hourly(frame):
    hours = frame.resample("h")
    return hours.mean().where(hours.count().eq(4))


def _features(prices, power, targets):
    previous_day = _swiss_lagged_profile(prices, targets, days=1)
    previous_week = _swiss_lagged_profile(prices, targets, days=7)
    lagged_power = _swiss_lagged_profile(power, targets, days=2)
    dispatchable = sorted(set(power.columns) - AS_OBSERVED - {"Load"})
    variable = sorted(AS_OBSERVED.intersection(power.columns))
    if not dispatchable or not variable or "Load" not in power:
        raise ValueError("Swiss forecast inputs need load, variable and dispatchable generation")

    # Use four complete local delivery days ending at D-2. D-1 observations are still arriving at the cutoff.
    local_days = power.index.tz_convert(TIMEZONE).tz_localize(None).normalize()
    by_day = power[dispatchable].groupby(local_days)
    day_starts = pd.date_range(local_days.min(), local_days.max() + pd.Timedelta(days=1), freq="D", tz=TIMEZONE)
    expected_hours = pd.Series(
        (day_starts[1:] - day_starts[:-1]) / pd.Timedelta(hours=1), index=day_starts[:-1].tz_localize(None),
    )
    daily_peaks = by_day.max().where(by_day.count().eq(expected_hours, axis=0)).reindex(expected_hours.index)
    dispatchable_peak = daily_peaks.rolling(4, min_periods=4).max().sum(axis=1, min_count=len(dispatchable))
    lookup_day = targets.tz_convert(TIMEZONE).tz_localize(None).normalize() - pd.Timedelta(days=2)
    available = dispatchable_peak.reindex(lookup_day).to_numpy() * 1.10 + lagged_power[variable].sum(axis=1, min_count=len(variable))
    return pd.DataFrame({
        "observed_eur_per_mwh": prices.reindex(targets),
        "previous_day_eur_per_mwh": previous_day,
        "previous_week_eur_per_mwh": previous_week,
        "daily_minus_weekly_eur_per_mwh": previous_day - previous_week,
        "forecast_load_mw": lagged_power.Load,
        "forecast_availability_mw": available,
    }, index=targets)


def _ridge_correction(train, test, features):
    center = train[features].mean()
    scale = train[features].std(ddof=0).replace(0, 1)
    fit = ((train[features] - center) / scale).to_numpy()
    target = train.observed_eur_per_mwh - train.previous_week_eur_per_mwh
    intercept = target.mean()
    penalty = len(fit) * RIDGE_STRENGTH * np.eye(len(features))
    weights = np.linalg.solve(fit.T @ fit + penalty, fit.T @ (target - intercept))
    predict = ((test[features] - center) / scale).to_numpy()
    return test.previous_week_eur_per_mwh + intercept + predict @ weights


def _hourly_inputs(price_path, power_path, first, end):
    price_raw, power_raw = _read(price_path), _read(power_path)
    if not price_raw or not power_raw:
        raise ValueError("The archive needs Swiss price/CH.json and public_power/CH.json")
    grid = pd.date_range(first, end, freq="15min", inclusive="left")
    prices, native = _series_frame(price_raw, {"price": price_raw.get("price", [])}, grid)
    raw_columns = {item["name"]: item["data"] for item in power_raw.get("production_types", [])
                   if item["name"] == "Load" or item["name"] in OFFER_PRICES}
    power, _ = _series_frame(power_raw, raw_columns, grid)
    if "price" not in prices or "Load" not in power:
        raise ValueError("The Swiss archive contains no usable price or load series")
    generation = power.columns.difference(["Load"])
    power[generation] = power[generation].clip(lower=0)
    return _complete_hourly(prices).price, _complete_hourly(power), native


def acquire_swiss_price_data(data, start, end):
    first, stop = map(_quarter_hour, (start, end))
    if first >= stop or any(stamp != stamp.floor("h") for stamp in (first, stop)):
        raise ValueError("Expected ordered UTC hour boundaries for the Swiss archive")
    start, end = (stamp.strftime("%Y-%m-%dT%H:%MZ") for stamp in (first, stop))
    archive = market_folder(data, start, end)
    price_path, power_path = archive / "price" / "CH.json", archive / "public_power" / "CH.json"
    parameters = {"start": start, "end": end}
    sources = (
        Download(price_path, f"{MARKET_URL}/price", {**parameters, "bzn": "CH"}),
        Download(power_path, f"{MARKET_URL}/public_power", {**parameters, "country": "ch"}),
    )
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        receipts = list(pool.map(download, sources))
    coverage = {
        "archive": str(archive), "requested_hours": int((stop - first) / pd.Timedelta(hours=1)),
        "sources": receipts,
    }
    if any(receipt["status"] != "available" for receipt in receipts):
        return {**coverage, "status": "unavailable"}
    try:
        prices, power, native = _hourly_inputs(price_path, power_path, first, stop)
    except (OSError, ValueError) as error:
        return {**coverage, "status": "invalid", "detail": str(error)}
    dispatchable = set(power.columns) - AS_OBSERVED - {"Load"}
    variable = AS_OBSERVED.intersection(power.columns)
    power_hours = {column: int(count) for column, count in power.count().items()}
    usable_power = power_hours["Load"] and any(power_hours[column] for column in variable) and any(
        power_hours[column] for column in dispatchable
    )
    complete_price = bool(prices.notna().all())
    return {
        **coverage, "status": "available" if complete_price and usable_power else "incomplete",
        "observed_price_hours": int(prices.count()), "observed_price_native_minutes": native,
        "observed_power_hours_by_series": power_hours,
    }


def run_swiss_price_forecast(archive, output, train_start, holdout_start, holdout_end, *, train_end=None):
    first, fit_end, split, end = map(_quarter_hour, (train_start, train_end or holdout_start, holdout_start, holdout_end))
    if not first < fit_end <= split < end or any(stamp != stamp.floor("h") for stamp in (first, fit_end, split, end)):
        raise ValueError("Expected ordered UTC hour boundaries for training and holdout")
    archive = Path(archive)
    price_path, power_path = archive / "price" / "CH.json", archive / "public_power" / "CH.json"
    prices, power, native = _hourly_inputs(price_path, power_path, first - pd.Timedelta(days=8), end)
    targets = pd.date_range(first, end, freq="h", inclusive="left", name="utc_start")
    rows = _features(prices, power, targets)
    train = rows.loc[rows.index < fit_end].dropna()
    requested = rows.loc[rows.index >= split]
    absent = int(requested.observed_eur_per_mwh.isna().sum())
    if absent:
        raise ValueError(f"Incomplete Swiss holdout: {absent} of {len(requested)} hours lack an observed price")
    test = requested.dropna().copy()
    if test.empty:
        raise ValueError("No Swiss holdout hours had all the pre-auction inputs needed for a matched comparison")
    if len(train) <= len(PRICE_FEATURES + FUNDAMENTAL_FEATURES):
        raise ValueError("The fixed-fit comparison needs more complete training hours than model inputs")

    test["price_only_ridge_eur_per_mwh"] = _ridge_correction(train, test, PRICE_FEATURES)
    test["fundamentals_ridge_eur_per_mwh"] = _ridge_correction(train, test, PRICE_FEATURES + FUNDAMENTAL_FEATURES)
    scores = {}
    for model in ("previous_week", "previous_day", "price_only_ridge", "fundamentals_ridge"):
        error = test[f"{model}_eur_per_mwh"] - test.observed_eur_per_mwh
        scores[model] = {"mae_eur_per_mwh": float(error.abs().mean()), "rmse_eur_per_mwh": float(np.sqrt(error.pow(2).mean()))}
    summary = {
        "train_start": first.isoformat(), "train_end_exclusive": fit_end.isoformat(),
        "holdout_start": split.isoformat(), "holdout_end_exclusive": end.isoformat(),
        "train_hours": len(train), "holdout_requested_hours": len(requested), "holdout_hours": len(test),
        "holdout_hours_missing_inputs": len(requested) - len(test), "observed_price_native_minutes": native,
        "ridge_strength": RIDGE_STRENGTH, "scores": scores,
        "source_sha256": {"price/CH.json": hashlib.sha256(price_path.read_bytes()).hexdigest(),
                          "public_power/CH.json": hashlib.sha256(power_path.read_bytes()).hexdigest()},
    }
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    test.to_csv(output / "swiss_price_forecast.csv")
    (output / "swiss_price_forecast.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
