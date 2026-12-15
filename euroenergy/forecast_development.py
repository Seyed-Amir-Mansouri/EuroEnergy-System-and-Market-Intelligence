"""DE-LU statistical development comparison using recorded archive times."""

import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from euroenergy.clearing import Market
from euroenergy.day_ahead import AVAILABLE, DELIVERY
from euroenergy.entsoe_import import DATA_ITEMS, SOURCE_EVOLUTION, SOURCE_UPDATE, _normalize_file
from euroenergy.entsoe_outages import FEATURES as OUTAGE_FEATURES, reconstruct_outages
from euroenergy.entsoe_schedule import EIC
from euroenergy.forecast_benchmark import (
    ACTUAL, AS_OF, KEY, MODELS, MODEL_FEATURES, PERSISTENCE, STRUCTURAL, _archived_features, _as_of_price,
    _calendar_features, _fit_hybrid, _fit_prices, _price_snapshot, _read_csv, _read_evaluation_prices, _score,
)
from euroenergy.replay import _quarter_hour


AREA = "DE-LU"
MARKET_ZONE = ZoneInfo("Europe/Berlin")
FIT_START = pd.Timestamp("2025-12-31T23:00Z")
MERIT_CALIBRATION_END = pd.Timestamp("2026-03-07T23:00Z")
DEVELOPMENT_START = pd.Timestamp("2026-03-15T23:00Z")
DEVELOPMENT_END = pd.Timestamp("2026-04-12T22:00Z")


def _day_before(delivery, hour):
    local_days = delivery.dt.tz_convert(MARKET_ZONE).dt.tz_localize(None).dt.normalize()
    local_clock = local_days - pd.Timedelta(days=1) + pd.Timedelta(hours=hour)
    return local_clock.dt.tz_localize(MARKET_ZONE).dt.tz_convert("UTC")


def _read_revisions(archive_root, kind, timestamp, first_delivery, *, price_sequence=None):
    item, _, value = DATA_ITEMS[kind]
    month_start = first_delivery.floor("d").replace(day=1)
    months = pd.date_range(month_start, DEVELOPMENT_END, freq="MS")
    tables, inputs = [], []
    for month in months:
        path = archive_root / kind / f"{month:%Y_%m}_{item}.zip"
        raw = path.read_bytes()
        rows = _normalize_file(path, raw, kind, EIC[AREA], delivery_end=DEVELOPMENT_END, price_sequence=price_sequence)
        tables.append(rows[[DELIVERY, timestamp, value]].rename(columns={timestamp: AVAILABLE}))
        inputs.append({"path": str(path), "sha256": hashlib.sha256(raw).hexdigest()})
    revisions = pd.concat(tables, ignore_index=True)
    revisions = revisions.loc[revisions[DELIVERY].ge(first_delivery)].drop_duplicates()
    revisions["area"] = pd.Series(AREA, index=revisions.index, dtype="string")
    ambiguous = revisions.duplicated([*KEY, AVAILABLE], keep=False)
    diagnostics = {"inputs": inputs, "removed_conflicting_rows": int(ambiguous.sum())}
    return revisions.loc[~ambiguous], diagnostics


def _walk_forward(forecasts, prices, matched, extra_features=()):
    predictions, fits = [], []
    for cutoff, target in matched.groupby(AS_OF, sort=True):
        eligible = forecasts.loc[forecasts[AS_OF].lt(cutoff) & forecasts[DELIVERY].lt(target[DELIVERY].min())]
        training = eligible.merge(_price_snapshot(prices, cutoff), on=KEY).dropna(subset=[*MODEL_FEATURES, *extra_features, ACTUAL])
        target = target.copy()
        _fit_prices(training, target, list(MODEL_FEATURES), include_hybrid=False)
        models = ["ridge", "gradient_boosting"]
        predicted = target[models].add_suffix("_walk_forward")
        if extra_features:
            _fit_prices(training, target, [*MODEL_FEATURES, *extra_features], include_hybrid=False)
            predicted = predicted.join(target[models].add_suffix("_with_features_walk_forward"))
        predictions.append(predicted)
        fits.append({
            "as_of_utc": cutoff.isoformat(),
            "training_intervals": len(training),
            "latest_training_delivery_utc": training[DELIVERY].max().isoformat(),
            "scored_intervals": len(target),
        })
    return pd.concat(predictions), fits


