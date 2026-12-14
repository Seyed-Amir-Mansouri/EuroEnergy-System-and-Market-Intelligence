"""Chronological price backtesting with revision-aware persistence and training labels."""

import hashlib
import json
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np
import pandas as pd

from euroenergy import de_lu_release
from euroenergy.day_ahead import AVAILABLE, DELIVERY, _utc
from euroenergy.replay import _quarter_hour


KEY = ["area", DELIVERY]
ACTUAL = "observed_price_eur_per_mwh"
STRUCTURAL = "forecast_price_eur_per_mwh"
AS_OF = "as_of_utc"
GATE = "auction_close_utc"
MODEL_FEATURES = ("previous_day", "previous_week", "hour_sin", "hour_cos", "weekend", "demand_mw")
MODELS = (STRUCTURAL, "ridge", "gradient_boosting", "hybrid")
PERSISTENCE = ("previous_day", "previous_week")
WEATHER_PERSISTENCE = "weather_adjusted_persistence"
BOOSTED_WEATHER_RESIDUAL = "boosted_weather_residual"
WEATHER_PRICE_BLEND = "weather_price_blend"
WEATHER_ANALOG_BLEND = "weather_analog_price_blend"
WEATHER_ANALOG = "weather_analog_price"
ANALOG_LOOKBACK_DAYS = 28
ANALOG_NEIGHBORS = 3
MINIMUM_TRAINING_QUARTERS = 96


def _read_csv(path, time_columns, number_columns, *, delivery_window=None):
    string_fields = (*time_columns, "area")
    if delivery_window is not None:
        string_fields += tuple(number_columns)
    rows = pd.read_csv(path, dtype=dict.fromkeys(string_fields, "string"))
    for column in time_columns:
        rows[column] = _utc(rows[column], f"{Path(path).name} {column}")
    if delivery_window is not None:
        start, stop = delivery_window
        rows = rows.loc[rows[DELIVERY].ge(start) & rows[DELIVERY].lt(stop)].copy()
    if rows.area.isna().any() or not rows[DELIVERY].eq(rows[DELIVERY].dt.floor("15min")).all():
        raise ValueError(f"{Path(path).name} requires area IDs and quarter-hour delivery timestamps")
    rows[number_columns] = rows[number_columns].apply(pd.to_numeric)
    if not np.isfinite(rows[number_columns].to_numpy(dtype=float)).all():
        raise ValueError(f"{Path(path).name} contains non-finite numeric inputs")
    return rows


def _require_quarter_hour_prices(rows):
    if "native_minutes" in rows and not pd.to_numeric(rows.native_minutes, errors="coerce").eq(15).all():
        raise ValueError("Quarter-hour evaluation requires native 15-minute observed prices")


def _read_evaluation_prices(path, *, delivery_window=None, areas=None):
    rows = _read_csv(path, [DELIVERY], [ACTUAL], delivery_window=delivery_window)
    if areas is not None:
        rows = rows.loc[rows.area.isin(areas)]
    _require_quarter_hour_prices(rows)
    if rows.duplicated(KEY).any():
        raise ValueError("Evaluation prices must have one observation per area and delivery interval")
    return rows[KEY + [ACTUAL]]


def _as_of_price(keys, revisions, field, lag, *, recorded_at=None):
    lookup = keys[KEY + [AS_OF]].assign(_row=np.arange(len(keys))).copy()
    lookup[DELIVERY] -= lag
    available = revisions[KEY + [AVAILABLE, ACTUAL]].sort_values(AVAILABLE)
    joined = pd.merge_asof(
        lookup.sort_values(AS_OF), available, left_on=AS_OF, right_on=AVAILABLE, by=KEY, direction="backward",
    ).sort_values("_row")
    columns = {field: joined[ACTUAL].to_numpy()}
    if recorded_at is not None:
        columns[recorded_at] = joined[AVAILABLE].array
    return keys.assign(**columns)


