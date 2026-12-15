import json

import pytest

from scripts import validation_scorecard as scorecard
from scripts.register_validation import SEASONS
from scripts.validation_controls import paired_uncertainty


def synthetic():
    return {s: [(10., 8.), (5., 4.), (20., 16.)] for s in SEASONS}


def test_paired_resampling_preserves_proportions_and_annual_season_weights():
    paired = synthetic()
    result = paired_uncertainty(paired, independent_blocks=True)
    assert result["positive_lower_bound"] and result["interval"] == pytest.approx([.20, .20])
    paired["winter"] = [(10., 20.)]*9
    paired["spring"] = paired["summer"] = paired["autumn"] = [(10., 10.)]*3
    result = paired_uncertainty(paired, independent_blocks=True)
    assert not result["positive_lower_bound"] and result["interval"] == pytest.approx([-.25, -.25])


def test_insufficient_blocks_unverified_independence_or_near_zero_control_withhold_claims():
    paired = synthetic()
    assert paired_uncertainty(paired, independent_blocks=False)["status"] == "inconclusive"
    paired["winter"].pop()
    assert paired_uncertainty(paired, independent_blocks=True)["status"] == "inconclusive"
    assert paired_uncertainty(dict.fromkeys(SEASONS, [(0., .1)]*3),
                              independent_blocks=True)["reason"] == "near-zero control"
    paired["winter"].append((1., float("nan")))
    with pytest.raises(ValueError):
        paired_uncertainty(paired, independent_blocks=True)


def test_versioned_scorecard_offline_consistency_and_no_promotion():
    saved = json.loads((scorecard.BENCH/"validation-scorecard-v1.json").read_bytes())
    checks = saved.pop("verified_local_checks")
    assert set(checks) == {"historical_rebuilds", "capture_integrity", "exposure_inventory",
                           "site_energy_and_cashflows"}
    assert scorecard.evidence() == saved
    assert saved["protected_forecast"]["holdout"] == "sealed"
    assert saved["protected_forecast"]["scored_quarters"] == 0
    assert saved["field_coverage"]["count"] == 120
    assert saved["field_coverage"]["by_use"]["blocked"] == 40
    assert not saved["pilot_release"] and not saved["study"]["promotion"]
    assert not saved["commercial_qualification"] and saved["investment"]["recommendation"] is None
    assert saved["commissioning"]["unique_intervals"] == {"A44": 384, "A65": 384}
    assert saved["commissioning"]["cycles"] == 2


def test_source_coverage_edit_and_reuse_of_existing_output_fail(tmp_path):
    with pytest.raises(ValueError, match="inventory"):
        scorecard.coverage(scorecard.normalized(scorecard.DATA/"fields-v1.csv").replace(b"blocked", b"allowed"))
    with pytest.raises(ValueError, match="fresh"):
        scorecard.reproduce(tmp_path)