def _merit_order_inputs(fit, prices, end):
    cutoff = fit.loc[fit[DELIVERY].ge(end), AS_OF].min()
    eligible = fit.loc[fit[DELIVERY].lt(end) & fit[AS_OF].lt(cutoff)]
    return eligible.merge(_price_snapshot(prices, cutoff), on=KEY).dropna(subset=["demand_mw", ACTUAL]), cutoff


def _estimate_offers(training):
    from sklearn.isotonic import IsotonicRegression

    # Six-hour clock bands allow the aggregate curve to reflect recurring supply patterns.
    bands = training[DELIVERY].dt.tz_convert(MARKET_ZONE).dt.hour // 6
    estimates = []
    for band in range(4):
        sample = training.loc[bands.eq(band)]
        if len(sample) < 24 or sample.demand_mw.nunique() < 2:
            raise ValueError(f"The merit-order development case needs 24 eligible observations in local band {band}")
        demand = sample.demand_mw.to_numpy()
        isotonic = IsotonicRegression(out_of_bounds="clip").fit(demand, sample[ACTUAL])
        limits = np.r_[0.0, np.unique(np.quantile(demand, np.linspace(0, 1, 13))), 2 * demand.max()]
        widths = np.diff(limits)
        midpoints = (limits[:-1] + limits[1:]) / 2
        estimates.append(pd.DataFrame({"local_six_hour_band": band, "bid": np.arange(len(widths)), "area": AREA,
                                       "available_mw": widths, "price": isotonic.predict(midpoints)}))
    return pd.concat(estimates, ignore_index=True)


def _clear_merit_order(rows, offers):
    bands = rows[DELIVERY].dt.tz_convert(MARKET_ZONE).dt.hour // 6
    prices = pd.Series(index=rows.index, dtype=float)
    empty = pd.DataFrame(columns=["origin", "destination"])
    for band, bids in offers.groupby("local_six_hour_band"):
        market = Market([AREA], bids.set_index("bid"), empty)
        capacity = bids.available_mw.to_numpy()
        for index, demand in rows.loc[bands.eq(band), "demand_mw"].items():
            if not 0 < demand < capacity.sum():
                raise ValueError("Demand must lie inside the frozen proxy supply curve")
            cleared = market.clear([demand], capacity, [], [])
            prices[index] = cleared.areas.at[AREA, "simulated_price_eur_per_mwh"]
    return prices


def _compare_merit_order(fit, prices, training, matched, calibration_end=MERIT_CALIBRATION_END):
    observed, cutoff = _merit_order_inputs(fit, prices, calibration_end)
    bids = _estimate_offers(observed)
    residual_training = training.loc[training[DELIVERY].ge(calibration_end)
                                     & training[AS_OF].ge(cutoff)].copy()
    if len(residual_training) < 96:
        raise ValueError("The merit-order hybrid needs 96 earlier residual training intervals")
    residual_training[STRUCTURAL] = _clear_merit_order(residual_training, bids)
    target = matched.assign(**{STRUCTURAL: _clear_merit_order(matched, bids)})
    _fit_hybrid(residual_training, target, list(MODEL_FEATURES))
    matched["merit_order_proxy"] = target[STRUCTURAL]
    matched["merit_order_hybrid"] = target.hybrid
    gain = matched.ridge.sub(matched[ACTUAL]).abs() - target.hybrid.sub(matched[ACTUAL]).abs()
    days = matched[DELIVERY].dt.tz_convert(MARKET_ZONE).dt.date
    daily = gain.groupby(days).agg(["sum", "size"])
    omitted = (gain.sum() - daily["sum"]) / (len(gain) - daily["size"]).replace(0, np.nan)
    return bids.assign(calibrated_as_of_utc=cutoff), {
        "basis": "Monotone zonal offer blocks inferred from earlier recorded demand and price pairs",
        "calibration_delivery_end_exclusive_utc": calibration_end.isoformat(),
        "calibration_labels_available_as_of_utc": cutoff.isoformat(),
        "calibration_intervals": len(observed), "hybrid_training_intervals": len(residual_training),
        "hybrid_vs_ridge": {
            "mae_gain_eur_per_mwh": float(gain.mean()),
            "delivery_days": len(daily), "days_with_lower_hybrid_mae": int(daily["sum"].gt(0).sum()),
            "mae_gain_leave_one_day_out_min": float(omitted.min()) if len(daily) > 1 else None,
            "mae_gain_leave_one_day_out_max": float(omitted.max()) if len(daily) > 1 else None,
        },
    }