def _archived_features(path, forecasts, reserved):
    rows = _read_csv(path, [DELIVERY, AVAILABLE, "published_at_utc"], ["value", "native_minutes"])
    labels = rows.feature.astype("string")
    names = sorted(labels.dropna().unique())
    if (not names or not labels.str.fullmatch(r"[A-Za-z][A-Za-z0-9_]*").fillna(False).all()
            or set(names) & reserved or rows.duplicated([*KEY, "feature", AVAILABLE]).any()):
        raise ValueError("Archived features need distinct names and unique area, interval, and availability keys")
    if (rows.published_at_utc.gt(rows[AVAILABLE]).any() or rows.native_minutes.le(0).any()
            or rows.native_minutes.mod(1).ne(0).any()
            or any(not rows[part].astype("string").str.strip().fillna("").ne("").all()
                   for part in ("source_ref", "revision_id"))):
        raise ValueError("Archived features require valid publication, resolution, source, and revision metadata")
    for name in names:
        revisions = rows.loc[labels.eq(name), [*KEY, AVAILABLE, "value"]].rename(columns={"value": ACTUAL})
        forecasts = _as_of_price(forecasts, revisions, name, pd.Timedelta(0))
    return forecasts, names


def _score(rows, forecast, spike, market_zone):
    actual, predicted = rows[ACTUAL], rows[forecast]
    absolute = predicted.sub(actual).abs()
    negative, marked = actual.lt(0), predicted.lt(0)
    extreme = actual.abs().ge(spike)
    days = rows[DELIVERY].dt.tz_convert(market_zone).dt.tz_localize(None).dt.normalize()
    daily = rows.groupby(days)[[ACTUAL, forecast]]
    spread = daily.max() - daily.min()
    starts = spread.index.tz_localize(market_zone, ambiguous=True, nonexistent="shift_forward")
    ends = (spread.index + pd.Timedelta(days=1)).tz_localize(market_zone, ambiguous=True, nonexistent="shift_forward")
    spread = spread.loc[daily.size().eq((ends - starts) / pd.Timedelta(minutes=15))]
    return {
        "intervals": len(rows),
        "mae_eur_per_mwh": float(absolute.mean()),
        "rmse_eur_per_mwh": float(np.sqrt(np.mean(absolute**2))),
        "negative_intervals": int(negative.sum()),
        "negative_hits": int((negative & marked).sum()),
        "negative_false_alarms": int((~negative & marked).sum()),
        "spike_intervals": int(extreme.sum()),
        "spike_mae_eur_per_mwh": float(absolute[extreme].mean()) if extreme.any() else None,
        "daily_spread_days": len(spread),
        "daily_spread_mae_eur_per_mwh": float(spread[ACTUAL].sub(spread[forecast]).abs().mean()) if len(spread) else None,
    }


def _border_scores(predictions, path, candidates):
    borders = pd.read_csv(path, usecols=["origin", "destination"], dtype="string")
    if borders.isna().any().any() or borders.duplicated().any() or borders.origin.eq(borders.destination).any():
        raise ValueError("Spread evaluation needs distinct, identified endpoints")
    columns = [ACTUAL, *candidates]
    estimates = predictions.set_index(KEY)
    scores = []
    for origin, destination in borders.itertuples(index=False, name=None):
        if origin not in estimates.index.get_level_values("area") or destination not in estimates.index.get_level_values("area"):
            scores.append({"origin": origin, "destination": destination, "matched_intervals": 0})
            continue
        left, right = estimates.loc[origin], estimates.loc[destination]
        same_time = left.index.intersection(right.index)
        same_cutoff = left.loc[same_time, AS_OF].eq(right.loc[same_time, AS_OF])
        periods = same_time[same_cutoff.to_numpy()]
        spreads = left.loc[periods, columns] - right.loc[periods, columns]
        scores.append({
            "origin": origin, "destination": destination, "matched_intervals": len(spreads),
            "mae_eur_per_mwh": {model: float(spreads[model].sub(spreads[ACTUAL]).abs().mean()) for model in candidates}
            if len(spreads) else {},
        })
    return scores


def _calendar_features(forecasts, market_zone):
    local = forecasts[DELIVERY].dt.tz_convert(market_zone)
    angle = 2 * np.pi * (local.dt.hour * 60 + local.dt.minute) / (24 * 60)
    forecasts["hour_sin"], forecasts["hour_cos"] = np.sin(angle), np.cos(angle)
    forecasts["weekend"] = local.dt.dayofweek.ge(5).astype(float)


