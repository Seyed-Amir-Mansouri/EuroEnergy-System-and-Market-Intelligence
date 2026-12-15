from types import SimpleNamespace

import pytest

from scripts import formation_market_timing as timing


REPORT = "e128401ccd186258cc7480d1e6b72530af0551820e9b3790329c0339ffdf2f50"


def test_recheck_all_calendar_rows_without_accessing_any_archive():
    record = timing.verified(timing.BENCH/"formation-market-timing-v1.json", REPORT)
    assert record["trial_access"] is record["d22_checkpoint_registered"] is record["replacement_approved"] is False
    assert record["british_controls"]["component_demand_half_hours"] == 4032
    assert record["british_controls"]["observed_overlap"] == 432
    assert round(record["british_controls"]["indo_vs_nd_mae_mw"], 2) == 93.09
    assert record["italian_joint"]["full_month_integrated_quarters_per_zone"] == 8064
    spec = timing.design()
    bounds = timing.registered(spec)
    integrated = {w["start_utc"]: bounds[w["start_utc"]] for w in spec["weeks"] if w["panel"] == "integrated"}
    components = timing.component_calendar(spec)["weeks"]
    assert record["weeks"].keys() == components.keys()
    for key, w in components.items():
        row = timing.calendar_week(*bounds[key], timing.stamp(w["evidence_deadline_utc"]), integrated)
        assert row == record["weeks"][key]
        assert row["gb_native_half_hours"] == 336
        assert list(row["reserved_integrated_quarters_in_full_month"].values()) == [672]
        assert row["days_from_example_to_evidence_deadline"] in (8, 9)


def test_london_settlement_dates_include_the_last_two_summer_half_hours():
    rows = timing.verified(timing.BENCH/"formation-market-timing-v1.json", REPORT)["weeks"]
    assert rows["2027-01-04"]["gb_last_settlement_date"] == "2027-01-10"
    assert rows["2027-01-04"]["illustrative_d22_noon_utc"] == "2027-02-01T12:00:00Z"
    assert rows["2027-07-05"]["gb_last_settlement_date"] == "2027-07-12"
    assert rows["2027-07-05"]["illustrative_d22_noon_utc"] == "2027-08-03T12:00:00Z"


def test_recheck_conclusions_after_a_source_adapter_change(monkeypatch):
    a, b = timing.registered(timing.design())["2027-01-04"]
    deadline = timing.stamp("2027-02-10T12:00Z")
    monkeypatch.setattr(timing, "replay_downloads", lambda *_: [SimpleNamespace(url=timing.GB_DEMAND_URL)])
    with pytest.raises(ValueError, match="GB adapter"):
        timing.calendar_week(a, b, deadline, {})
    monkeypatch.setattr(timing, "replay_downloads", lambda *_: [])
    monkeypatch.setattr(timing, "_months", lambda _: [1])
    with pytest.raises(ValueError, match="Terna support"):
        timing.calendar_week(a, b, deadline, {})