def run_de_lu_development(archive_root, evaluation_prices, output, *, include_outages=False, walk_forward=False,
                          include_merit_order=False, feature_archive=None, price_sequence=None, price_revisions=None,
                          merit_calibration_end=None, revision_months=()):
    """Compare models on development dates under the recorded timestamp assumptions."""
    archive_root, output = map(Path, (archive_root, output))
    if len(revision_months) and not include_outages:
        raise ValueError("Extra notice archives require --include-outages")
    if price_sequence is not None and price_sequence < 1:
        raise ValueError("Select a positive auction sequence")
    calibration_end = MERIT_CALIBRATION_END
    if merit_calibration_end is not None:
        calibration_end = _quarter_hour(merit_calibration_end)
        if not include_merit_order or not FIT_START < calibration_end < DEVELOPMENT_START:
            raise ValueError("Choose a merit-order calibration split strictly inside the initial fitting period")
    if price_revisions is None:
        prices, price_sources = _read_revisions(
            archive_root, "prices", SOURCE_UPDATE, FIT_START - pd.Timedelta(days=7), price_sequence=price_sequence,
        )
        price_basis = "recorded UpdateTime(UTC)"
        if price_sequence is not None:
            price_sources["price_sequence"] = price_sequence
    else:
        if price_sequence is not None:
            raise ValueError("Select the auction sequence when preparing the normalized price revisions")
        price_path = Path(price_revisions)
        prices = _read_csv(price_path, [DELIVERY, AVAILABLE], [ACTUAL])
        if (not prices.area.eq(AREA).all() or prices[DELIVERY].ge(DEVELOPMENT_END).any()
                or prices[AVAILABLE].ge(DEVELOPMENT_END).any() or prices.duplicated([*KEY, AVAILABLE]).any()):
            raise ValueError("Supply unique DE-LU price revisions and availability times from before the holdout")
        price_sources = {"inputs": [{"path": str(price_path), "sha256": hashlib.sha256(price_path.read_bytes()).hexdigest()}]}
        price_basis = "declared availability in the normalized revision archive"
    pre_gate_prices = prices[AVAILABLE].lt(_day_before(prices[DELIVERY], 12))
    price_sources["removed_pre_gate_rows"] = int(pre_gate_prices.sum())
    prices = prices.loc[~pre_gate_prices]
    load, load_sources = _read_revisions(archive_root, "load-history", SOURCE_EVOLUTION, FIT_START)
    deliveries = pd.date_range(FIT_START, DEVELOPMENT_END, freq="15min", inclusive="left")
    forecasts = pd.DataFrame({"area": pd.Series(AREA, index=range(len(deliveries)), dtype="string"),
                              DELIVERY: deliveries})
    forecasts[AS_OF] = _day_before(forecasts[DELIVERY], 11)
    _calendar_features(forecasts, MARKET_ZONE)
    for name, days in zip(PERSISTENCE, (1, 7)):
        forecasts = _as_of_price(forecasts, prices, name, pd.Timedelta(days=days),
                                 recorded_at=f"{name}_recorded_at_utc")
    forecasts = _as_of_price(forecasts, load.rename(columns={"demand_mw": ACTUAL}), "demand_mw", pd.Timedelta(0),
                             recorded_at="demand_recorded_at_utc")
    if include_outages:
        outage_features, outage_snapshots, outage_inputs = reconstruct_outages(
            archive_root, forecasts[[DELIVERY, AS_OF]], AREA, revision_months=revision_months,
        )
        forecasts = forecasts.merge(outage_features, on=[DELIVERY, AS_OF], validate="one_to_one")
    extra_features = []
    if feature_archive is not None:
        reserved = set(forecasts.columns) | {ACTUAL, *MODELS, *OUTAGE_FEATURES}
        forecasts, extra_features = _archived_features(feature_archive, forecasts, reserved)

    fit = forecasts.loc[forecasts[DELIVERY].lt(DEVELOPMENT_START)]
    development = forecasts.loc[forecasts[DELIVERY].ge(DEVELOPMENT_START)]
    fit_cutoff = development[AS_OF].min()
    fit = fit.loc[fit[AS_OF].lt(fit_cutoff)]
    training = fit.merge(_price_snapshot(prices, fit_cutoff), on=KEY)
    outcomes = _read_evaluation_prices(evaluation_prices, delivery_window=(DEVELOPMENT_START, DEVELOPMENT_END))
    required = [*MODEL_FEATURES, *extra_features, ACTUAL]
    matched = development.merge(outcomes, on=KEY).dropna(subset=required)
    training = training.dropna(subset=required)
    if len(training) < 96 or matched.empty:
        raise ValueError(f"Development requires 96 matched training rows and a scored period. "
                         f"Found {len(training)} training and {len(matched)} development rows")
    _fit_prices(training, matched, list(MODEL_FEATURES), include_hybrid=False)
    models = (*PERSISTENCE, "ridge", "gradient_boosting")
    if extra_features:
        extended = matched.copy()
        _fit_prices(training, extended, [*MODEL_FEATURES, *extra_features], include_hybrid=False)
        for name in ("ridge", "gradient_boosting"):
            matched[f"{name}_with_features"] = extended[name]
        models += ("ridge_with_features", "gradient_boosting_with_features")
    if include_outages:
        extended = matched.copy()
        _fit_prices(training, extended, [*MODEL_FEATURES, *OUTAGE_FEATURES], include_hybrid=False)
        for name in ("ridge", "gradient_boosting"):
            matched[f"{name}_with_outages"] = extended[name]
        models += ("ridge_with_outages", "gradient_boosting_with_outages")
    if walk_forward:
        rolling, fits = _walk_forward(forecasts, prices, matched, extra_features)
        matched = matched.join(rolling, validate="one_to_one")
        models += tuple(rolling.columns)
    if include_merit_order:
        bids, merit_order = _compare_merit_order(fit, prices, training, matched, calibration_end)
        models += ("merit_order_proxy", "merit_order_hybrid")
    report = {
        "study": "de_lu_statistical_development",
        "area": AREA,
        "training_start_utc": FIT_START.isoformat(),
        "development_start_utc": DEVELOPMENT_START.isoformat(),
        "development_end_exclusive_utc": DEVELOPMENT_END.isoformat(),
        "market_timezone": MARKET_ZONE.key,
        "planned_cutoff_local": "11:00 on the previous day",
        "assumed_gate_closure_local": "12:00 on the previous day",
        "training_labels_available_as_of_utc": fit_cutoff.isoformat(),
        "training_expected_intervals": len(fit),
        "training_intervals": len(training),
        "development_expected_intervals": len(development),
        "development_intervals": len(matched),
        "holdout_scored": False,
        "availability_basis": {
            "prices": price_basis,
            "demand": "recorded EvolutionDateTime(UTC)",
            "publication_semantics_verified": False,
            "auction_gate_exceptions_verified": False,
        },
        "metrics": {name: _score(matched, name, 200.0, MARKET_ZONE) for name in models},
        "source_archives": {"prices": price_sources, "load": load_sources},
        "evaluation_source_sha256": hashlib.sha256(Path(evaluation_prices).read_bytes()).hexdigest(),
    }
    if walk_forward:
        report["walk_forward_fits"] = fits
    if extra_features:
        archived = Path(feature_archive)
        report["additional_features"] = {"names": extra_features, "source": str(archived),
                                         "sha256": hashlib.sha256(archived.read_bytes()).hexdigest()}
    output.mkdir(parents=True, exist_ok=True)
    if include_merit_order:
        bids.to_csv(output / "merit_order_offers.csv", index=False)
        report["merit_order_proxy"] = merit_order
    recorded_times = ["previous_day_recorded_at_utc", "previous_week_recorded_at_utc", "demand_recorded_at_utc"]
    columns = [*KEY, AS_OF, ACTUAL, "demand_mw", *models, *recorded_times, *extra_features]
    if include_outages:
        columns.extend(OUTAGE_FEATURES)
        report["generation_outages"] = {
            "publication_field": "VersionPublicationTimestamp(UTC)",
            "features": list(OUTAGE_FEATURES),
            "snapshot_segments": len(outage_snapshots),
            "distinct_units": int(outage_snapshots.asset_code.nunique()),
            "inputs": outage_inputs,
        }
        outage_snapshots.to_csv(output / "generation_outage_snapshots.csv", index=False)
    matched.to_csv(output / "development_comparison.csv", columns=columns, index=False)
    (output / "development_metrics.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report