def _weather_analog_prices(forecast, revisions, weather, market_zone, scale_end, holidays):
    analog = pd.Series(np.nan, index=forecast.index, dtype=float)
    for _, market in forecast.groupby("area", sort=False):
        scale_cutoff = market.loc[market[DELIVERY].ge(scale_end), AS_OF].min()
        fit = market.loc[market[DELIVERY].lt(scale_end) & market[AS_OF].lt(scale_cutoff), list(weather)]
        spread = fit.quantile(.75) - fit.quantile(.25)
        spread = spread.loc[np.isfinite(spread) & spread.gt(0)]
        if spread.empty:
            continue
        fields = spread.index
        local = market[DELIVERY].dt.tz_convert(market_zone).dt.tz_localize(None)
        non_working = local.dt.dayofweek.ge(5) | local.dt.date.isin(holidays)
        history = market.set_index(DELIVERY)[[AS_OF, *fields]].assign(non_working=non_working.to_numpy())
        candidates = []
        for days in range(1, ANALOG_LOOKBACK_DAYS + 1):
            preceding = (local - pd.Timedelta(days=days)).dt.tz_localize(
                market_zone, ambiguous="NaT", nonexistent="NaT",
            ).dt.tz_convert("UTC")
            past = history.reindex(preceding).set_axis(market.index)
            gap = market[fields].sub(past[fields]).div(spread).abs().sum(axis=1, min_count=len(fields))
            eligible = preceding.lt(market[DELIVERY]) & past[AS_OF].lt(market[AS_OF])
            eligible &= past.non_working.eq(non_working) & np.isfinite(gap)
            if not eligible.any():
                continue
            lookup = market.loc[eligible, KEY + [AS_OF]].assign(**{DELIVERY: preceding.loc[eligible]})
            priced = _as_of_price(lookup, revisions, WEATHER_ANALOG, pd.Timedelta(0))
            candidates.append(priced[[WEATHER_ANALOG]].assign(row=priced.index, distance=gap.loc[eligible], age=days))
        if candidates:
            neighbors = pd.concat(candidates).dropna(subset=[WEATHER_ANALOG]).sort_values(["row", "distance", "age"])
            closest = neighbors.groupby("row", sort=False).head(ANALOG_NEIGHBORS)
            prices = closest.groupby("row")[WEATHER_ANALOG].agg(["median", "count"])
            analog.loc[prices.index] = prices["median"].where(prices["count"].eq(ANALOG_NEIGHBORS))
    return analog


def _persistence_weather_changes(forecast, weather_features):
    drivers = ["demand_mw", "weekend", *weather_features]
    changes = [f"_persistence_change_{feature}" for feature in drivers]
    if set(changes) & set(forecast.columns):
        raise ValueError("Forecast inputs overlap internal weather-adjusted persistence columns")
    previous_keys = pd.MultiIndex.from_arrays([forecast.area, forecast[DELIVERY] - pd.Timedelta(days=1)])
    previous = forecast.set_index(KEY)[[AS_OF, *drivers]].reindex(previous_keys).set_axis(forecast.index)
    eligible = previous[AS_OF].le(forecast[AS_OF])
    differences = forecast[drivers].sub(previous[drivers]).where(eligible, np.nan, axis=0)
    forecast[changes] = differences.to_numpy()
    return changes


def _fit_weather_adjusted_persistence(learn, target, changes):
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    prediction = target["previous_day"].to_numpy(copy=True, dtype=float)
    corrected = np.zeros(len(target), dtype=bool)
    diagnostics = {}
    for label, inputs in (("with_load", changes), ("weather_only", changes[1:])):
        fitting = learn.dropna(subset=[*inputs, "previous_day", ACTUAL])
        eligible = ~corrected & target[inputs].notna().all(axis=1).to_numpy()
        if len(fitting) < MINIMUM_TRAINING_QUARTERS:
            eligible[:] = False
        if eligible.any():
            model = make_pipeline(StandardScaler(with_mean=False), Ridge(alpha=10.0, fit_intercept=False))
            model.fit(fitting[inputs], fitting[ACTUAL] - fitting["previous_day"])
            prediction[eligible] += model.predict(target.loc[eligible, inputs])
            corrected |= eligible
        diagnostics[f"training_intervals_{label}"] = len(fitting)
        diagnostics[f"corrected_intervals_{label}"] = int(eligible.sum())
    target[WEATHER_PERSISTENCE] = prediction
    diagnostics["uncorrected_intervals"] = int((~corrected).sum())
    return diagnostics


