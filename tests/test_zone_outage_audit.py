"""Audit unavailable capacity independently of forecasts and price outcomes."""

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from euroenergy.zone_outage_audit import CLOCK, DAY, ZONES, active, identify, integrate, versions


def test_restrictions_use_partial_quarters_and_never_add_a_parent_twice():
    day = CLOCK[0]
    plant = {"capacity_mw": 150., "units": {"a": {"capacity_mw": 100.}, "b": {"capacity_mw": 50.}}}
    def segment(start, end, unit, cap):
        return day+pd.Timedelta(minutes=start), day+pd.Timedelta(minutes=end), unit, cap

    values = integrate(day, plant, [segment(-10, 10, "a", 50.), segment(5, 15, "a", 20.),
                                    segment(10, 30, "b", 20.), segment(5, 15, None, 50.)])
    # Three five-minute blocks, 50, 100, 110 MW. Unit constraints alone give 50, 80, 110 MW.
    assert values[0] == pytest.approx([260/3, 200/3, 80.])
    assert values[1] == pytest.approx([30., 0., 30.])
    assert not values[2:].any()
    with pytest.raises(ValueError):
        integrate(day, plant, [segment(0, 15, "b", 55.)])


def test_late_cancellation_and_superseded_records_change_the_selected_version():
    day = CLOCK[0]
    base = dict(instance_code="first", version=1, asset_code="u", AssetType="GENERATION", zone="NO2",
                production_type="Hydro Water Reservoir", outage_type="planned", status="Active",
                published_at_utc=day-DAY, outage_start_utc=day, outage_end_utc=day+DAY, OldVersion="true",
                segment_start_utc=day, segment_end_utc=day+DAY)
    cancel = {**base, "version": 2, "OldVersion": "false", "status": "Cancelled", "published_at_utc": day}
    only_old = {**base, "instance_code": "second"}
    rows = pd.DataFrame([cancel, only_old, base])
    history = versions(rows)
    assert len(active(rows, history, day, "previous_midnight")) == 2
    assert len(active(rows, history, day, "latest_in_archive")) == 1
    assert active(rows, history, day, "current_flag_only").empty
    with pytest.raises(ValueError, match="Conflicting"):
        versions(pd.DataFrame([base, {**cancel, "published_at_utc": day-2*DAY}]))
    with pytest.raises(ValueError, match="Conflicting"):
        versions(pd.DataFrame([base, {**base, "zone": "NO3"}]))


def test_typed_asset_identity_checks_zone_technology_and_mw():
    data = {"capacity_mw": 100., "technology": "B12"}
    table = {("GENERATION", "x"): ("NO2", "p", data)}
    row = dict(AssetType="GENERATION", asset_code="x", zone="NO2", production_type="Hydro Water Reservoir",
               available_capacity_mw=90.)
    for change, expected in (({}, "matched"), ({"zone": "NO5"}, "zone_conflict"),
                             ({"AssetType": ""}, "missing_type_or_id"), ({"AssetType": "PRODUCTION"}, "absent_from_register"),
                             ({"production_type": "Solar"}, "technology_conflict"),
                             ({"available_capacity_mw": 101.}, "exceeds_rating")):
        assert identify(SimpleNamespace(**{**row, **change}), [table]*3) == expected
    assert identify(SimpleNamespace(**row), [table, table, {}]) == "unreconciled"


def test_restriction_exposure_and_gaps_are_reproducible():
    result = json.loads(Path("docs/benchmarks/march-2026-zone-outage-audit.json").read_bytes())
    assert result["forecast_eligible"] is False and result["quarters"] == 672
    assert result["only_old_versions"] == 59 and result["notices"] == 1329
    cases = result["cases"]
    for row in cases.values():
        assert sum(row["by_evidence"].values()) == row["asset_keys"]
        assert set(row["by_zone_mwh"]) == set(ZONES)
        assert np.isclose(sum(row["by_zone_mwh"].values()), row["combined_restriction_mwh"], rtol=0., atol=1e-5)
        assert row["avoided_double_count_mwh"] == pytest.approx(
            row["unit_restriction_mwh"]+row["facility_restriction_mwh"]-row["combined_restriction_mwh"], abs=1e-6)
    assert cases["latest_in_archive"]["avoided_double_count_mwh"] == 6710.
    assert cases["previous_midnight"]["by_evidence"]["matched"] == 74
    assert cases["current_flag_only"]["by_evidence"]["matched"] == 79
