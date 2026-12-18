"""Confirm the recorded G04 baseline against the original independent duration report."""

import pytest

from scripts.verify_hydro_reference import GAPS, reference


def test_recover_reference_and_regional_denominators():
    report = reference()
    rows = report["areas"]
    assert report["quarters"] == 844224
    assert len(rows) == 120 and len(report["storage"]) == 141
    assert sum(row["shortage_hours"] > 0 for row in rows.values()) == 32
    assert report["system_hours"] == 42322.25
    assert sum(row["shortage_hours"] for row in rows.values()) == 50093
    assert sorted(rows, key=lambda a: -rows[a]["unmet_mwh"])[:3] == ["SE01", "NOS3", "PT00"]
    assert sum(row[k] for row in rows.values() for k in GAPS) == pytest.approx(
        report["unserved_mwh"], rel=0, abs=1e-5)
    assert report["threshold_mwh"] == report["unserved_mwh"]/2
