from datetime import datetime, timedelta, timezone

import pytest

from scripts.formation_calendar import (BIDDING_ZONE_EIC, NORWAY, SWEDEN, analyze, check_prior_intervals,
                                        component_calendar, design, local_day_slices)


def test_all_component_boundaries_keep_both_panels_out_of_prior_inputs():
    report = analyze()
    weeks = report["weeks"]
    assert report["trial_eligible"] is report["integrated_access"] is False
    assert len(weeks) == 12 and report["scheduled_quarters"] == 8064
    assert report["planned_cells"] == dict(price=306432, spread=137088, trade=217728)
    assert report["prior_price_cells"] == dict(inherited_swedish=32256, additional_norwegian=40320)
    assert report["reserved_in_whole_day_requests_per_zone"] == {"integrated": 40, "components": 1104}
    assert weeks["2027-01-04"]["prior_start_utc"] == "2026-12-28T00:00:00Z"
    assert weeks["2027-12-20"]["evidence_deadline_utc"] == "2028-01-26T12:00:00Z"
    for week in weeks.values():
        slices = week["nordic_calibration_slices"]
        assert sum(d["calibration_quarters"] for d in slices) == 672
        assert all(d["calibration_quarters"]+d["exclude_before"]+d["exclude_after"] == d["source_day_quarters"]
                   for d in slices)
        assert all(a["use_end_exclusive_utc"] == b["use_start_utc"] for a, b in zip(slices, slices[1:]))
    autumn = weeks["2027-11-01"]["nordic_calibration_slices"]
    assert [r["source_day_quarters"] for r in autumn] == [96]*6+[100, 96]


def test_clocks_include_short_sunday_and_reject_overlap():
    start = datetime(2026, 3, 23, tzinfo=timezone.utc)
    stop = start+timedelta(days=7)
    days = local_day_slices(start, stop, "Europe/Oslo", {})
    assert days[6]["source_day_quarters"] == 92
    assert days[-1]["calibration_quarters"] == 8
    with pytest.raises(ValueError, match="Reserved"):
        local_day_slices(start, stop, "Europe/Oslo", {"other": (stop-timedelta(minutes=15), stop)})
    bad = design()
    bad["weeks"][0]["panel"] = "integrated"
    with pytest.raises(ValueError):
        component_calendar(bad)


def interval(z):
    return dict(zone=z, eic=BIDDING_ZONE_EIC[z], start_utc="2027-02-08T00:00Z",
                end_exclusive_utc="2027-02-15T00:00Z", native_minutes=15, unit="EUR/MWh",
                sequence="unnumbered", document_type="A44", contract="A01")


def test_only_exact_metadata_can_pass_and_never_grants_access():
    rows = [interval(z) for z in SWEDEN+NORWAY]
    first = rows.pop(0)
    rows += [dict(first, end_exclusive_utc="2027-02-12T00:00Z"), dict(first, start_utc="2027-02-12T00:00Z")]
    result = check_prior_intervals("2027-02-15", "candidate", rows)
    assert result == dict(cells=6048, metadata_only=True, access_authorized=False)
    assert check_prior_intervals("2027-02-15", "joint", [interval(z) for z in SWEDEN])["cells"] == 2688
    for week, role in (("2027-02-01", "candidate"), ("2027-02-15", "national"), ("2026-04-13", "joint")):
        with pytest.raises(ValueError, match="component hydro"):
            check_prior_intervals(week, role, rows)


@pytest.mark.parametrize("change", [
    {"start_utc": "2027-02-07T23:00Z"}, {"end_exclusive_utc": "2027-02-15T23:00Z"},
    {"start_utc": "2027-02-08T00:15Z"}, {"start_utc": "2027-02-08T00:01Z"},
    {"native_minutes": 60}, {"eic": BIDDING_ZONE_EIC["NO3"]}, {"sequence": "1"},
    {"contract": "A02"}, {"document_type": "A65"}, {"extra": "forbidden"},
])
def test_bad_delivery_metadata_is_rejected(change):
    rows = [interval(z) for z in SWEDEN+NORWAY]
    rows[0].update(change)
    with pytest.raises(ValueError):
        check_prior_intervals("2027-02-15", "candidate", rows)


def test_duplicate_coverage_rejected_even_with_all_required_hours():
    rows = [interval(z) for z in SWEDEN+NORWAY]
    with pytest.raises(ValueError, match="Duplicate"):
        check_prior_intervals("2027-02-15", "candidate", rows+rows[:1])