def _weather_boosting_regressor(loss):
    from sklearn.ensemble import HistGradientBoostingRegressor

    return HistGradientBoostingRegressor(
        loss=loss, max_iter=125, max_leaf_nodes=15, min_samples_leaf=48,
        l2_regularization=1, learning_rate=0.075, early_stopping=False, random_state=0,
    )


def _fit_boosted_weather_residual(learn, target, weather, changes):
    required = ["previous_day", *weather]
    fields = ["previous_day", *MODEL_FEATURES[2:], *weather, *changes]
    fitting = learn.dropna(subset=[*required, ACTUAL])
    eligible = target[required].notna().all(axis=1)
    if len(fitting) < MINIMUM_TRAINING_QUARTERS:
        eligible[:] = False
    target[BOOSTED_WEATHER_RESIDUAL] = target["previous_day"]
    if eligible.any():
        model = _weather_boosting_regressor("absolute_error")
        model.fit(fitting[fields], fitting[ACTUAL] - fitting["previous_day"])
        target.loc[eligible, BOOSTED_WEATHER_RESIDUAL] += model.predict(target.loc[eligible, fields])
    return {"training_intervals": len(fitting), "corrected_intervals": int(eligible.sum()),
            "uncorrected_intervals": int((~eligible).sum())}


def _fit_weather_price_blend(learn, target, weather, changes, *, analog=False):
    required = ["previous_day", *weather]
    fields = ["previous_day", *MODEL_FEATURES[2:], *weather, *changes]
    output = WEATHER_ANALOG_BLEND if analog else WEATHER_PRICE_BLEND
    if analog:
        fields.append(WEATHER_ANALOG)
    fitting = learn.dropna(subset=[*required, ACTUAL])
    eligible = target[required].notna().all(axis=1) & target[WEATHER_PERSISTENCE].notna()
    target[output] = target[WEATHER_PERSISTENCE]
    if len(fitting) < MINIMUM_TRAINING_QUARTERS:
        eligible[:] = False
    if eligible.any():
        model = _weather_boosting_regressor("squared_error")
        model.fit(fitting[fields], fitting[ACTUAL])
        target.loc[eligible, output] = (
            target.loc[eligible, WEATHER_PERSISTENCE] + model.predict(target.loc[eligible, fields])
        ) / 2
    report = {"training_intervals": len(fitting), "blended_intervals": int(eligible.sum()),
              "fallback_intervals": int((~eligible).sum())}
    if analog:
        report["training_analog_intervals"] = int(fitting[WEATHER_ANALOG].notna().sum())
        report["forecast_analog_intervals"] = int(target.loc[eligible, WEATHER_ANALOG].notna().sum())
    return report


def _fit_prices(learn, target, features, *, include_hybrid=True):
    try:
        from sklearn.ensemble import HistGradientBoostingRegressor
        from sklearn.linear_model import Ridge
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
    except ImportError:
        raise ValueError('Install the forecasting benchmark dependencies with pip install -e ".[benchmark]"') from None
    inputs = learn[features]
    target_inputs = target[features]
    ridge = make_pipeline(StandardScaler(), Ridge(alpha=10.0))
    ridge.fit(inputs, learn[ACTUAL])
    target["ridge"] = ridge.predict(target_inputs)
    boosted = HistGradientBoostingRegressor(max_iter=100, max_leaf_nodes=15, random_state=0, early_stopping=False)
    boosted.fit(inputs, learn[ACTUAL])
    target["gradient_boosting"] = boosted.predict(target_inputs)
    if include_hybrid:
        _fit_hybrid(learn, target, features)


