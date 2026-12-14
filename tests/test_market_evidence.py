import numpy as np
import pandas as pd
import pytest

from euroenergy.entsoe_evidence import _values_digest, inventory, record
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import measured_swedish_demand
from euroenergy.swedish_benchmark import _reconcile


AREAS = ("SE1", "SE2", "SE3", "SE4")
ENTRY = {"created_utc": "2026-12-14T16:00:00Z", "retrieved_utc": "2026-12-14T16:00:01Z",
         "sha256": "a" * 64, "native_resolutions": ["PT15M"], "revision": "1", "document_id": "one"}


def test_spatial_demand_preserves_national_total_at_every_quarter():
    original = pd.DataFrame(10., index=CLOCK, columns=[*AREAS, "NO1"])
    observed = original[list(AREAS)].copy()
    observed["SE1"] -= 2.
    observed["SE2"] += 2.
    inputs, report = measured_swedish_demand((original, 123), observed)
    assert inputs[1] == 123 and inputs[0].NO1.eq(10.).all()
    assert original.SE1.eq(10.).all() and inputs[0].SE1.eq(8.).all()
    assert report["reallocated_mwh"] == 2 * len(CLOCK) / 4
    observed.iloc[0, 0] += 1
    observed.iloc[1, 0] -= 1
    with pytest.raises(ValueError, match="national"):
        measured_swedish_demand((original,), observed)
    with pytest.raises(ValueError, match="Incomplete"):
        measured_swedish_demand((original,), observed.iloc[1:])


def test_partial_meter_evidence_cannot_be_used_as_market_input():
    incomplete = CLOCK.delete([0, 1, 12])
    row = record(ENTRY, "A11", AREAS[:2], CLOCK, incomplete, "validation_only", "terms", "b" * 64)
    assert row["missing_quarters"] == 3 and row["covered_quarters"] == 669
    assert row["gaps_utc"] == [[CLOCK[0].isoformat(), CLOCK[2].isoformat()],
                               [CLOCK[12].isoformat(), CLOCK[13].isoformat()]]
    assert row["original_publication_utc"] is None and not row["forecast_eligible"]
    with pytest.raises(ValueError, match="Incomplete"):
        record(ENTRY, "A09", AREAS[:2], CLOCK, incomplete, "historical_reconstruction", "terms", "b" * 64)
    with pytest.raises(ValueError, match="validation"):
        record(ENTRY, "A11", AREAS[:2], CLOCK, CLOCK, "historical_reconstruction", "terms", "b" * 64)
    with pytest.raises(ValueError, match="duplicate"):
        record(ENTRY, "A11", AREAS[:2], CLOCK, CLOCK.append(CLOCK), "validation_only", "terms", "b" * 64)


def test_separate_native_clock_creation_and_document_capture():
    metadata = ENTRY | {"native_resolutions": ["PT60M"]}
    row = record(metadata, "A09", AREAS[:2], CLOCK, CLOCK, "historical_reconstruction", "terms", "b" * 64)
    assert row["native_intervals"] == 168 and row["covered_quarters"] == 672
    with pytest.raises(ValueError, match="precedes"):
        record(ENTRY | {"requested_utc": "2026-12-15T00:00Z"}, "A65", AREAS[:1], CLOCK, CLOCK,
               "historical_reconstruction", "terms", "b" * 64)
    with pytest.raises(ValueError, match="UTC"):
        record(ENTRY | {"created_utc": "2026-12-14 10:00"}, "A75", AREAS[:1], CLOCK, CLOCK,
               "historical_reconstruction", "terms", "b" * 64)


def test_cross_country_captures_count_each_schedule_once_only_after_value_check():
    a = record(ENTRY, "A09", AREAS[:2], CLOCK, CLOCK, "historical_reconstruction", "terms", "b" * 64)
    a["normalized_mw_sha256"] = _values_digest(np.zeros(len(CLOCK)))
    b = a | {"document_id": "two", "receipt_sha256": "c" * 64}
    report = inventory([a, b])
    assert report["documents"] == 2 and report["unique_delivery_scopes"] == 1
    assert report["by_dataset"]["A09"]["native_intervals"] == 672
    with pytest.raises(ValueError, match="Repeated"):
        inventory([a, a])
    b["normalized_mw_sha256"] = _values_digest(np.ones(len(CLOCK)))
    with pytest.raises(ValueError, match="Unresolved"):
        inventory([a, b])


def test_meter_gaps_stay_missing_when_both_schedule_directions_are_complete():
    schedule = pd.Series(60., index=CLOCK)
    observed = schedule.copy()
    observed.iloc[15:91] = np.nan
    record = _reconcile(observed, observed + .005, schedule, schedule.copy())
    assert record["meter_coverage"] == 596 and record["schedule_coverage"] == 672
    with pytest.raises(ValueError, match="gaps"):
        _reconcile(observed.fillna(0.), observed, schedule, schedule)
    with pytest.raises(ValueError, match="rounding"):
        _reconcile(observed, observed + .006, schedule, schedule)
    with pytest.raises(ValueError, match="schedules"):
        _reconcile(observed, observed, schedule, -schedule)
