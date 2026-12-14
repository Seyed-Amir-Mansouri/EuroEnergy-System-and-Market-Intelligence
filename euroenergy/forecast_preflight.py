"""Check local forecast archives before running the market backtest."""

import hashlib
import json
from pathlib import Path

import pandas as pd

from euroenergy import de_lu_release
from euroenergy.clearing import Market
from euroenergy.day_ahead import AVAILABLE, DELIVERY, _forecast_curves, _market_structure, _read_auction_calendar
from euroenergy.flow_based import FlowBasedDomain
from euroenergy.forecast_benchmark import (
    ACTUAL, AS_OF, BOOSTED_WEATHER_RESIDUAL, GATE, KEY, MINIMUM_TRAINING_QUARTERS, MODELS, MODEL_FEATURES,
    WEATHER_PERSISTENCE,
    _archived_features, _as_of_price, _read_csv, _read_evaluation_prices, _require_quarter_hour_prices,
    _selection_labels,
)
from euroenergy.replay import _quarter_hour
from euroenergy.sources import _sha256


def _calendar_keys(path, area, start, end, lead, issues, receipts=None):
    frames = []
    try:
        calendar = _read_auction_calendar(path.read_bytes())
    except FileNotFoundError:
        issues.append(f"Missing auction calendar: {path}")
        return pd.DataFrame(columns=[*KEY, AS_OF, GATE])
    except (OSError, ValueError, KeyError) as error:
        issues.append(f"{path}: {error}")
        return pd.DataFrame(columns=[*KEY, AS_OF, GATE])

    for row in calendar.itertuples(index=False):
        first, stop = row.start_utc, row.end_utc
        if stop <= start or first >= end:
            continue
        label = f"{first.isoformat()} ({row.inputs})"
        try:
            if first != first.floor("15min") or stop != stop.floor("15min"):
                raise ValueError("delivery must align to quarter-hours")
            if not row.as_of_utc < row.auction_close_utc < first < stop:
                raise ValueError("expected cutoff, auction closure, then a nonempty delivery window")
            if row.auction_close_utc - row.as_of_utc < lead:
                raise ValueError(f"forecast cutoff falls under the {lead / pd.Timedelta(minutes=1):g}-minute lead")
            inputs = path.parent / row.inputs
            structure = (inputs / "market.json").read_bytes()
            areas, offers, corridors, _ = _market_structure(structure, row.as_of_utc)
            if area not in areas:
                continue
            names = ("demand.csv", "offers.csv", "corridors.csv")
            paths = [inputs / name for name in names]
            domain = getattr(row, "flow_based_domain", None)
            unit_path = getattr(row, "unit_availability", None)
            if pd.notna(domain):
                paths.append(path.parent / domain)
            if pd.notna(unit_path):
                paths.append(path.parent / unit_path)
            missing = [str(file) for file in paths if not file.is_file()]
            if missing:
                raise ValueError(f"missing input files: {', '.join(missing)}")
            full_window = pd.date_range(first, stop, freq="15min", inclusive="left")
            source = {name: (inputs / name).read_bytes() for name in names}
            if pd.notna(unit_path):
                source["unit_availability.csv"] = (path.parent / unit_path).read_bytes()
            _forecast_curves(source, full_window, row.as_of_utc, areas, offers, corridors)
            if pd.notna(domain):
                market = Market(areas, offers.assign(price=0.0), corridors)
                source["flow_based.csv"] = (path.parent / domain).read_bytes()
                FlowBasedDomain.from_vintages(
                    source["flow_based.csv"], full_window, market.flow_based_areas, row.as_of_utc,
                )
            if receipts is not None:
                source["market.json"] = structure
                receipts.append({
                    "start": first.isoformat(), "end_exclusive": stop.isoformat(),
                    AS_OF: row.as_of_utc.isoformat(), GATE: row.auction_close_utc.isoformat(),
                    "source_sha256": {k: hashlib.sha256(v).hexdigest() for k, v in source.items()},
                })
        except (OSError, ValueError, KeyError) as error:
            issues.append(f"{label}: {error}")
            continue
        intervals = pd.date_range(max(start, first), min(end, stop), freq="15min", inclusive="left")
        frames.append(pd.DataFrame({
            "area": area, DELIVERY: intervals, AS_OF: row.as_of_utc, GATE: row.auction_close_utc,
        }))
    if not frames:
        return pd.DataFrame(columns=[*KEY, AS_OF, GATE])
    keys = pd.concat(frames, ignore_index=True).astype({"area": "string"})
    repeated = keys.duplicated(KEY, keep=False)
    if repeated.any():
        issues.append(f"Overlapping auctions cover {keys.loc[repeated, DELIVERY].nunique()} {area} intervals")
    return keys.loc[~repeated]


