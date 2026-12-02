import json

import pandas as pd
import pytest

from euroenergy.swiss_price import _features, acquire_swiss_price_data, run_swiss_price_forecast


def test_swiss_forecast_does_not_use_d_minus_one_or_delivery_day_power():
    stamps = pd.date_range("2026-03-18", "2026-03-31", freq="h", tz="UTC", inclusive="left")
    prices = pd.Series(40.0, index=stamps)
    power = pd.DataFrame({"Load": 100, "Nuclear": 60, "Solar": 20}, index=stamps)
    issue_day = pd.Timestamp("2026-03-29T00:00+01:00")
    targets = pd.DatetimeIndex(["2026-03-30T12:00Z"])

    expected = _features(prices, power, targets)
    power.loc[power.index >= issue_day, :] = 9999

    pd.testing.assert_frame_equal(_features(prices, power, targets), expected)
    assert expected.forecast_availability_mw.iloc[0] == pytest.approx(86)
    assert expected.forecast_load_mw.iloc[0] == 100


def _write_archive(archive, stamps):
    seconds = [int(stamp.timestamp()) for stamp in stamps]
    (archive / "price").mkdir(parents=True)
    (archive / "public_power").mkdir()
    (archive / "price" / "CH.json").write_text(json.dumps({
        "unix_seconds": seconds, "price": [40.0 + stamp.hour for stamp in stamps],
    }), encoding="utf-8")
    (archive / "public_power" / "CH.json").write_text(json.dumps({
        "unix_seconds": seconds,
        "production_types": [{"name": fuel, "data": [value] * len(stamps)}
                             for fuel, value in (("Load", 100), ("Nuclear", 60), ("Solar", 20))],
    }), encoding="utf-8")


def test_swiss_forecast_scores_the_same_hours_across_spring_clock_change(tmp_path):
    stamps = pd.date_range("2026-03-14", "2026-04-06", freq="h", tz="UTC", inclusive="left")
    _write_archive(tmp_path, stamps)
    output = tmp_path / "output"
    fit, split, end = "2026-03-23T00:00Z", "2026-03-30T00:00Z", "2026-04-06T00:00Z"

    report = run_swiss_price_forecast(tmp_path, output, fit, split, end)

    assert report["holdout_requested_hours"] == 168
    assert report["holdout_hours_missing_inputs"] == 3
    assert report["holdout_hours"] == len(pd.read_csv(output / "swiss_price_forecast.csv")) == 165
    assert set(report["scores"]) == {"previous_week", "previous_day", "price_only_ridge", "fundamentals_ridge"}
    pinned = run_swiss_price_forecast(tmp_path, output, fit, split, end, train_end="2026-03-27T00:00Z")
    assert pinned["train_hours"] == 96
    assert pinned["train_end_exclusive"] == "2026-03-27T00:00:00+00:00"
    assert pinned["holdout_hours"] == report["holdout_hours"]
    with pytest.raises(ValueError, match="1 of 169 hours lack an observed price"):
        run_swiss_price_forecast(tmp_path, output, fit, split, "2026-04-06T01:00Z")


def test_swiss_data_reports_missing_price_hours_from_a_cached_archive(tmp_path):
    start, end = "2026-03-16T00:00Z", "2026-03-17T00:00Z"
    archive = tmp_path / "market" / "2026-03-16T0000Z_2026-03-17T0000Z"
    stamps = pd.date_range(start, end, freq="h")
    _write_archive(archive, stamps)

    report = acquire_swiss_price_data(tmp_path, start, end)

    assert report["status"] == "available"
    assert report["observed_price_hours"] == report["requested_hours"] == 24
    assert report["observed_power_hours_by_series"] == {"Load": 24, "Nuclear": 24, "Solar": 24}
    price_source, power_source = report["sources"]
    assert price_source["parameters"] == {"start": start, "end": end, "bzn": "CH"}
    assert power_source["parameters"] == {"start": start, "end": end, "country": "ch"}
    price_path = archive / "price" / "CH.json"
    prices = json.loads(price_path.read_text(encoding="utf-8"))
    prices["price"][7] = None
    price_path.write_text(json.dumps(prices), encoding="utf-8")

    incomplete = acquire_swiss_price_data(tmp_path, start, end)

    assert incomplete["status"] == "incomplete"
    assert incomplete["observed_price_hours"] == 23
