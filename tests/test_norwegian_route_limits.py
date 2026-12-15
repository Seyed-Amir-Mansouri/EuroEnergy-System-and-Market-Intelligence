from copy import deepcopy

import numpy as np
import pandas as pd
import pytest
from scipy import sparse
from scipy.optimize import linprog

from euroenergy.grid import Grid
from euroenergy.norwegian_route_limits import CASE, CASES, _alternate, _check_repeat, _floor
from euroenergy.norwegian_routes import DOMESTIC


def test_reproduction_tolerates_elapsed_time_only():
    meta = {"runs": {label: {"grid_seconds": 1., "sha256": "abc"} for label in CASES}}
    repeat = deepcopy(meta)
    repeat["runs"][CASE]["grid_seconds"] = 20
    _check_repeat(meta, repeat)
    repeat["runs"][CASE]["sha256"] = "def"
    with pytest.raises(ValueError, match="different|Different"):
        _check_repeat(meta, repeat)
    repeat["runs"][CASE]["grid_seconds"] = float("nan")
    with pytest.raises(ValueError, match="runtime"):
        _check_repeat(meta, repeat)


@pytest.mark.parametrize("fix", [False, True])
def test_closed_form_floor_against_separate_dispatch_lp(fix):
    rng = np.random.default_rng(16)
    capacity = np.array([4., 7., 13.])
    target = rng.uniform(-20, 20, (18, 3))
    feasible = rng.uniform(-1, 1, (18, 3)) * capacity
    net = feasible.sum(axis=1)
    result = _floor(target, capacity, net, (0, feasible[:, 0]) if fix else None)
    a = np.eye(3)
    for i, t in enumerate(target):
        bounds = [(-c, c) for c in capacity] + [(0, None)] * 3
        if fix:
            bounds[0] = (feasible[i, 0], feasible[i, 0])
        problem = linprog([0]*3 + [1]*3, np.block([[a, -a], [-a, -a]]), np.r_[t, -t],
                          [[1]*3 + [0]*3], [net[i]], bounds=bounds)
        assert problem.success and result[i] == pytest.approx(problem.fun)
    with pytest.raises(ValueError, match="national"):
        _floor(target, capacity, net + 100)


def test_tied_paths_respect_converter_priority_and_stay_on_optimal_face():
    buses = pd.DataFrame(index=["a", "b", "exterior"])
    branches = pd.DataFrame({
        "bus0": ["a", "exterior", "exterior", "exterior"],
        "bus1": ["b", "a", "b", "a"], "rating_mw": [50., 4., 10., 10.],
        "kind": ["lines", "boundary", "boundary", "boundary"],
        "susceptance_mw": [1000., np.nan, np.nan, np.nan],
    }, index=["cut", "limited", "ac", "dc"])
    grid = Grid(buses, branches, {})
    power = np.array([[0, -10., 10.], [0., 0, 0], [0., 0, 0], [0., 10., 0.]])
    anchor = sparse.eye(4, format="csc")[1:], np.array([10., 0., 0.])
    mask, cut = np.array([True, False, True]), pd.Series({"cut": 1})
    dc, ac = _alternate(grid, power, anchor, 12., mask, cut)
    assert dc[0] == "protect_dc" and ac[0] == "protect_ac"
    assert dc[1][DOMESTIC] == pytest.approx(4., abs=.001)
    assert ac[1][DOMESTIC] == pytest.approx(10., abs=.001)
    for _, metrics, values in (dc, ac):
        assert values.sum() == pytest.approx(10.)
        assert metrics["dc_change_mw"] + metrics["ac_change_mw"] == pytest.approx(12., abs=.001)
    with pytest.raises(ValueError, match="differs"):
        list(_alternate(grid, power, anchor, 13., mask, cut))
