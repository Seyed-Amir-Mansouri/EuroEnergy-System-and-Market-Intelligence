import numpy as np
import pandas as pd
import pytest
from scipy import sparse

from euroenergy.cut_limit_validation import _case, _check_intervals
from euroenergy.grid import Grid
from euroenergy.norwegian_binding import extremum, fixed_grid
from euroenergy.norwegian_cut_limits import RELAXATIONS, limits
from euroenergy.norwegian_spatial import STUDY


def _series():
    # 10 MW via the a-b-c route or directly to c. A 3 MW line and 6 MW transformer in series.
    branches = pd.DataFrame({
        "bus0": ["a", "b", "out", "out"], "bus1": ["b", "c", "a", "c"],
        "kind": ["lines", "transformers", "boundary", "boundary"], "rating_mw": [3., 6., 8., 10.],
        "susceptance_mw": [200., 50., np.nan, np.nan],
    }, index=["line", "tx", "source", "bypass"])
    region = Grid(pd.DataFrame(index=["a", "b", "c", "out"]), branches, {})
    dispatch = np.zeros((4, 4))
    dispatch[0, 2:] = [-10, 10]
    dispatch[3, 2] = 10
    anchor = sparse.eye(4, format="csc")[2:], np.array([3., 7.])
    return region, dispatch, anchor


def test_removing_ratings_preserves_network_equations_and_boundary():
    region, dispatch, anchor = _series()
    result = limits(region, dispatch, anchor, pd.Series({"line": 1}))
    assert result["thermal_upper"] == pytest.approx(3.)
    assert result["without_transformer_limits_upper"] == pytest.approx(3.)
    assert result["without_line_limits_upper"] == pytest.approx(6.)
    # With all AC ratings removed, the external source's 8 MW rating still binds.
    assert result["without_ac_limits_upper"] == pytest.approx(8.)
    assert all(result[key + "_lower"] == pytest.approx(0.) for key in RELAXATIONS)
    assert result["max_net_deviation_mw"] < 1e-6
    assert region.branches.rating_mw.tolist() == [3., 6., 8., 10.]


def test_rating_sensitivity_agrees_with_a_small_perturbation_and_reversed_cut():
    region, dispatch, _ = _series()
    weight, matrix, bounds = fixed_grid(region, pd.Series({"line": 1}), dispatch)
    vector, residual, active, dual = extremum(matrix, bounds, dispatch[0], -weight, 4)
    assert residual < 1e-6
    assert weight @ vector == pytest.approx(3.)
    assert active[0] and not active[1]
    assert dual == pytest.approx([1., 0., 0., 0.])
    increased = [(-3.01, 3.01), *bounds[1:]]
    new, *_ = extremum(matrix, increased, dispatch[0], -weight, 4)
    assert weight @ (new-vector) == pytest.approx(.01*dual[0])
    # Reverse the actual bus injections. The lower bound now limits the same branch.
    reverse, _, _, lower_dual = extremum(matrix, bounds, -dispatch[0], weight, 4)
    assert weight @ reverse == pytest.approx(-3.)
    assert lower_dual == pytest.approx(dual)
    with pytest.raises(ValueError, match="Infeasible"):
        extremum(matrix, bounds, dispatch[0] + 1, weight, 4)


def test_feasible_range_distance_and_nesting():
    table = pd.DataFrame({
        "scheduled_lower": 3., "scheduled_upper": 3., "thermal_lower": 0., "thermal_upper": 3.,
        "without_line_limits_lower": 0., "without_line_limits_upper": 6.,
        "without_transformer_limits_lower": 0., "without_transformer_limits_upper": 3.,
        "without_ac_limits_lower": 0., "without_ac_limits_upper": 8., "point_mw": 3.,
        "max_constraint_violation_mw": 0., "max_net_deviation_mw": 0., "fallback_solves": 0,
    }, index=STUDY)
    meter = pd.Series(np.tile([0., 8.], 336), index=STUDY)
    _check_intervals(table)
    report = _case(table, meter)
    assert report["default_mae_mw"] == 4.
    thermal = report["intervals"]["thermal"]
    assert thermal["outside_by_over_1_mw"] == thermal["meter_above_by_over_1_mw"] == 336
    assert thermal["diagnostic_mae_floor_mw"] == 2.5
    assert report["intervals"]["without_ac_limits"]["outside_by_over_1_mw"] == 0
    assert report["pairwise_changes"]["thermal_to_without_line_limits"]["floor_reduction_mw"] == 1.5
    for changes in ({"thermal_upper": 2.}, {"without_ac_limits_upper": 5.}, {"thermal_lower": 4.},
                    {"scheduled_lower": np.nan}, {"fallback_solves": 9}, {"max_net_deviation_mw": .1}):
        with pytest.raises(ValueError):
            _check_intervals(table.assign(**changes))
    with pytest.raises(ValueError, match="meter"):
        _case(table, meter.iloc[::-1])
