from datetime import date
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from euroenergy.day_ahead import AVAILABLE, DELIVERY
from euroenergy.forecast_benchmark import (
    ACTUAL, AS_OF, BOOSTED_WEATHER_RESIDUAL, GATE, STRUCTURAL, WEATHER_PERSISTENCE, WEATHER_PRICE_BLEND,
    WEATHER_ANALOG, WEATHER_ANALOG_BLEND, _persistence_weather_changes, _weather_analog_prices, run_forecast_benchmark,
)


def test_persistence_changes_stay_in_zone_and_skip_late_prior_forecasts():
    first = pd.Timestamp("2026-03-28T22:00Z")
    second = first + pd.Timedelta(days=1)
    forecast = pd.DataFrame({
        "area": ["A", "B", "A", "B"], DELIVERY: [first, first, second, second],
        AS_OF: pd.to_datetime(["2026-03-27T11:00Z", "2026-03-28T11:00Z",
                              "2026-03-28T11:00Z", "2026-03-28T10:00Z"]),
        "demand_mw": [100.0, 180.0, 120.0, 190.0], "weekend": [1.0, 1.0, 1.0, 1.0],
        "wind": [50.0, 55.0, 48.0, 53.0],
    })
    changes = _persistence_weather_changes(forecast, ["wind"])
    assert forecast.loc[2, changes].tolist() == [20.0, 0.0, -2.0]
    assert forecast.loc[[0, 1, 3], changes].isna().all().all()


def test_weather_analog_respects_zone_non_working_dates_and_revision_cutoff():
    intervals = pd.date_range("2026-01-05T12:15Z", periods=8, freq="D")
    cutoff = intervals.floor("D") - pd.Timedelta(hours=13)
    forecast = pd.DataFrame({
        "area": "A", DELIVERY: intervals, AS_OF: cutoff, "wind": [2, 3, 4, 50, 5, 6, 8, 4.1],
    })
    known = pd.DataFrame({
        "area": "A", DELIVERY: intervals, AVAILABLE: cutoff + pd.Timedelta(hours=2),
        ACTUAL: [300, 20, 30, 800, 400, 40, 50, 1000],
    })
    second_zone_offset = 10000
    revisions = pd.concat([
        known, known.assign(area="B", **{ACTUAL: known[ACTUAL] + second_zone_offset}),
        known.iloc[[2]].assign(**{AVAILABLE: cutoff[-1] + pd.Timedelta(minutes=1), ACTUAL: 900}),
    ], ignore_index=True)
    forecasts = pd.concat([forecast, forecast.assign(area="B")], ignore_index=True)

    analog = _weather_analog_prices(
        forecasts, revisions, ["wind"], ZoneInfo("Europe/Berlin"), intervals[-1], {date(2026, 1, 9)},
    )

    assert analog.loc[7] == 30
    assert analog.loc[15] == 30 + second_zone_offset
    assert analog.loc[[0, 1, 2, 8, 9, 10]].isna().all()


