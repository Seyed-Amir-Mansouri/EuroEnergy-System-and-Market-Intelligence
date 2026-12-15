from itertools import product

import numpy as np
import pandas as pd
import pytest

from scripts.formation_shortage import TOL, certify, export_bounds, incidence, minimum, registration, schedule_bounds


def test_free_links_reach_the_signed_limit_and_preserve_both_ends():
    links = pd.DataFrame(dict(origin=["B", "B"], destination=["A", "C"], fixed_trade=[False, True]))
    matrix = incidence(pd.Index(["A", "B", "C"]), links)
    net = np.array([-100., 50., 15.])
    low, high = np.array([-60., 25.]), np.array([4., 25.])
    amount, gap, inside = minimum(net, matrix, low, high)
    assert gap <= TOL and amount == 15
    assert inside.tolist() == [False, True, False]
    adjustable = schedule_bounds(low, high, links.fixed_trade.to_numpy())
    assert adjustable[0].tolist() == [-60., 0.] and adjustable[1].tolist() == [4., 25.]
    # Removing 25 MW of local exports would move 15 MW of shortage to C.
    # Joint adjustment leaves 5 MW unavoidable in B and C together.
    assert minimum(net, matrix, *adjustable)[0] == 5.


@pytest.mark.parametrize("sign", [1., -1.])
def test_optional_schedules_do_not_reverse_or_change_aggregate_supply(sign):
    links = np.array([[sign], [-sign]])
    fixed = np.array([12.*sign])
    limits = schedule_bounds(fixed, fixed, np.array([True]))
    assert tuple(v.item() for v in limits) == tuple(sorted((0., 12.*sign)))
    assert minimum(np.array([0., -30.]), links, fixed, fixed)[0] == 12.
    assert minimum(np.array([0., -30.]), links, *limits)[0] == 0.
    assert minimum(np.array([8., 14.]), links, *limits)[0] == 22.
    assert minimum(np.array([8., -14.]), links, *limits)[0] == 8.


def test_random_three_area_cases_against_exhaustive_cut_enumeration():
    rng = np.random.default_rng(42)
    matrix = np.array([[1., 0., -1.], [-1., 1., 0.], [0., -1., 1.]])
    for _ in range(25):
        net = rng.uniform(-12., 12., 3)
        low = rng.uniform(-7., 4., 3)
        high = low+rng.uniform(0., 5., 3)
        high[2] = low[2]
        cuts = []
        for mask in product((False, True), repeat=3):
            members = np.array(mask)
            signed = matrix[members].sum(axis=0)
            cuts.append(net[members].sum()+np.minimum(signed*low, signed*high).sum())
        amount, gap, _ = minimum(net, matrix, low, high)
        assert amount == pytest.approx(max(cuts)) and gap <= TOL


def test_reject_invalid_geometry_or_a_false_certificate():
    links = pd.DataFrame(dict(origin=["A"], destination=["B"], fixed_trade=[False]))
    with pytest.raises(ValueError, match="incidence"):
        incidence(pd.Index(["A", "C"]), links)
    matrix = incidence(pd.Index(["A", "B"]), links)
    net, low, high = np.array([-8., 9.]), np.array([-5.]), np.array([5.])
    with pytest.raises(ValueError, match="Infeasible"):
        certify(net, matrix, low, high, np.array([8.]), np.array([False, True]))
    with pytest.raises(ValueError, match="Uncertified"):
        certify(net, matrix, low, high, np.array([5.]), np.array([True, True]))
    with pytest.raises(ValueError, match="Inconsistent"):
        schedule_bounds(low, high, np.array([True]))
    with pytest.raises(ValueError, match="Invalid transport"):
        minimum(net, matrix, high, low)


def test_registered_accounting_scope_excludes_trials_and_march_from_regression():
    plan = registration()
    assert plan["separate"] == "march" and "march" not in plan["regression"]
    assert len(plan["regression"]) == 5 and plan["geometries"] == ["joint", "national-eur"]


def test_gross_fixed_exports_can_exceed_net_relief_when_the_area_also_imports():
    # A imports 9 MW from B and sends 10 MW to C. Its local deficit is 8 MW.
    areas = pd.Index(["A", "B", "C"])
    matrix = np.array([[-1., 1.], [1., 0.], [0., -1.]])
    net = np.array([7., -9., 4.])
    schedules = np.array([9., 10.])
    fixed = np.array([True, True])
    amount, _, cut = minimum(net, matrix, schedules, schedules)
    parts = export_bounds(areas, matrix, fixed, net, schedules, schedules, cut, [set(), set(), set()])
    assert amount == 8.
    assert parts == {"A": dict(minimum_mw=8., net_export_relief_mw=1., gross_export_relief_mw=8.)}
    optional, _, _ = minimum(net, matrix, *schedule_bounds(schedules, schedules, fixed))
    # C must still receive at least 4 MW to avoid its own shortfall.
    assert amount-optional == 6.
