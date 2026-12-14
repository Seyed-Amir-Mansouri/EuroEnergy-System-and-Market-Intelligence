import json

import pandas as pd
import pytest

from euroenergy.elia_replay import _dayahead_schedules, _market_comparison, _metered_flows, _schedule_anchor, _score


def test_elia_aggregates_german_and_luxembourg_meters_only_when_both_exist(tmp_path):
    times = pd.date_range("2026-03-29T00:45Z", periods=2, freq="15min", name="utc_start")
    local_times = ["2026-03-29T01:45:00+01:00", "2026-03-29T03:00:00+02:00"]
    physical_path = tmp_path / "ods026.json"
    physical_path.write_text(json.dumps([
        {"datetime": stamp, "controlarea": country, "resolutioncode": "PT15M", "physicalflowatborder": mw}
        for stamp, country, mw in [(local_times[0], "Germany", 120), (local_times[0], "Luxembourg", -20),
                                  (local_times[1], "Germany", 100)]
    ]), encoding="utf-8")
    market_path = tmp_path / "ods015.json"
    market_path.write_text(json.dumps([
        {"datetime": stamp, "country": "Germany", "direction": direction, "resolutioncode": "PT15M",
         "commercialschedule": mw}
        for stamp, direction, mw in [(local_times[0], "Import", 5), (local_times[0], "Export", 108),
                                     (local_times[1], "Export", 95)]
    ]), encoding="utf-8")
    index = pd.MultiIndex.from_product([times, ["DE", "LU"]], names=["utc_start", "neighbour"])
    modeled = pd.DataFrame({"model_before_mw": [60, 10, 70, 5], "model_after_mw": [110, 0, 105, -10]}, index=index)
    physical = modeled.join(_metered_flows(physical_path, times))
    schedule = _dayahead_schedules(market_path, times)
    market = pd.Series(90, index=schedule.index, name="market_model_mw")
    result = _market_comparison(physical, schedule, market)
    assert result.loc[(times[0], "DE-LU"), "metered_mw"] == 100
    assert result.loc[(times[0], "DE-LU"), "elia_dayahead_mw"] == 103
    assert result.loc[(times[0], "DE-LU"), "model_after_mw"] == 110
    assert pd.isna(result.loc[(times[1], "DE-LU"), "metered_mw"])
    assert pd.isna(result.loc[(times[1], "DE-LU"), "elia_dayahead_mw"])
    assert _score(result, ["model_after_mw", "elia_dayahead_mw"]) == {
        "expected_quarters": 2, "metered_quarters": 1, "matched_quarters": 1,
        "scores": {"model_after_mw": {"mae_mw": 10.0, "bias_mw": 10.0},
                   "elia_dayahead_mw": {"mae_mw": 3.0, "bias_mw": 3.0}},
    }


@pytest.mark.parametrize(("stamp", "resolution", "message"), [
    ("2026-03-29T00:45:00", "PT15M", "Expected explicit time zone offsets"),
    ("2026-03-29T00:46:00Z", "PT15M", "Expected native quarter-hour data"),
    ("2026-03-29T00:45:00Z", "PT60M", "Expected native quarter-hour data"),
])
def test_elia_rejects_ambiguous_time_and_non_quarter_measurements(tmp_path, stamp, resolution, message):
    times = pd.date_range("2026-03-29T00:45Z", periods=2, freq="15min", name="utc_start")
    path = tmp_path / "ods026.json"
    path.write_text(json.dumps([{"datetime": stamp, "resolutioncode": resolution,
                                 "controlarea": "France", "physicalflowatborder": 0}]), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        _metered_flows(path, times)


def test_elia_schedule_guidance_uses_one_target_for_both_de_lu_crossings():
    times = pd.date_range("2026-03-29T00:45Z", periods=1, freq="15min", name="utc_start")
    borders = pd.DataFrame({"DE": [1, 0], "LU": [0, -1], "FR": [0, 0], "GB": [0, 0], "NL": [0, 0]})
    schedule = pd.Series([50, 20, -40, 100], index=pd.MultiIndex.from_product([
        times, ["DE-LU", "FR", "GB", "NL"],
    ], names=["utc_start", "neighbour"]))
    directions, values = _schedule_anchor(borders, schedule, times)
    assert directions[0].tolist() == [1, -1]
    assert values.tolist() == [[50, 20, -40, 100]]
    with pytest.raises(ValueError, match="complete day-ahead schedule"):
        _schedule_anchor(borders, schedule.iloc[:-1], times)
