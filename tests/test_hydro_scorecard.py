"""Cross-check G04 delivery evidence without requiring the original private archives."""

from math import fsum

import pytest

from scripts.hydro_scorecard import HANDOFF, RESULT, SCORECARD, fingerprint, load, reference, verify_aggregates


def test_full_hydro_receipts_cover_the_frozen_comparison():
    score = load(SCORECARD)
    assert fingerprint(SCORECARD) == "9c18daf3262c3bbe1979604b9170168463706bf8adf041c25f764dd1f8b546fe"
    assert fingerprint(RESULT) == score["primary"] and fingerprint(HANDOFF) == score["trace"]
    primary, handoff = load(RESULT), load(HANDOFF)
    verify_aggregates(primary, handoff)
    assert score["decision"] == primary["decision"] == handoff["decision"]
    assert score["handoff"] == primary["handoff"] == handoff["handoff"]
    assert score["restored"]["matched_days"] == 2293 and score["restored"]["storage_states"] == 141
    assert score["coverage"] == handoff["coverage"] and score["coverage"]["missing"] == 0
    assert score["native"]["terminal_water_value_windows_checked"] == 8794
    assert score["native"]["demand_response_budgets"]["weighted"]["checked_offer_days"] == 173852
    assert not any(score["native"]["market_artificial_mwh"].values())
    assert score["native"]["archive_sha256"] == handoff["roles"]["challenge"]["archive"]
    assert score["native"]["index_sha256"] == handoff["roles"]["control"]["index"]


def test_failed_performance_preserves_reference_and_separate_qualification():
    summary = load(SCORECARD)
    decision, receipt = summary["decision"], summary["handoff"]
    assert decision["threshold_mwh"] < decision["challenge_mwh"] < decision["control_mwh"]
    assert not decision["met"] and decision["selected"] == "control"
    assert decision["qualification"] == "pending" and receipt["activated"] is False
    assert receipt["archive"] == reference()["control_sha256"]
    assert receipt["configuration"] == load(HANDOFF)["roles"]["control"]["configuration"]
    assert receipt["quarters"] == 844224


def test_displacement_and_annual_sensitivity_are_preserved():
    report, trace = load(RESULT), load(HANDOFF)["trace"]
    rows = report["changes"]
    amounts = trace["offsets"]
    assert rows["areas_better"] == 21 and rows["areas_worse"] == 5
    assert rows["period_differences"]["seasonal"]["JJA"]["saved_mwh"] < 0
    assert sum("leave_year_out_improvement_fraction" in r for r in rows["period_differences"]["annual"].values()) == 24
    assert trace["changed_area_quarters"] == sum(sign["quarters"] for area in trace["regional"].values()
                                               for sign in area.values())
    for direction in ("higher", "lower"):
        total = fsum(abs(row[direction]["change_mwh"]) for row in trace["regional"].values())
        assert total == pytest.approx(amounts["gross_"+direction+"_mwh"], rel=0, abs=1e-5)
    assert amounts["system_lower_mwh"]-amounts["system_higher_mwh"] == pytest.approx(
        report["decision"]["saved_mwh"], rel=0, abs=1e-5)


def test_wrong_contributor_or_balanced_substitution_cannot_pass():
    primary, handoff = load(RESULT), load(HANDOFF)
    handoff["trace"]["regional"]["SE01"]["lower"]["contributions_mwh"]["release"]["SE01:HRI"] += 1.
    with pytest.raises(ValueError, match="signed total"):
        verify_aggregates(primary, handoff)
    primary["candidate"]["areas"]["SE01"]["demand_mwh"] -= 1.
    primary["candidate"]["areas"]["SE01"]["generated_mwh"] -= 1.
    with pytest.raises(ValueError, match="changed demand"):
        verify_aggregates(primary, load(HANDOFF))