def _check_selection_labels(keys, prices, area, selection, holdout, end, coverage, issues):
    holdout_forecasts = keys.loc[keys[DELIVERY].ge(holdout)]
    if len(holdout_forecasts) != len(pd.date_range(holdout, end, freq="15min", inclusive="left")):
        return
    decision_cutoff = holdout_forecasts[AS_OF].min()
    development = keys.loc[keys[DELIVERY].lt(holdout) & keys[AS_OF].lt(decision_cutoff)]
    coverage["validation_labels_available_as_of_utc"] = decision_cutoff.isoformat()
    try:
        training, validation, fit_cutoff, expected = _selection_labels(
            development, prices, area, selection, holdout, decision_cutoff,
        )
    except ValueError as error:
        issues.append(str(error))
        return
    coverage.update(training_labels_available_as_of_utc=fit_cutoff.isoformat(),
                    initial_training_price_intervals=len(training), validation_price_intervals=len(validation))
    if len(training) < MINIMUM_TRAINING_QUARTERS:
        issues.append(f"{area} model selection has {len(training)} initial training price labels by its cutoff "
                      f"and needs at least {MINIMUM_TRAINING_QUARTERS}")
    if len(validation) < expected:
        issues.append(f"No eligible {area} model-selection price labels for {expected - len(validation)} intervals "
                      "by the first holdout forecast cutoff")


