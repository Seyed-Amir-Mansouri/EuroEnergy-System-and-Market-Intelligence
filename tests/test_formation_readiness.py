from copy import deepcopy

import pytest

from euroenergy.validation_archive import plan
from scripts.formation_readiness import (CHOICE, WEEKS, calendar_disposition, checked_windows,
                                        describe_models, design, digest, registered)
from scripts.validation_controls import check_lock


def test_lock_deadline_is_exclusive_and_exposure_always_requires_new_dates():
    spec = design()
    cutoff = spec["lock"]["before_utc"]
    early = "2026-12-31T23:59:59Z"
    assert calendar_disposition(spec, early, exposed=False) == "pending_before_deadline"
    assert calendar_disposition(spec, cutoff, exposed=False) == "new_dates_required_missing_lock"
    assert calendar_disposition(spec, cutoff, exposed=False, lock_time=cutoff) == "new_dates_required_late_lock"
    assert calendar_disposition(spec, cutoff, exposed=False, lock_time=early) == "timing_only_requires_review"
    assert calendar_disposition(spec, early, exposed=True, lock_time=early) == "new_dates_required_exposure"
    with pytest.raises(ValueError, match="future"):
        calendar_disposition(spec, early, exposed=False, lock_time=cutoff)
    with pytest.raises(ValueError, match="Unknown exposure"):
        calendar_disposition(spec, early, exposed=None)


def test_historical_references_are_not_a_complete_lock():
    spec = design()
    trees = {k: {"source_sha256": digest(k)} for k in ("controls", "candidate")}
    models, declarations = describe_models(spec, registered(), trees, {"test": 1}, {"test": 2})
    assert set(models) == set(spec["lock"]["roles"])
    fields = spec["lock"]["required_per_candidate"]
    assert models["integrated"]["missing"] == fields and "integrated" not in declarations
    for role in ("national", "joint", "candidate"):
        model = models[role]
        assert model["missing"] == ["sources", "evaluation_code", "access_log"] and not model["locked"]
        for key in ("configuration", "weights"):
            assert model["historical_references"][key] == digest(declarations[role][key])
    assert len({models[r]["historical_references"]["configuration"] for r in declarations}) == 3

    lock = dict(design_sha256=plan()["registration_sha256"], locked_at_utc="2026-12-30T12:00Z",
                outcomes_opened=False, models={k: v["historical_references"] for k, v in models.items()})
    with pytest.raises(ValueError, match="Missing frozen"):
        check_lock(lock)


def test_candidate_history_must_match_each_solved_input_and_sample():
    windows = {key: dict(calibration_start="2026-03-16T00:00Z", start="2026-03-23T00:00Z",
                         end_exclusive="2026-03-30T00:00Z", manifest_sha256="m", comparison_sha256="c")
               for key in WEEKS}
    record = {"windows": {key: dict(comparison_sha256="c", selected_input_sha256="s", role="development")
                          for key in WEEKS}}
    runs = {key: {model: dict(input_sha256="s", all={"prices": 3.}) for model in ("national-eur", "joint", CHOICE)}
            for key in WEEKS}
    ref = {"weeks": {key: dict(start=windows[key]["calibration_start"], end_exclusive=windows[key]["start"],
                               prior_cells=3360, quarters=672, aggregate_input_sha256="s", native_price_sha256="n",
                               ordered_values_sha256="p", scores_sha256=digest({"all": {"prices": 3.}}),
                               checked_sections=["all"]) for key in WEEKS}}
    assert set(checked_windows({"windows": windows}, record, ref, runs)) == set(WEEKS)
    invalid = deepcopy(record)
    invalid["windows"]["july"]["selected_input_sha256"] = "wrong"
    with pytest.raises(ValueError, match="reconstructed"):
        checked_windows({"windows": windows}, invalid, ref, runs)
    runs["july"][CHOICE]["all"]["prices"] += 1
    with pytest.raises(ValueError, match="reconstructed"):
        checked_windows({"windows": windows}, record, ref, runs)
    windows["july"]["calibration_start"] = "2026-04-15T00:00Z"
    windows["july"]["end_exclusive"] = "2026-04-25T00:00Z"
    with pytest.raises(ValueError, match="holdout"):
        checked_windows({"windows": windows}, record, ref, runs)
