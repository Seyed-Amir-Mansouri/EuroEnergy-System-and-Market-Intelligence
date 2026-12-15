from dataclasses import replace
from datetime import timedelta

import pytest

from scripts import register_validation as registry
from scripts.validation_controls import Sample, Vintage, as_of, check_lock, verify_outcomes


HASH = "a"*64
LOAD = Sample("api", "ES", "day_ahead_load_forecast", "2026-03-26T10:00Z", 15)
ISSUED = "2026-03-25T06:00Z"
FIRST = "2026-03-25T07:00Z"
LAST = "2026-03-25T09:00Z"
FORECAST = Vintage(LOAD, 1, FIRST, FIRST, FIRST, FIRST, 100, HASH, issue_utc=ISSUED)
EXPECTED = [LOAD]
CLOSE = "2026-03-25T10:00Z"


def select(rows, expected=EXPECTED, decision=CLOSE):
    reviewed = {(s.source, s.area, s.field, s.native_minutes):
                ("derived" if s.source == "model" else "forecast", {HASH}) for s in [v.sample for v in rows]}
    return as_of(rows, expected, decision_utc=decision, closure_utc=CLOSE, approved_sources=reviewed)


def test_registered_panels_have_12_separated_weeks_each_and_are_unscored():
    spec = registry.design()
    dates = sorted(registry.registered(spec).values())
    assert len(dates) == 24
    assert all(b[0]-a[1] >= timedelta(days=7) for a, b in zip(dates, dates[1:]))
    result = registry.report()
    assert result == registry.verified(registry.BENCH/"validation-exposure-v1.json",
                                       "66e4a92405f8c017c64a53376bd54dd3cb17f29ab42892709078e4b7c97268b4")
    assert not result["scoring_enabled"] and result["fresh_labels_read"] == 0
    assert "de-lu-select" in result["overlapping_episodes"]["regression/march"]
    assert "regression/july" not in result["overlapping_episodes"]["external-independent/summer_trade/fit"]
    assert not result["overlapping_episodes"]["de-lu-sealed"]


@pytest.mark.parametrize("fault", ["wrong_arm", "old", "missing", "overlap", "off_grid", "wrong_season"])
def test_split_changes_rejected(fault):
    spec = registry.design()
    weeks = spec["weeks"]
    if fault == "wrong_arm":
        weeks[0]["panel"] = "integrated"
    if fault == "old":
        weeks[0]["start_utc"] = "2026-07-06"
    if fault == "missing":
        weeks.pop()
    if fault == "overlap":
        weeks[-1] = weeks[0].copy()
    if fault == "off_grid":
        weeks[0]["start_utc"] = "2027-01-05"
    if fault == "wrong_season":
        weeks[0]["season"] = "summer"
    with pytest.raises(ValueError):
        registry.registered(spec)


def test_candidate_lock_requires_all_roles_hashes_and_eligible_training_intervals():
    spec = registry.design()
    lock = dict(design_sha256=registry.plan()["registration_sha256"],
                locked_at_utc="2026-12-30T00:00Z", outcomes_opened=False,
                models={k: dict.fromkeys(spec["lock"]["required_per_candidate"], HASH)
                        for k in spec["lock"]["roles"]},
                training_windows=[("2026-03-01T00:00Z", "2026-04-12T22:00Z")])
    check_lock(lock)
    for invalid in [dict(locked_at_utc="2027-01-01T00:00Z"), dict(outcomes_opened=True),
                    dict(training_windows=[("2026-04-12T21:59Z", "2026-04-12T22:01Z")]),
                    dict(training_windows=[("2027-01-04T00:00Z", "2027-01-04T01:00Z")]),
                    dict(models={}), dict(design_sha256=HASH)]:
        with pytest.raises(ValueError):
            check_lock(lock | invalid)
    del lock["models"]["integrated"]["sources"]
    with pytest.raises(ValueError):
        check_lock(lock)


def test_revision_selection_lead_time_and_no_silent_deletions():
    new = replace(FORECAST, revision=2, revised_utc=LAST, received_utc=LAST, available_utc=LAST, value=80)
    assert select([new, FORECAST])[LOAD] == new
    with pytest.raises(ValueError, match="Late"):
        select([FORECAST, new], decision=FIRST)
    with pytest.raises(ValueError, match="Duplicate"):
        select([FORECAST, FORECAST])
    with pytest.raises(ValueError, match="revision order"):
        select([FORECAST, replace(FORECAST, revision=2)])
    with pytest.raises(ValueError, match="Missing"):
        select([])
    with pytest.raises(ValueError, match="Unused"):
        select([FORECAST, replace(FORECAST, sample=replace(LOAD, area="DE-LU"))])


@pytest.mark.parametrize("invalid", [
    {"published_utc":None}, {"available_utc":"2026-03-25T09:00:00.001Z"},
    {"received_utc":"2026-03-25T09:00:00.001Z"}, {"revised_utc":"2026-03-25T10:00Z"},
    {"issue_utc":None}, {"issue_utc":LAST}, {"issue_utc":"2026-03-25T04:30:00"},
    {"imputed":True}, {"value":float("inf")}, {"source_sha256":"b"*64},
])
def test_bad_forecast_vintage_cannot_enter_decision(invalid):
    with pytest.raises(ValueError):
        select([replace(FORECAST, **invalid)])


def test_derived_features_cannot_hide_overlap_or_missing_parents():
    derived = replace(LOAD, source="model", field="residual")
    feature = Vintage(derived, 1, LAST, LAST, LAST, LAST, 10, HASH, parents=((LOAD, 1),))
    assert select([FORECAST, feature], [derived])[derived] == feature
    for start in ("2026-04-13T00:00Z", "2027-01-04T00:00Z"):
        tainted = replace(LOAD, start_utc=start)
        with pytest.raises(ValueError):
            select([replace(FORECAST, sample=tainted), replace(feature, parents=((tainted, 1),))], [derived])
    for parents in ((), ((LOAD, 3),), ((derived, 1),)):
        with pytest.raises(ValueError):
            select([replace(feature, parents=parents)], [derived])


def test_outcomes_must_match_predeclared_cells_versions_and_deadline():
    key = replace(LOAD, field="day_ahead_price")
    row = replace(FORECAST, sample=key, issue_utc=None)
    def score_input(rows):
        return verify_outcomes([key], rows, authorized_hashes={key: HASH},
                               outcome_deadline_utc="2026-03-27T00:00Z")
    assert score_input([row]) == [100]
    for invalid in ([], [row, row], [replace(row, imputed=True)], [FORECAST],
                    [replace(row, available_utc="2026-03-27T00:01Z")], [replace(row, source_sha256="b"*64)]):
        with pytest.raises(ValueError):
            score_input(invalid)
