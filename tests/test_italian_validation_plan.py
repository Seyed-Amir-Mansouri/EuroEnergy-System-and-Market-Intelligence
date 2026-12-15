import json

import pandas as pd
import pytest

from euroenergy.independent_prices import _requests
from euroenergy.italian_panel_audit import missing
from euroenergy.italian_validation_plan import PIN, PLAN, may_inputs, read_italian_plan


def test_new_validation_requests_are_disjoint_from_sealed_delivery_and_prior_studies():
    study = read_italian_plan()
    assert set(study["windows"]) == {"may", "late_november"}
    assert study["comparison"]["cases"] == ["reference", "geography", "combined"]
    assert study["forecast_eligible"] is False
    for kind, expected in (("prices", 76), ("italian-capacity", 32)):
        requests = list(_requests(study, kind))
        assert len(requests) == expected
        for name, _, query in requests:
            start, end = [pd.to_datetime(query[k], format="%Y%m%d%H%M", utc=True) for k in ("periodStart", "periodEnd")]
            assert start >= pd.Timestamp("2026-05-11T00:00Z")
            assert start == pd.Timestamp(study["windows"][name]["calibration_start"])
            assert end == start+pd.Timedelta(days=14)


def test_changed_validation_selection_fails_closed(tmp_path):
    changed = json.loads(PLAN.read_bytes())
    changed["windows"]["may"]["start"] = "2026-05-25T00:00Z"
    path = tmp_path/"changed.json"
    path.write_text(json.dumps(changed), encoding="utf-8")
    with pytest.raises(ValueError, match="Different benchmark"):
        read_italian_plan(path)


def test_only_may_is_eligible_for_replay_even_with_an_intact_two_window_plan(tmp_path):
    study, loader, pin = may_inputs()
    assert pin == PIN and list(study["windows"]) == ["may"]
    assert len(read_italian_plan()["windows"]) == 2
    clock = pd.date_range("2026-11-16", periods=1344, freq="15min", tz="UTC")
    with pytest.raises(ValueError):
        loader(tmp_path, clock, clock[672])


def test_price_gaps_exclude_wrong_sequence_and_report_exclusive_end():
    clock = pd.date_range("2026-11-20T23:00Z", periods=96, freq="15min")

    def period(n, begin, end):
        tag = "classificationSequence_AttributeInstanceComponent.position"
        return f"""<TimeSeries><{tag}>{n}</{tag}><Period><timeInterval>
        <start>{clock[begin].isoformat()}</start><end>{clock[end].isoformat()}</end>
        </timeInterval><resolution>PT15M</resolution></Period></TimeSeries>"""

    first = period(1, 0, 20)
    second = period(2, 0, 95)
    assert missing("<doc>"+first+second+"</doc>", "DE-LU", clock) == [
        [clock[20].isoformat(), (clock[-1]+pd.Timedelta(minutes=15)).isoformat()]]
    with pytest.raises(ValueError, match="Overlapping"):
        missing("<doc>"+first+first+"</doc>", "AT", clock)
    with pytest.raises(ValueError, match="Invalid period"):
        missing("<doc>"+first.replace("PT15M", "PT60M")+"</doc>", "AT", clock)
