"""Preserve monthly publication evidence and bound the separate document-creation experiment."""

import json
from pathlib import Path

import pandas as pd
import pytest

from euroenergy.zone_outage_audit import CLOCK, DAY, active
from euroenergy.zone_outage_revisions import JOBS, displaced_history, requests_for


def test_a80_queries_cover_only_the_five_unresolved_italian_outages():
    first = requests_for(False)
    pages = requests_for(True)
    assert {q["mRID"] for q in first.values()} == set(JOBS)
    assert {q["offset"] for q in pages.values()} == {0, 200}
    assert all(q["documentType"] == "A80" and q["periodStart"] == "202601010000"
               and q["periodEnd"] == "202701010000" for q in [*first.values(), *pages.values()])
    assert all(JOBS[q["mRID"]] == "IT-North" for q in pages.values())


def test_creation_cannot_introduce_mw_or_displace_before_the_full_second():
    day = CLOCK[0]
    history = pd.DataFrame([dict(instance_code="instance", version=1, published_at_utc=day-3*DAY, status="Active")])
    rows = history.assign(segment_start_utc=day, segment_end_utc=day+2*DAY)
    doc = dict(instance_code="instance", version=2, created_utc=day-DAY,
               outage_start_utc=day+10*DAY, outage_end_utc=day+20*DAY)
    test = displaced_history(history, [doc])
    assert len(history) == 1
    assert len(active(rows, test, day, "previous_midnight")) == 1
    assert active(rows, test, day+DAY, "previous_midnight").empty
    with pytest.raises(ValueError, match="overlaps"):
        displaced_history(history, [{**doc, "outage_start_utc": day}])


def test_adjacent_archive_and_creation_effects_remain_separate():
    report = json.loads(Path("docs/benchmarks/march-2026-zone-outage-revisions.json").read_bytes())
    assert report["forecast_eligible"] is False
    assert report["notices"] == 1329 and report["only_superseded_in_six"] == 5
    assert report["six_month_versions"] - report["march_versions"] == 336
    assert len(report["missing_prefixes"]) == 14 and len(report["missing_prefixes_applied"]) == 9
    api = report["api"]
    assert api["matched_versions"] == 127 and api["additional_versions"] == 97
    assert api["monthly_segments_checked"] == 408 and api["numbers_still_missing_in_targeted_sequences"] == 0
    assert set(api["details"]) == set(JOBS)
    cases = report["cases"]
    assert cases["six_months"]["difference_mwh"] == -99940.
    assert cases["creation_sensitivity"]["difference_mwh"] == -40405.7
    for label, earlier in (("six_months", "march"), ("creation_sensitivity", "six_months")):
        old, revised = cases[earlier], cases[label]
        assert revised["combined_restriction_mwh"]-old["combined_restriction_mwh"] == pytest.approx(revised["difference_mwh"])
        assert revised["changed_zone_quarters"] > 0
        assert revised["avoided_double_count_mwh"] == 0.
