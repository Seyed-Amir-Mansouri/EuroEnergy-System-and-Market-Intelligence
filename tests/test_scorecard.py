import json

import pandas as pd
import pytest

from euroenergy.scorecard import OBSERVED, PREDICTIONS, RECONSTRUCTION, _lagged_prices, _metrics, run_scorecard
from euroenergy.sources import market_folder


def test_persistence_matches_local_clock_across_spring_transition():
    utc = pd.date_range("2026-03-22T00:00Z", "2026-03-30T00:00Z", freq="15min")
    history = pd.Series(utc.hour * 60 + utc.minute, index=utc)
    target = pd.DatetimeIndex(["2026-03-29T10:00Z"])
    result = _lagged_prices(history, target, "Europe/Amsterdam")
    assert result[PREDICTIONS["previous_day"]][0] == 11 * 60
    assert result[PREDICTIONS["previous_week"]][0] == 11 * 60


def test_persistence_excludes_an_ambiguous_reference_slot():
    utc = pd.date_range("2026-10-25T00:00Z", periods=12, freq="15min")
    result = _lagged_prices(pd.Series(1, index=utc), pd.DatetimeIndex(["2026-10-26T01:00Z"]), "Europe/Amsterdam")
    assert pd.isna(result[PREDICTIONS["previous_day"]][0])


def test_native_hourly_price_error_averages_complete_quarter_hour_groups():
    utc = pd.date_range("2026-03-23T00:00Z", periods=7, freq="15min")
    prices = pd.DataFrame({
        OBSERVED: 40,
        RECONSTRUCTION: [20, 40, 60, 40, 100, 100, 100],
        PREDICTIONS["previous_day"]: 50,
        PREDICTIONS["previous_week"]: 45,
    }, index=utc)

    result = _metrics(prices, {"native_minutes": 60})

    assert [row["complete_native_periods"] for row in result] == [1, 1, 1]
    assert [row["native_mae_eur_per_mwh"] for row in result] == pytest.approx([0, 10, 5])


def test_scorecard_compares_all_methods_on_the_same_intervals(tmp_path):
    first, last = "2026-03-16T00:00Z", "2026-03-24T00:00Z"
    start, end = "2026-03-23T00:00Z", "2026-03-23T00:45Z"
    timeline = pd.date_range(first, end, freq="15min", inclusive="left")
    values = pd.Series(20.0, index=timeline)
    values.iloc[:3] = [30, 30, float("nan")]
    values.iloc[-3:] = [-10, 40, 50]
    archive = market_folder(tmp_path, first, last) / "price"
    archive.mkdir(parents=True)
    (archive / "ES.json").write_text(json.dumps({
        "unix_seconds": [int(stamp.timestamp()) for stamp in timeline],
        "price": [None if pd.isna(value) else value for value in values],
    }), encoding="utf-8")
    replay_dir = tmp_path / "replay"
    replay_dir.mkdir()
    (replay_dir / "summary.json").write_text(json.dumps({
        "start": start, "end_exclusive": end, "calibration_start": first,
        "input_archive_end_exclusive": last,
    }), encoding="utf-8")
    records = pd.DataFrame({
        "utc_start": timeline[-3:], "observed_zone": "ES", "model_market_area": "ES",
        "geography_match": "same_area", "diagnostic_interval": [False, True, False],
        OBSERVED: [-10, 40, 50], RECONSTRUCTION: [-8, 41, 52],
    })
    proxy = records.assign(observed_zone="Proxy", geography_match="aggregated_area_proxy")
    pd.concat([records, proxy]).to_csv(replay_dir / "price_comparison.csv", index=False)
    pd.DataFrame({"area": ["ES"], "delivery_timezone": ["Europe/Madrid"]}).to_csv(
        replay_dir / "zonal_clearing.csv", index=False,
    )

    result = run_scorecard(tmp_path, replay_dir, first, last)

    assert result["matched_zones"] == ["ES"]
    scores = {row["model"]: row for row in result["pooled_metrics"]}
    assert [row["common_intervals"] for row in scores.values()] == [1, 1, 1]
    assert scores["reconstruction"]["diagnostic_intervals"] == 1
    assert scores["reconstruction"]["missing_weekly_reference_intervals"] == 1
    assert scores["reconstruction"]["negative_price_recall"] == 1
    assert [row["mae_eur_per_mwh"] for row in scores.values()] == pytest.approx([2, 30, 40])
    assert len(pd.read_csv(replay_dir / "price_scorecard.csv")) == 6
