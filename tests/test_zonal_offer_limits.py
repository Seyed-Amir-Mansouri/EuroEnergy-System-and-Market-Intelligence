import numpy as np
import pandas as pd
import pytest

from euroenergy import zonal_offer_limits as limits


def test_constant_restriction_not_double_counted_and_partial_release_restores_capacity():
    production = pd.Series(100., index=limits.PRIOR)
    restriction = pd.Series(45., index=limits.FULL)
    restriction.loc[limits.CLOCK[:2]] = [0., 200.]
    corrected, stats = limits.limits(production, restriction)
    assert np.allclose(corrected.iloc[2:], 110.)
    assert np.allclose(corrected.iloc[:2], [155., 0.])
    assert stats["restricted_above_gross_quarters"] == 1
    assert np.isclose(stats["increase_mwh"], 45/4)
    assert np.isclose(stats["decrease_mwh"], 110/4)


def test_gross_calibration_uses_same_quarter_and_rejects_study_values():
    production = pd.Series(100., index=limits.PRIOR)
    production.iloc[0] = 50.
    restriction = pd.Series(0., index=limits.FULL)
    restriction.iloc[0] = 70.
    corrected, stats = limits.limits(production, restriction)
    assert np.allclose(corrected, 125.) and stats["gross_peak_mw"] == 125.
    for invalid in [pd.Series(100., index=limits.CLOCK), production*0, production*(-1), production*np.nan]:
        with pytest.raises(ValueError):
            limits.limits(invalid, restriction)
    with pytest.raises(ValueError):
        limits.limits(production, restriction.iloc[:-1])


def test_late_facility_excluded_from_both_sides_of_paired_analysis(monkeypatch):
    def group(rows, history, panels, clock):
        day = clock[0]
        return {(day, "IT-North", k): [(day, day+limits.DAY, None, 0.)] for k in ("old", "new")}, {"matched": 2}

    monkeypatch.setattr(limits, "eligible", group)
    rating = {"effective_date": "2025-01-01", "capacity_mw": 20., "technology": "B04"}
    panels = [{"IT-North": {"old": rating, "new": dict(rating, effective_date="2026-03-21")}}]
    for clock in (limits.PRIOR, limits.CLOCK):
        frame, report = limits.by_technology(None, None, panels, clock)
        assert frame.sum().sum() == 20*96
        assert report["excluded_late_ratings_mwh"] == {"IT-North/new": 480.}
        with pytest.raises(ValueError, match="verified zonal"):
            limits.by_technology(None, None, panels, clock, reference={"quarterly_sha256": "bad"})
