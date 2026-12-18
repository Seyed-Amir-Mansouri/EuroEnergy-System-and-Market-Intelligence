"""The registered G04 challenge can only add the selected reservoir objective."""

import json

import numpy as np
import pytest

from scripts.hydro_chronology import bound_totals, match
from scripts.hydro_decision import decision, periods
from scripts.hydro_reference import HARD
from scripts.hydro_replay import PENALTIES, TARGETS, VALUES, extend, location, objective


def curves():
    return {str(year): {f"r{i}": (np.array([31., 30.]), np.array([0., i+1.])) for i in range(7)}
            for year in (2026, 2028, 2030, 2035, 2040, 2050)}


@pytest.mark.parametrize("role", ["soft_stock", "water_value"])
def test_objective_only_extends_frozen_inputs(role):
    raw = b'{"value":1.000, "profiles":{"example":[1.2, 1.0]}}\r\n'
    policies = objective(curves(), role)
    updated = extend(raw, policies)
    assert updated.startswith(raw[:-3]+b",") and updated.endswith(b"}\r\n")
    assert json.loads(updated) == {**json.loads(raw), **policies}
    if role == "soft_stock":
        assert set(policies) == {TARGETS, PENALTIES}
        assert set(policies[PENALTIES].values()) == {30.}
        assert all(set(policies[PENALTIES]) == set(row) for row in policies[TARGETS].values())
        assert policies[TARGETS]["2028"]["r3"] == [0., 4.]
    else:
        assert set(policies) == {VALUES}
        assert policies[VALUES]["2028"]["r3"] == [31., 30.]
    with pytest.raises(ValueError, match="Existing policy"):
        extend(updated, policies)


def test_refuse_partial_target_implicit_minimum_relaxation_or_other_policy():
    bad = curves()
    del bad["2040"]["r0"]
    with pytest.raises(ValueError, match="Partial"):
        objective(bad, "soft_stock")
    with pytest.raises(ValueError, match="Unknown"):
        objective(curves(), "combined")
    with pytest.raises(ValueError):
        location("../other")


def test_match_uses_all_lookahead_and_only_state_dependent_roundoff():
    q = {key: np.zeros((192, 1)) for key in HARD}
    q["initial_mwh"] = np.zeros(1)
    eff = np.ones(1)
    floor = q["minimum_energy_mwh"]
    assert not any(match(q, q, floor, eff).values())
    with pytest.raises(ValueError, match="Different physical"):
        changed = q["demand"].copy()
        changed[-1] += 1
        match(q, {**q, "demand": changed}, floor, eff)
    with pytest.raises(ValueError, match="Different reserve"):
        match(q, {**q, "minimum_energy_mwh": floor+.01}, floor, eff)


def test_simultaneous_bounds_report_both_orders_without_double_counting():
    totals = bound_totals(np.array([[4., 8., 12., 20.]]), 7.)
    assert totals["transmission_at_rated_mwh"] == 1.
    assert totals["transmission_given_stock_mwh"] == 2.
    assert totals["stock_given_network_mwh"] == 3.
    assert totals["stock_unconstrained_mwh"] == 2.
    assert totals["residual_mwh"] == 2.
    with pytest.raises(ValueError):
        bound_totals(np.array([[4., 8., 12., 20.]]), 4.)


def test_frozen_threshold_uses_unrounded_energy():
    source = 69563932.71094006
    half = source/2
    assert decision(source, half, half)["selected"] == "challenge"
    assert decision(source, np.nextafter(half, np.inf), half)["selected"] == "control"
    with pytest.raises(ValueError, match="denominator"):
        decision(source, half, round(half))
    with pytest.raises(ValueError):
        decision(source, float("nan"), half)


def test_annual_sensitivity_excludes_partial_year_from_omissions():
    def report(initial, first):
        return dict(unserved_mwh=initial+first, seasonal={}, annual={
            "2026": dict(system_hours=1, days=28, unmet_mwh=initial),
            "2027": dict(system_hours=2, days=365, unmet_mwh=first)})
    years = periods(report(2, 8), report(1, 9))["annual"]
    assert "leave_year_out_improvement_fraction" not in years["2026"]
    assert years["2027"]["leave_year_out_improvement_fraction"] == .5
    assert years["2027"]["saved_mwh"] == -1
