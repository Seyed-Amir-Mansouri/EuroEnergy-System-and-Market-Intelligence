import json
from pathlib import Path

import pytest

from euroenergy.italian_scale import eligible, reference, scale_check


def sample(mw, zone="IT-North"):
    return {zone: {"id": dict(capacity_mw=mw, units={"a": dict(capacity_mw=mw, technology="B04")},
                             technology="B04", duplicate_unit_rows=0, voltage_kv=380)}}


def test_internally_matching_scale_error_is_quarantined_without_rescaling():
    march = sample(938.)
    november = sample(938000.)
    result = scale_check(november, march, 145895.)
    assert result["quarantine"] and result["internally_consistent_1000_times_march"] == 1
    assert result["exceeding_reference_alone"] == 1
    assert not scale_check(march, march, 145895.)["quarantine"]
    screened = eligible(november | sample(200., "NO1"), {"IT"})
    assert screened["IT-North"] == {} and screened["NO1"]["id"]["capacity_mw"] == 200.
    assert november["IT-North"]["id"]["capacity_mw"] == 938000.


def test_national_check_aggregates_small_records_and_requires_positive_reference(tmp_path):
    panel = sample(110.)
    panel["IT-North"]["another"] = sample(120.)["IT-North"]["id"]
    result = scale_check(panel, {}, 200.)
    assert result["quarantine"] and not result["exceeding_reference_alone"]
    for mw in (0., float("inf"), float("nan")):
        with pytest.raises(ValueError, match="scale reference"):
            scale_check(panel, {}, mw)
    (tmp_path/"receipt.json").write_text("{}")
    with pytest.raises(ValueError, match="Terna capacity"):
        reference(tmp_path)


def test_published_inventory_excludes_quarantined_mw_and_locations():
    index = json.loads(Path("data/independent-generation-registers-2026.json").read_bytes())
    report = json.loads(Path("docs/benchmarks/source-inventory-independent-configuration-2026.json").read_bytes())
    assert report["records"] == report["unchanged_records"]+252 == 16333
    assert report["forecast_eligible_records"] == 0
    data = report["extension"]
    assert data["italian_reference"]["compared_regions"] == 20
    assert data["italian_reference"]["maximum_rounding_difference_mw"] <= .05
    assert data["italian_scale_checks"]["2026-11-02"]["exactly_1000_times_march"] == 65
    assert len(index["italian_quarantined_dates"]) == 6
    for name, result in data["windows"].items():
        if name in {"august", "november"}:
            assert result["excluded_countries"] == ["IT"]
            assert result["italian_locations"] is result["candidate_bus_checks"]["IT"] is None
            assert result["screened_opening_comparison"]["march"]["target"] < result["raw_opening_comparison"]["march"]["target"]
        else:
            assert not result["excluded_countries"] and result["italian_locations"]["candidates"]["facilities"] > 0
        expected = sum(area["stable"]["reconciled_mw"] for zone, area in result["raw_by_zone"].items()
                       if zone[:2] not in result["excluded_countries"])
        assert result["screened_stable"]["reconciled_mw"] == pytest.approx(expected)
        assert result["candidate_bus_checks"]["NO"]["candidate_facilities"] == 39
