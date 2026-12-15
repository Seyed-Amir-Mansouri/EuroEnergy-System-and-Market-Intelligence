from datetime import date

import pytest

from scripts.formation_boundaries import (BENCH, DAY, analyze, checkpoints, delivery_days, design, registered,
                                          stamp, verified)


def test_registered_metadata_rebuilds_without_outcomes():
    evidence = verified(BENCH/"formation-boundaries-v1.json",
                        "5e39631fdbb5394e51f6d579e6a00c12fb32d73b7bef943bf3c0d05618e1f06a")
    assert analyze() == evidence
    assert evidence["access_authorized"] is False and evidence["trial_scores"] == 0
    assert len(evidence["weeks"]) == 12
    limits, prices = evidence["component_limits_A31"], evidence["component_labels_A44"]
    for row, n, checks in ((limits, 16, 2), (prices, 38, 3)):
        assert row["series_days"] == 96*n
        assert row["checkpoint_cells"] == 96*n*checks
        assert row["required_quarters"] == 8064*n
        assert row["additional_whole_day_quarters"] == 12*96*n
        assert row["last_checkpoint_utc"] == "2027-12-28T12:00:00Z"
    assert limits["first_checkpoint_utc"] == "2027-01-03T09:00:00Z"
    assert prices["first_checkpoint_utc"] == "2027-01-03T12:30:00Z"
    assert checkpoints(date(2027, 1, 4), "price")[1] == stamp("2027-01-03T17:45Z")


def test_count_shared_dates_with_current_earlier_and_integrated_weeks():
    lag = analyze()["prior_A44"]
    assert lag["checkpoints_registered"] is lag["role_approved"] is False
    assert lag["series_days"] == 9*96 and lag["required_quarters"] == 72576
    assert lag["shared_with_component_labels_series_days"] == (12+4)*9
    assert lag["reserved_conflict_series_days"] == (12+4+6)*9
    assert lag["shared_with_earlier_component_dates"] == ["2027-02-22", "2027-04-26", "2027-06-28", "2027-10-25"]
    assert lag["reserved_quarters_on_full_days"] == {"integrated": 360, "components": 9936}
    assert lag["delivery_quarters_before_lock"] == 4*96*9


def test_local_day_expansion_preserves_native_hours_around_both_clock_changes():
    for monday, sunday, quarters in [("2027-03-22", "2027-03-28", 92), ("2027-10-25", "2027-10-31", 100)]:
        a = stamp(monday+"T00:00Z")
        days = delivery_days(a, a+7*DAY, {}, None)
        assert len(days) == 8
        assert days[date.fromisoformat(sunday)]["quarters"] == quarters
        assert sum(d["quarters"] for d in days.values()) == 672


def test_exclude_even_partial_overlaps_with_protected_periods():
    bounds = registered(design())
    a, b = bounds["2027-02-15"]
    with pytest.raises(ValueError, match="excluded week"):
        delivery_days(a, b, bounds, None)
    with pytest.raises(ValueError, match="Wrong trial"):
        delivery_days(a, b, bounds, "2027-02-01")
    with pytest.raises(ValueError, match="holdout"):
        delivery_days(a, b, dict(bounds, sealed=(b, b+DAY)), "2027-02-15")
    days = delivery_days(a-7*DAY, a, bounds, None)
    assert days[date(2027, 2, 8)]["hits"] == {"2027-02-01": 4}
    assert days[date(2027, 2, 15)]["hits"] == {"2027-02-15": 92}