def _fit_hybrid(learn, target, features):
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    inputs = [*features, STRUCTURAL]
    hybrid = make_pipeline(StandardScaler(), Ridge(alpha=10.0))
    hybrid.fit(learn[inputs], learn[ACTUAL] - learn[STRUCTURAL])
    target["hybrid"] = target[STRUCTURAL] + hybrid.predict(target[inputs])


def _price_snapshot(revisions, cutoff=None):
    eligible = revisions if cutoff is None else revisions.loc[revisions[AVAILABLE].le(cutoff)]
    return eligible.sort_values(AVAILABLE).drop_duplicates(KEY, keep="last")[KEY + [ACTUAL]]


def _selection_labels(market, revisions, area, start, end, decision_cutoff):
    tuning = market.loc[market[DELIVERY].ge(start)]
    expected = len(pd.date_range(start, end, freq="15min", inclusive="left"))
    if len(tuning) != expected:
        raise ValueError(f"{area} model selection needs {expected} earlier forecast intervals, found {len(tuning)}")
    training_cutoff = tuning[AS_OF].min()
    fit = market.loc[market[DELIVERY].lt(start) & market[AS_OF].lt(training_cutoff)]
    labels = fit.merge(_price_snapshot(revisions, training_cutoff), on=KEY)
    validation = tuning.merge(_price_snapshot(revisions, decision_cutoff), on=KEY)
    return labels, validation, training_cutoff, expected


def _select_candidate(development, revisions, area, features, start, end, decision_cutoff, *, persistence_changes=(),
                      boosted_weather=(), blended_weather=(), analog_blend=False):
    market = development.loc[development.area.eq(area)]
    labels, validation, training_cutoff, expected = _selection_labels(
        market, revisions, area, start, end, decision_cutoff,
    )
    fit = labels.dropna(subset=[*features, ACTUAL])
    tuning = validation.dropna(subset=[*features, ACTUAL])
    if len(fit) < MINIMUM_TRAINING_QUARTERS or len(tuning) != expected:
        raise ValueError(f"{area} model selection needs at least {MINIMUM_TRAINING_QUARTERS} training intervals and "
                         f"all {expected} matched validation intervals, found {len(fit)} and {len(tuning)}")
    _fit_prices(fit, tuning, features)
    models = MODELS
    report = {
        "area": area, "start_utc": start.isoformat(), "end_exclusive_utc": end.isoformat(),
        "matched_intervals": len(tuning), "training_intervals": len(fit),
        "training_labels_available_as_of_utc": training_cutoff.isoformat(),
        "validation_labels_available_as_of_utc": decision_cutoff.isoformat(),
    }
    if persistence_changes:
        models += (WEATHER_PERSISTENCE,)
        report[WEATHER_PERSISTENCE] = _fit_weather_adjusted_persistence(labels, tuning, persistence_changes)
    if boosted_weather:
        models += (BOOSTED_WEATHER_RESIDUAL,)
        report[BOOSTED_WEATHER_RESIDUAL] = _fit_boosted_weather_residual(labels, tuning, boosted_weather, persistence_changes)
    if blended_weather:
        models += (WEATHER_PRICE_BLEND,)
        report[WEATHER_PRICE_BLEND] = _fit_weather_price_blend(labels, tuning, blended_weather, persistence_changes)
    if analog_blend:
        models += (WEATHER_ANALOG_BLEND,)
        report[WEATHER_ANALOG_BLEND] = _fit_weather_price_blend(labels, tuning, blended_weather, persistence_changes, analog=True)
    mae = {name: float(tuning[name].sub(tuning[ACTUAL]).abs().mean()) for name in (*PERSISTENCE, *models)}
    report["mae_eur_per_mwh"] = mae
    return min(models, key=mae.__getitem__), report


