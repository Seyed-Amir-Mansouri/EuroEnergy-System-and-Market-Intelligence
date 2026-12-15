import pandas as pd
import pytest

from euroenergy.entsoe_evidence import record
from euroenergy.italian_independent_contract import design, directions
from euroenergy.italian_validation_plan import PIN
from euroenergy.source_contract import VERSION, summarize


def observation(kind, areas, *, window="may", usage="validation_only", minutes=15):
    first = design()[0]["windows"][window]["calibration_start"]
    index = pd.date_range(first, periods=1344, freq="15min")
    source = {"document_id": "test", "revision": "1", "retrieved_utc": "2026-12-15T10:01Z",
              "created_utc": "2026-12-15T10:00Z", "sha256": "a"*64, "native_resolutions": [f"PT{minutes}M"],
              "sequence": "1" if areas[0] in ("DE-LU", "AT") and kind == "A44" else "unnumbered"}
    result = record(source, kind, areas, index, index, usage, "Test", "b"*64)
    return dict(result, schema=VERSION, plan_sha256=PIN, study_period=window)


def test_late_november_keeps_individual_valid_observations_without_releasing_the_panel():
    may = observation("A44", ["DE-LU"])
    late = observation("A44", ["AT"], window="late_november")
    demand = dict(observation("A65", ["IT-North"], window="late_november"), normalized_mw_sha256="e"*64)
    assert summarize([may, late, demand])["records"] == 3
    for bad in (dict(may, sequence="2"), dict(may, study_period="late_november"),
                dict(demand, usage="historical_reconstruction"), dict(may, plan_sha256="a"*64),
                observation("A44", ["FR"], window="late_november"),
                observation("A31", ["IT-South", "IT-Centre-South"], window="late_november")):
        with pytest.raises(ValueError):
            summarize([bad])


def test_native_hourly_schedule_remains_hourly_and_on_the_correct_border():
    evidence = design()[2]
    schedule = observation("A09", ["NO1", "NO2"], usage="historical_reconstruction", minutes=60)
    schedule.update(normalized_mw_sha256=evidence["a09_mw_sha256"]["NO1-to-NO2"],
                    registry_sha256=evidence["registry_sha256"], receipt_sha256=evidence["receipt_sha256"])
    assert summarize([schedule])["records"] == 1
    assert schedule["native_intervals"] == 336
    for bad in (dict(schedule, normalized_mw_sha256="0"*64),
                dict(schedule, native_minutes=15, native_intervals=1344),
                dict(schedule, areas=schedule["areas"][::-1], eic=schedule["eic"][::-1])):
        with pytest.raises(ValueError):
            summarize([bad])


def test_storage_directions_are_checked_again_when_reopening_the_inventory():
    def observation_count(count):
        return {"published_quarters": count, "inactive_paired_quarters": 1344-count,
                "published_positions_sha256": "2"*64, "published_mw_sha256": "3"*64}

    generation = observation("A75", ["IT-North"], usage="historical_reconstruction")
    series = {"B10": observation_count(700), "B10-load": observation_count(644), "B04": observation_count(1344)}
    assert summarize([dict(generation, directional_coverage=series)])["records"] == 1
    directions({"B25": observation_count(1344), "B25-load": observation_count(1344)})
    for invalid in ({"B10": observation_count(1344)}, {"B04": observation_count(1240)},
                    dict(series, B10=observation_count(701)), {"B04-out": observation_count(1344)}):
        with pytest.raises(ValueError):
            directions(invalid)