def run_forecast_preflight(calendar_path, actual_path, output, start, end, *, area, min_lead_minutes=0,
                           evaluation_path=None, feature_archive=None, selection_start=None, holdout_start=None,
                           operator_evidence=None, forecasts=None):
    """Check coverage and availability of the declared forecast inputs."""
    calendar_path, actual_path, output = map(Path, (calendar_path, actual_path, output))
    inputs = {calendar_path.resolve(), actual_path.resolve()}
    inputs.update(Path(p).resolve() for p in (operator_evidence, forecasts) if p is not None)
    if evaluation_path is not None:
        inputs.add(Path(evaluation_path).resolve())
    if feature_archive is not None:
        feature_archive = Path(feature_archive)
        inputs.add(feature_archive.resolve())
    if output.resolve() in inputs:
        raise ValueError("The readiness report must be separate from the input files")
    start, end = map(_quarter_hour, (start, end))
    if end <= start or not isinstance(min_lead_minutes, int) or min_lead_minutes < 0:
        raise ValueError("Provide a nonempty delivery window and a nonnegative minimum forecast lead")
    selection_coverage = None
    if selection_start is not None or holdout_start is not None:
        if selection_start is None or holdout_start is None:
            raise ValueError("Provide both selection and holdout starts to check model-selection price labels")
        selection, holdout = map(_quarter_hour, (selection_start, holdout_start))
        if not start < selection < holdout < end:
            raise ValueError("Model selection and holdout must follow a nonempty training period inside the delivery window")
        selection_coverage = {
            "selection_start_utc": selection.isoformat(), "holdout_start_utc": holdout.isoformat(),
            "expected_validation_intervals": len(pd.date_range(selection, holdout, freq="15min", inclusive="left")),
            "initial_training_price_intervals": None, "validation_price_intervals": None,
            "training_labels_available_as_of_utc": None, "validation_labels_available_as_of_utc": None,
        }
    expected = pd.date_range(start, end, freq="15min", inclusive="left")
    issues = []
    release = de_lu_release.protected(area, start, end)
    receipts = [] if release else None
    binding = {"schema_version": 1}
    keys = _calendar_keys(calendar_path, area, start, end, pd.Timedelta(minutes=min_lead_minutes), issues, receipts)
    missing_calendar = expected.difference(pd.DatetimeIndex(keys[DELIVERY]))
    if len(missing_calendar):
        issues.append(f"No eligible {area} auction inputs for {len(missing_calendar)} delivery intervals")

    if release:
        if (start != de_lu_release.TRAIN or end != de_lu_release.END or min_lead_minutes < 60
                or not selection_coverage or selection != de_lu_release.SELECT or holdout != de_lu_release.HOLDOUT):
            issues.append("The protected DE-LU window requires the full frozen calendar, selection and 60-minute lead")
        if feature_archive is None:
            issues.append("The DE-LU release requires the archived weather features")
        try:
            evidence, hashes = de_lu_release.verify_evidence(operator_evidence, calendar_path, actual_path)
            de_lu_release.verify_clock(keys, evidence)
            binding.update(hashes)
        except (OSError, KeyError, TypeError, ValueError, AttributeError) as error:
            issues.append(f"DE-LU operator evidence: {error}")

    price_periods = 0
    missing_lags = None
    try:
        if release and issues:
            if not actual_path.is_file():
                raise FileNotFoundError(actual_path)
            raise ValueError("DE-LU price revisions left unread until the calendar and evidence checks pass")
        prices = _read_csv(actual_path, [DELIVERY, AVAILABLE], [ACTUAL])
        prices = prices.loc[prices.area.eq(area)]
        if release:
            de_lu_release.verify_publications(prices, keys)
            binding["price_intervals_with_prefix"] = len(de_lu_release.PRICES)
        lag_dates = expected.union(expected - pd.Timedelta(days=1)).union(expected - pd.Timedelta(days=7))
        _require_quarter_hour_prices(prices.loc[prices[DELIVERY].isin(lag_dates)])
        if prices.duplicated([*KEY, AVAILABLE]).any():
            raise ValueError("observed price revisions must have unique identifiers")
        price_periods = expected.isin(prices[DELIVERY]).sum().item()
        if price_periods < len(expected):
            issues.append(f"No observed {area} price for {len(expected) - price_periods} delivery intervals")
        if not keys.empty:
            dated = prices.merge(keys[[*KEY, GATE]], on=KEY)
            early_prices = dated.loc[dated[AVAILABLE].lt(dated[GATE]), DELIVERY].nunique()
            if early_prices:
                issues.append(f"Observed price revisions predate auction closure for {early_prices} delivery intervals")
            missing_lags = {}
            for name, days in (("previous_day", 1), ("previous_week", 7)):
                missing = int(_as_of_price(keys, prices, name, pd.Timedelta(days=days))[name].isna().sum())
                missing_lags[name] = missing
                if missing:
                    issues.append(f"No eligible {name.replace('_', ' ')} price for {missing} forecast intervals")
            if selection_coverage is not None:
                _check_selection_labels(keys, prices, area, selection, holdout, end, selection_coverage, issues)
    except FileNotFoundError:
        issues.append(f"Missing observed price revisions: {actual_path}")
    except (OSError, ValueError, KeyError) as error:
        issues.append(f"{actual_path}: {error}")

    feature_coverage = None
    if feature_archive is not None:
        feature_coverage = {"calendar_intervals_checked": len(keys), "all_features_available_intervals": None,
                            "missing_by_feature": None}
        if not feature_archive.is_file():
            issues.append(f"Missing archived forecast features: {feature_archive}")
        elif not keys.empty:
            try:
                reserved = set(keys.columns) | {
                    ACTUAL, "commercial", WEATHER_PERSISTENCE, BOOSTED_WEATHER_RESIDUAL, *MODEL_FEATURES, *MODELS,
                }
                selected, names = _archived_features(feature_archive, keys, reserved)
                if release:
                    if not set(de_lu_release.WEATHER).issubset(names):
                        raise ValueError("Missing one or more of the frozen DE-LU weather features")
                    binding["features_sha256"] = _sha256(feature_archive)
                missing = selected[names].isna()
                feature_coverage["all_features_available_intervals"] = int((~missing.any(axis=1)).sum())
                feature_coverage["missing_by_feature"] = {name: int(missing[name].sum()) for name in names}
                for name, count in feature_coverage["missing_by_feature"].items():
                    if count:
                        issues.append(f"No eligible {name} feature for {count} forecast intervals")
            except (OSError, ValueError, KeyError) as error:
                issues.append(f"{feature_archive}: {error}")

    evaluation_periods = None
    if release and evaluation_path is not None and not issues:
        try:
            de_lu_release.verify_forecasts(forecasts, receipts, binding)
        except (OSError, KeyError, ValueError, TypeError) as error:
            issues.append(f"DE-LU forecast archive: {error}")
    if evaluation_path is not None and not issues:
        evaluation_periods = 0
        try:
            outcomes = _read_evaluation_prices(evaluation_path, delivery_window=(start, end), areas=[area])
            evaluation_periods = int(expected.isin(outcomes.loc[outcomes.area.eq(area), DELIVERY]).sum())
            if evaluation_periods < len(expected):
                issues.append(f"No {area} evaluation price for {len(expected) - evaluation_periods} delivery intervals")
            elif release:
                binding["evaluation_sha256"] = _sha256(Path(evaluation_path))
        except (OSError, ValueError, KeyError) as error:
            issues.append(f"{evaluation_path}: {error}")
    result = {
        "study": "forecast_archive_preflight", "ready": not issues, "area": area,
        "start_utc": start.isoformat(), "end_exclusive_utc": end.isoformat(), "expected_intervals": len(expected),
        "minimum_lead_minutes": min_lead_minutes, "calendar_intervals": len(keys),
        "observed_price_intervals": price_periods, "evaluation_price_intervals": evaluation_periods,
        "missing_lag_intervals": missing_lags,
        "first_missing_calendar_intervals": [stamp.isoformat() for stamp in missing_calendar[:5]],
        "issues": issues,
    }
    if feature_coverage is not None:
        result["archived_feature_coverage"] = feature_coverage
    if release:
        result["release_evidence"] = binding
    if selection_coverage is not None:
        result["pre_holdout_model_selection"] = selection_coverage
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result