def run_forecast_benchmark(forecast_path, actual_path, output, holdout_start, holdout_end, *,
                           spike=200.0, candidate=None, borders=None, commercial=None, feature_archive=None,
                           training_start=None, required_area=None, min_lead_minutes=0, market_timezone="UTC",
                           selection_start=None, evaluation_path=None, persistence_weather_features=(),
                           boosted_weather_residual=False, weather_price_blend=False, weather_analog_price=False,
                           weather_analog_holidays=(), release_preflight=None):
    start, end = map(_quarter_hour, (holdout_start, holdout_end))
    if end <= start or not np.isfinite(spike) or spike <= 0:
        raise ValueError("Provide a nonempty holdout window and a positive spike threshold")
    first_training = _quarter_hour(training_start) if training_start is not None else None
    if first_training is not None and first_training >= start:
        raise ValueError("The training start must be before the holdout")
    selection = _quarter_hour(selection_start) if selection_start is not None else None
    if selection is not None:
        if candidate is not None or not required_area:
            raise ValueError("Automatic model selection requires a bidding zone and cannot use a declared candidate")
        if selection >= start or (first_training is not None and first_training >= selection):
            raise ValueError("The model selection window must follow the training start and precede the holdout")
    elif candidate is None:
        candidate = STRUCTURAL
    if not isinstance(min_lead_minutes, int) or min_lead_minutes < 0:
        raise ValueError("The minimum forecast lead must be a nonnegative number of minutes")
    try:
        market_zone = ZoneInfo(market_timezone)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError(f"Unknown market time zone: {market_timezone}") from None
    weather_features = tuple(persistence_weather_features)
    models = (*MODELS, WEATHER_PERSISTENCE) if weather_features else MODELS
    if weather_features and (feature_archive is None or len(weather_features) != len(set(weather_features))):
        raise ValueError("Select distinct weather-adjusted persistence features from an archived feature file")
    if boosted_weather_residual and not weather_features:
        raise ValueError("Boosted weather residuals require archived persistence weather features")
    if (weather_price_blend or weather_analog_price) and not weather_features:
        raise ValueError("The weather price blend requires archived persistence weather features")
    if weather_analog_holidays and not weather_analog_price:
        raise ValueError("Weather analog holiday dates require the weather analog price candidate")
    holidays = {date.fromisoformat(value) for value in weather_analog_holidays}
    boosted_weather = weather_features if boosted_weather_residual else ()
    blended_weather = weather_features if weather_price_blend or weather_analog_price else ()
    if boosted_weather:
        models += (BOOSTED_WEATHER_RESIDUAL,)
    if blended_weather:
        models += (WEATHER_PRICE_BLEND,)
    if weather_analog_price:
        models += (WEATHER_ANALOG_BLEND,)
    if candidate is not None and candidate not in models:
        raise ValueError("Select an enabled model as the acceptance candidate before scoring")
    forecast = _read_csv(forecast_path, [DELIVERY, AS_OF, GATE], [STRUCTURAL, "demand_mw"])
    guarded = (de_lu_release.protected(de_lu_release.AREA, start, end)
               and (required_area == de_lu_release.AREA or forecast.area.eq(de_lu_release.AREA).any()))
    if guarded:
        purpose = de_lu_release.require_release(
            release_preflight, forecast_path, actual_path, feature_archive, evaluation_path,
            training=first_training, selection=selection, start=start, end=end,
            area=required_area, lead=min_lead_minutes, zone=market_timezone, weather=weather_features,
            analog=weather_analog_price, boosted=boosted_weather_residual, blend=weather_price_blend,
            holidays=holidays,
        )
    revisions = _read_csv(actual_path, [DELIVERY, AVAILABLE], [ACTUAL])
    if forecast.duplicated(KEY).any() or revisions.duplicated([*KEY, AVAILABLE]).any():
        raise ValueError("Forecast intervals and actual price revisions must have unique identifiers")
    if (not (forecast[AS_OF].lt(forecast[GATE]) & forecast[GATE].lt(forecast[DELIVERY])).all()
            or forecast.demand_mw.lt(0).any()):
        raise ValueError("Require the forecast cutoff before gate closure, before delivery, and nonnegative demand")
    if (forecast[GATE] - forecast[AS_OF]).lt(pd.Timedelta(minutes=min_lead_minutes)).any():
        raise ValueError(f"Forecasts must be available at least {min_lead_minutes} minutes before gate closure")
    dated_revisions = revisions[[*KEY, AVAILABLE]].merge(forecast[[*KEY, GATE]], on=KEY)
    if dated_revisions[AVAILABLE].lt(dated_revisions[GATE]).any():
        raise ValueError("Observed price revisions predate auction closure")
    forecast = forecast.sort_values(KEY, ignore_index=True)
    for name, days in zip(PERSISTENCE, (1, 7)):
        forecast = _as_of_price(forecast, revisions, name, pd.Timedelta(days=days))
    additional = []
    if feature_archive is not None:
        reserved = set(forecast.columns) | {ACTUAL, "commercial", *MODEL_FEATURES, *models}
        if weather_analog_price:
            reserved.add(WEATHER_ANALOG)
        forecast, additional = _archived_features(feature_archive, forecast, reserved)
    _calendar_features(forecast, market_zone)
    features = [*MODEL_FEATURES, *additional]
    persistence_changes = ()
    if weather_features:
        if not set(weather_features) <= set(additional):
            raise ValueError("Every weather-adjusted persistence feature must be present in the feature archive")
        persistence_changes = _persistence_weather_changes(forecast, weather_features)
    if weather_analog_price:
        forecast[WEATHER_ANALOG] = _weather_analog_prices(
            forecast, revisions, weather_features, market_zone, selection or start, holidays,
        )
    holdout = forecast.loc[forecast[DELIVERY].ge(start) & forecast[DELIVERY].lt(end)].copy()
    if holdout.empty:
        raise ValueError("No price forecasts in the requested holdout")
    if required_area is not None and not holdout.area.eq(required_area).any():
        raise ValueError(f"No {required_area} price forecasts in the requested holdout")
    expected = len(pd.date_range(start, end, freq="15min", inclusive="left"))
    if selection is not None:
        target = holdout.loc[holdout.area.eq(required_area)]
        eligible = len(target.dropna(subset=features))
        if eligible != expected:
            raise ValueError(f"{required_area} holdout needs all {expected} forecast intervals "
                             f"with eligible benchmark inputs, found {eligible}")
    fit_cutoff = holdout[AS_OF].min()
    development = forecast.loc[forecast[DELIVERY].lt(start) & forecast[AS_OF].lt(fit_cutoff)]
    if first_training is not None:
        development = development.loc[development[DELIVERY].ge(first_training)]
    selection_metrics = None
    if selection is not None:
        candidate, selection_metrics = _select_candidate(
            development, revisions, required_area, features, selection, start, fit_cutoff,
            persistence_changes=persistence_changes, boosted_weather=boosted_weather, blended_weather=blended_weather,
            analog_blend=weather_analog_price,
        )
    training = development.merge(_price_snapshot(revisions, fit_cutoff), on=KEY)
    if evaluation_path is None:
        target_prices = revisions.loc[revisions[DELIVERY].ge(start) & revisions[DELIVERY].lt(end)
                                      & revisions.area.isin(holdout.area)]
        _require_quarter_hour_prices(target_prices)
        evaluation = _price_snapshot(target_prices)
    else:
        evaluation = _read_evaluation_prices(evaluation_path, delivery_window=(start, end), areas=holdout.area.unique())
    holdout = holdout.merge(evaluation, on=KEY, how="left")
    if commercial is not None:
        vendor = _read_csv(commercial, [DELIVERY, AVAILABLE], [STRUCTURAL]).rename(columns={STRUCTURAL: ACTUAL})
        if vendor.duplicated([*KEY, AVAILABLE]).any():
            raise ValueError("Commercial forecasts must have unique vintages per delivery interval and area")
        holdout = _as_of_price(holdout, vendor, "commercial", pd.Timedelta(0))

    candidates = (*PERSISTENCE, *models)
    report, forecasts = {}, []
    for area, target in holdout.groupby("area", sort=False):
        labels = training.loc[training.area.eq(area)]
        learn = labels.dropna(subset=[*features, ACTUAL])
        matched = target.dropna(subset=[*features, ACTUAL]).copy()
        if len(learn) < MINIMUM_TRAINING_QUARTERS or matched.empty:
            report[area] = {"expected_intervals": expected, "matched_intervals": len(matched), "training_intervals": len(learn),
                            "accepted": False, "reason": "Insufficient matched training or holdout intervals"}
            continue
        _fit_prices(learn, matched, features)
        persistence_diagnostics = None
        if persistence_changes:
            persistence_diagnostics = _fit_weather_adjusted_persistence(labels, matched, persistence_changes)
        boosted_diagnostics = None
        if boosted_weather:
            boosted_diagnostics = _fit_boosted_weather_residual(labels, matched, boosted_weather, persistence_changes)
        blend_diagnostics = None
        if blended_weather:
            blend_diagnostics = _fit_weather_price_blend(labels, matched, blended_weather, persistence_changes)
        analog_diagnostics = None
        if weather_analog_price:
            analog_diagnostics = _fit_weather_price_blend(labels, matched, blended_weather, persistence_changes, analog=True)
        metrics = {name: _score(matched, name, spike, market_zone) for name in candidates}
        best = min(candidates[2:], key=lambda name: metrics[name]["mae_eur_per_mwh"])
        error = metrics[candidate]["mae_eur_per_mwh"]
        report[area] = {
            "expected_intervals": expected, "matched_intervals": len(matched), "training_intervals": len(learn),
            "best_model_on_holdout_for_reporting": best, "metrics": metrics,
            "accepted": len(matched) == expected and error <= 25
                        and all(error < metrics[name]["mae_eur_per_mwh"] for name in candidates[:2]),
        }
        if persistence_diagnostics is not None:
            report[area][WEATHER_PERSISTENCE] = persistence_diagnostics
        if boosted_diagnostics is not None:
            report[area][BOOSTED_WEATHER_RESIDUAL] = boosted_diagnostics
        if blend_diagnostics is not None:
            report[area][WEATHER_PRICE_BLEND] = blend_diagnostics
        optional = []
        if analog_diagnostics is not None:
            report[area][WEATHER_ANALOG_BLEND] = analog_diagnostics
            optional.append(WEATHER_ANALOG)
        if commercial is not None:
            optional.append("commercial")
            shared = matched.dropna(subset=["commercial"])
            report[area]["commercial_comparison"] = {
                name: _score(shared, name, spike, market_zone) for name in (*candidates, "commercial")
            } if len(shared) else {}
        forecasts.append(matched[KEY + [AS_OF, GATE, ACTUAL, *candidates, *optional, *additional]])
    predictions = pd.concat(forecasts, ignore_index=True) if forecasts else pd.DataFrame()
    sources = {"forecast": forecast_path, "actual_revisions": actual_path, "borders": borders,
               "evaluation_prices": evaluation_path,
               "commercial": commercial, "feature_archive": feature_archive}
    if guarded:
        sources["release_preflight"] = release_preflight
        if purpose == "synthetic_rehearsal":
            for scores in report.values():
                scores["synthetic_threshold_check"] = scores["accepted"]
                scores["accepted"] = False
    result = {
        "holdout_start_utc": start.isoformat(), "holdout_end_exclusive_utc": end.isoformat(),
        "training_start_utc": first_training.isoformat() if first_training is not None else None,
        "required_holdout_area": required_area, "minimum_lead_minutes": min_lead_minutes,
        "market_timezone": market_timezone,
        "declared_acceptance_candidate": candidate,
        "pre_holdout_model_selection": selection_metrics,
        "training_labels_available_as_of_utc": fit_cutoff.isoformat(), "persistence_clock": "UTC",
        "additional_forecast_features": additional,
        "absolute_price_spike_threshold_eur_per_mwh": spike, "areas": report,
        "border_spreads": _border_scores(predictions, borders, candidates) if borders is not None and len(predictions) else [],
        "source_sha256": {name: hashlib.sha256(Path(path).read_bytes()).hexdigest()
                          for name, path in sources.items() if path is not None},
    }
    if guarded:
        result["release_purpose"] = purpose
    if weather_features:
        result["persistence_weather_features"] = list(weather_features)
    if weather_analog_price:
        result["weather_analog"] = {
            "lookback_calendar_days": ANALOG_LOOKBACK_DAYS, "neighbors": ANALOG_NEIGHBORS,
            "non_working_dates": sorted(value.isoformat() for value in holidays),
            "weather_scale_delivery_end_exclusive_utc": (selection or start).isoformat(),
        }
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if len(predictions):
        predictions.to_csv(output / "forecast_comparison.csv", index=False)
    (output / "forecast_metrics.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result