@pytest.mark.parametrize("boosted_residual,weather_blend,weather_analog", [
    (False, False, False), (True, False, False), (False, True, False), (False, False, True),
])
def test_benchmark_selects_weather_adjusted_persistence_before_holdout(
    tmp_path, boosted_residual, weather_blend, weather_analog,
):
    pytest.importorskip("sklearn")
    intervals = pd.date_range("2026-01-01", periods=21 * 96, freq="15min", tz="UTC")
    gate = intervals.floor("d") - pd.Timedelta(hours=12)
    cutoff = gate - pd.Timedelta(hours=1)
    days = np.arange(len(intervals)) // 96
    quarters = np.arange(len(intervals)) % 96
    wind = 7 * np.sin(days * 1.2) + 10 * np.cos(quarters * 0.21)
    price = 100.0 + 100 * np.cos(quarters * 1.4) + 6 * wind
    forecast = pd.DataFrame({
        "area": "A", DELIVERY: intervals, GATE: gate, AS_OF: cutoff, STRUCTURAL: 50.0, "demand_mw": 400.0,
    })
    known = pd.DataFrame({"area": "A", DELIVERY: intervals, AVAILABLE: gate + pd.Timedelta(hours=1), ACTUAL: price})
    revisions = pd.concat([known, known.assign(**{AVAILABLE: pd.Timestamp("2026-02-01T10:00Z"), ACTUAL: price + 500})])
    features = pd.DataFrame({
        "area": "A", DELIVERY: intervals, AVAILABLE: cutoff, "published_at_utc": cutoff, "feature": "wind",
        "value": wind, "source_ref": "synthetic-weather", "revision_id": "v1", "native_minutes": 15,
    })
    forecasts, actuals, feature_path, evaluation = [tmp_path / f"{name}.csv"
                                                     for name in ("forecast", "actual", "features", "evaluation")]
    forecast.to_csv(forecasts, index=False)
    revisions.to_csv(actuals, index=False)
    features.to_csv(feature_path, index=False)
    known[["area", DELIVERY, ACTUAL]].to_csv(evaluation, index=False)

    output = tmp_path / "scored"
    report = run_forecast_benchmark(
        forecasts, actuals, output, "2026-01-19T00:00Z", "2026-01-22T00:00Z", required_area="A",
        training_start="2026-01-08T00:00Z", selection_start="2026-01-15T00:00Z",
        feature_archive=feature_path, evaluation_path=evaluation, persistence_weather_features=["wind"],
        boosted_weather_residual=boosted_residual, weather_price_blend=weather_blend, weather_analog_price=weather_analog,
    )
    result = report["areas"]["A"]
    assert report["declared_acceptance_candidate"] == WEATHER_PERSISTENCE
    assert report["pre_holdout_model_selection"][WEATHER_PERSISTENCE]["training_intervals_with_load"] == 7 * 96
    assert result[WEATHER_PERSISTENCE]["corrected_intervals_with_load"] == 3 * 96
    assert result[WEATHER_PERSISTENCE]["training_intervals_with_load"] == 11 * 96
    assert result["metrics"][WEATHER_PERSISTENCE]["mae_eur_per_mwh"] < 1
    assert result["accepted"]
    comparison = pd.read_csv(output / "forecast_comparison.csv")
    assert WEATHER_PERSISTENCE in comparison
    assert (BOOSTED_WEATHER_RESIDUAL in comparison) == boosted_residual
    assert (WEATHER_PRICE_BLEND in comparison) == (weather_blend or weather_analog)
    assert (WEATHER_ANALOG_BLEND in comparison) == weather_analog
    assert (WEATHER_ANALOG in comparison) == weather_analog
    if boosted_residual:
        selection = report["pre_holdout_model_selection"]
        assert selection[BOOSTED_WEATHER_RESIDUAL]["training_intervals"] == 7 * 96
        assert result[BOOSTED_WEATHER_RESIDUAL]["training_intervals"] == 11 * 96
        assert result[BOOSTED_WEATHER_RESIDUAL]["corrected_intervals"] == 3 * 96
        assert result["metrics"][BOOSTED_WEATHER_RESIDUAL]["mae_eur_per_mwh"] < 25
    if weather_blend or weather_analog:
        selection = report["pre_holdout_model_selection"]
        assert selection[WEATHER_PRICE_BLEND]["training_intervals"] == 7 * 96
        assert result[WEATHER_PRICE_BLEND]["training_intervals"] == 11 * 96
        assert result[WEATHER_PRICE_BLEND]["blended_intervals"] == 3 * 96
        assert result["metrics"][WEATHER_PRICE_BLEND]["mae_eur_per_mwh"] < 25
    if weather_analog:
        selection = report["pre_holdout_model_selection"]
        assert selection[WEATHER_ANALOG_BLEND]["training_intervals"] == 7 * 96
        assert selection[WEATHER_ANALOG_BLEND]["forecast_analog_intervals"] == 4 * 96
        assert result[WEATHER_ANALOG_BLEND]["forecast_analog_intervals"] == 3 * 96
        assert report["weather_analog"]["weather_scale_delivery_end_exclusive_utc"] == "2026-01-15T00:00:00+00:00"
