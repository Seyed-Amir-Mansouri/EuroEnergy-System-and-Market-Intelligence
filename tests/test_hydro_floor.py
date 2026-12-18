"""State-dependent G04 reserve roundoff must follow actual carryover."""

import numpy as np
import pytest

from scripts.hydro_floor import FLOOR, effective, verify_floor


def test_reconcile_only_at_current_state_without_changing_carry_or_reserve():
    floor = np.array([[10., 4.], [10., 4.]])
    fields = dict(maximum_energy_mwh=np.full((2, 2), 20.), inflow_mw=np.zeros((2, 2)),
                  charge_limit_mw=np.zeros((2, 2)))
    eff = np.ones(2)
    initial = np.array([10.-1.4e-7, 5.])
    control, zero = effective(floor, fields, np.array([12., 5.]), eff)
    current, adjustment = effective(floor, fields, initial, eff)
    assert zero == 0 and np.array_equal(floor, control) and floor[0, 0] == 10.
    assert 1.4e-7 <= adjustment < 1.41e-7 and initial[0] == 10.-1.4e-7
    assert (current[:, 0] <= initial[0]).all() and (current[:, 1] == 4.).all()
    q = {**fields, "initial_mwh": initial, FLOOR: current}
    assert verify_floor(floor, q, eff) == adjustment
    with pytest.raises(ValueError, match="Different reserve"):
        verify_floor(floor, {**q, FLOOR: control}, eff)


def test_native_roundoff_does_not_make_material_shortages_reachable():
    floor = np.array([[20.]])
    q = dict(maximum_energy_mwh=np.array([[21.]]), inflow_mw=np.array([[4.]]),
             charge_limit_mw=np.array([[8.]]))
    result, adjustment = effective(floor, q, np.array([17.]), np.array([.5]))
    assert result[0, 0] == 20. and adjustment == 0
