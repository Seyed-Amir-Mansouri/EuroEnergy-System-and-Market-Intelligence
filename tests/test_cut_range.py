import json

import numpy as np
import pandas as pd
import pytest
from scipy import sparse

from euroenergy.cut_range import cut_range
from euroenergy.cut_range_validation import METHODS, _check_range, _scores
from euroenergy.grid import Grid, physical_dispatch
from euroenergy.norwegian_cut_range import _part
from euroenergy.norwegian_spatial import STUDY


def _case(targets):
    buses = pd.DataFrame(index=["a", "b", "exterior"])
    branches = pd.DataFrame({
        "bus0": ["a", "exterior", "exterior", "exterior"],
        "bus1": ["b", "a", "b", "a"], "rating_mw": [50., 4., 10., 10.],
        "kind": ["lines", "boundary", "boundary", "boundary"],
        "susceptance_mw": [1000., np.nan, np.nan, np.nan],
    }, index=["cut", "limited", "alternative1", "alternative2"])
    directions = sparse.eye(4, format="csc")[1:]
    dispatch = np.array([[0, -10., 10.], [0., 0, 0], [0., 0, 0], [0., 10., 0.]])
    return Grid(buses, branches, {}), dispatch, (directions, np.array(targets, dtype=float))


def test_equal_action_and_path_totals_leave_a_range_of_flows():
    grid, dispatch, anchor = _case([10, 0, 0])
    result = cut_range(grid, dispatch, anchor, pd.Series({"cut": 1}))
    flows, _ = physical_dispatch(grid, *dispatch, True, border_anchor=anchor)
    assert result["default_mw"] == pytest.approx(flows["cut"])
    assert result["primary_mw"] == pytest.approx(0)
    # First path must lose six MW. Either alternative path can carry the difference.
    assert result["schedule_l1_mw"] == pytest.approx(12.)
    assert result["lower_mw"] == pytest.approx(4., abs=1e-4)
    assert result["upper_mw"] == pytest.approx(10., abs=1e-4)
    reverse = cut_range(grid, dispatch, anchor, pd.Series({"cut": -1}))
    assert reverse["upper_mw"] == pytest.approx(-result["lower_mw"])
    assert reverse["lower_mw"] == pytest.approx(-result["upper_mw"])
    assert result["max_net_deviation_mw"] <= 1e-5


def test_feasible_schedule_limits_ambiguity_to_tolerance():
    grid, dispatch, anchor = _case([4, 3, 3])
    result = cut_range(grid, dispatch, anchor, pd.Series({"cut": 1}))
    assert result["schedule_l1_mw"] == pytest.approx(0)
    assert result["lower_mw"] == pytest.approx(7, abs=1e-4)
    assert result["upper_mw"] == pytest.approx(7, abs=1e-4)
    for invalid in (pd.Series({"unknown": 1}), pd.Series({"cut": 0}), pd.Series([1, 1], index=["cut"]*2)):
        with pytest.raises(ValueError, match="signed physical cut"):
            cut_range(grid, dispatch, anchor, invalid)
    dispatch[0, 2] = 9.
    with pytest.raises(ValueError, match="shed load"):
        cut_range(grid, dispatch, anchor, pd.Series({"cut": 1}))


def test_score_bounds_and_time_integrity():
    frame = pd.DataFrame({
        "lower_mw": -4., "upper_mw": 8., "default_mw": 6., "alternate_mw": -2., "midpoint_mw": 2.,
        "primary_ds_cut_mw": -5., "primary_ipm_cut_mw": 5., "max_violation_mw": 0.,
        "max_path_excess_mw": 0., "max_net_deviation_mw": 0., "schedule_l1_mw": 1., "primary_mw": 0.,
        **{k + "_method": "highs-ds" for k in METHODS},
    }, index=STUDY)
    meter = pd.Series(np.tile([1., 10.], len(STUDY)//2), index=STUDY)
    _check_range(frame)
    result = _scores(frame, meter)
    assert result["diagnostic_mae_floor_mw"] == pytest.approx(1.)
    assert result["diagnostic_mae_ceiling_mw"] == pytest.approx(10.5)
    assert result["point_scores"]["default"]["mae_mw"] == pytest.approx(4.5)
    assert result["meter_outside_by_over_1_mw"] == 336
    assert result["schedule_difference_over_1_mw"] == 672
    for changes in ({"max_net_deviation_mw": 1.}, {"alternate_mw": 10.},
                    {"lower_mw": np.inf}, {"midpoint_mw": 1.}, {"ds_primary_method": "bad"}):
        with pytest.raises(ValueError):
            _check_range(frame.assign(**changes))
    with pytest.raises(ValueError):
        _check_range(frame.iloc[1:])
    with pytest.raises(ValueError):
        _scores(frame, meter.iloc[::-1])


def test_partial_results_require_identical_inputs_and_chunk(tmp_path):
    path = tmp_path / "part.json"
    first = _part(path, range(3), {"case": "control"}, lambda i: {"quarter": i})
    assert _part(path, range(3), {"case": "control"}, None) == first
    with pytest.raises(ValueError, match="different physical"):
        _part(path, range(3), {"case": "both"}, None)
    with pytest.raises(ValueError, match="different physical"):
        _part(path, range(3, 6), {"case": "control"}, None)
    first["rows"].pop()
    path.write_text(json.dumps(first))
    with pytest.raises(ValueError, match="different physical"):
        _part(path, range(3), {"case": "control"}, None)
