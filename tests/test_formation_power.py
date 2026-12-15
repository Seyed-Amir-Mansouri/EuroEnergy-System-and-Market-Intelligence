import numpy as np
import pytest

from scripts.formation_power import simulations


def test_synthetic_stress_keeps_five_pairs_pooled_and_never_licenses_a_trial():
    control = np.array([4., 7., 8., 20., 25.])
    result = simulations(control, control, trials=2)
    assert result["status"] == "inconclusive" and result["use"] == "synthetic_sensitivity_only"
    assert result["bootstrap_draws"] == 20000 and result["observed_residual_sd"] == 0.
    assert result["scenarios"]["0.00_independent"]["positive_lower_fraction"] == 0.
    assert result["scenarios"]["0.15_independent"]["positive_lower_fraction"] == 1.
    with pytest.raises(ValueError, match="five finite"):
        simulations(control[:-1], control, trials=1)


def test_no_clipping_invalid_synthetic_losses():
    control = np.array([1., 1., 1., 1., 1.])
    model = np.array([0., 0., 0., 0., 10.])
    result = simulations(control, model, trials=1)
    assert result == {"status": "inconclusive", "reason": "negative synthetic loss"}
