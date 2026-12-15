"""Check reusable grid optimization independently of commercial dispatch and meter values."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy import sparse

from euroenergy.french_solvers import check_actions, scheduled
from euroenergy.grid import Grid, physical_dispatch
from euroenergy.grid_routing import GridRouting
from euroenergy.grid_sequence import DispatchSequence, certify
from euroenergy.march_grid_sequence import WEEK, cold_digest, swiss_cuts
from euroenergy.march_sequence_audit import SWISS, errors, fixed_actions, paired_results, score
from euroenergy.nordic_archive import CLOCK


def test_primal_and_dual_checks_detect_bound_balance_and_opportunity_cost_errors():
    matrix = sparse.csc_matrix([[1., 1.]])
    cost, target = np.array([3., 12.]), np.array([6.])
    lower, upper = np.zeros(2), np.array([10., np.inf])
    values, dual = np.array([6., 0.]), np.array([3.])
    assert not any(certify(matrix, cost, target, lower, upper, values, dual).values())
    for change in ([0., 6.], [6.1, 0.], [7., -1.], [np.nan, 0.]):
        with pytest.raises(ValueError):
            certify(matrix, cost, target, lower, upper, np.array(change), dual)
    with pytest.raises(ValueError, match="optimum"):
        certify(matrix, cost, target, lower, upper, values, np.array([20.]))
    # A free column with the wrong marginal cost also fails at zero primal activity.
    with pytest.raises(ValueError, match="optimum"):
        certify(matrix, cost, target, np.full(2, -np.inf), upper, values, dual)


def test_sequential_dispatch_replaces_limits_and_rhs_and_retains_optimality():
    pytest.importorskip("highspy")
    nodes = pd.DataFrame(index=["a", "b"])
    edges = pd.DataFrame({"bus0": ["a"], "bus1": ["b"], "kind": ["lines"],
                          "rating_mw": [7.], "susceptance_mw": [500.]}, index=["one"])
    grid = Grid(nodes, edges, {})
    solver = None
    tests = []
    for load, reserve in ((5., 3.), (11., 4.), (12., 1.), (5., 3.)):
        powers = np.array([[0., load], [load, 0.], [0., reserve], [0., 0.], [0., 0.]])
        if solver is None:
            solver = DispatchSequence(grid, powers)
        x, _, metrics = solver.solve(powers)
        flow, actions = solver.split(x)
        cold, buses = physical_dispatch(grid, scheduled(powers), powers[2], powers[1], powers[0], True)
        assert np.allclose(flow, cold, atol=1e-7)
        assert metrics["certificate"]["objective_difference"] < 1e-6
        assert check_actions(powers, actions)["unserved_mw"] == pytest.approx(buses.unserved_mw.sum())
        GridRouting(grid).audit(flow, scheduled(powers)+actions[0]-actions[1]+actions[2]+actions[3]-actions[4])
        tests.append(actions[2].sum())
    assert tests == pytest.approx([0., 0., 4., 0.])
    with pytest.raises(ValueError, match="five"):
        solver.solve(-powers)


def test_swiss_meter_sign_and_all_four_boundaries():
    nodes = pd.DataFrame({"area": ["CH", "FR", "DE-LU", "AT", "IT-North", "DE-LU"]})
    edges = pd.DataFrame({"bus0": [0, 0, 3, 0, 5], "bus1": [1, 2, 0, 4, 0]})
    cuts = swiss_cuts(Grid(nodes, edges, {}))
    assert cuts["CH--DE-LU"].tolist() == [0, 1, 0, 0, -1]
    assert cuts["CH--AT"].tolist() == [0, 0, -1, 0, 0]
    nodes.loc[4, "area"] = "IT"
    with pytest.raises(ValueError, match="boundaries"):
        swiss_cuts(Grid(nodes, edges, {}))


def test_keep_native_quarter_and_hourly_cadences(monkeypatch):
    rows = [{"utc_start": stamp.isoformat(), "exports_mw": {"CH--AT": i % 4, "BG--GR": i % 4},
             "redispatch_mw": 2., "unserved_mw": 0., "artificial_mw": 0., "seconds": .1}
            for i, stamp in enumerate(CLOCK)]
    first = pd.DataFrame({"CH--AT": 1.5}, index=CLOCK)
    second = pd.DataFrame({"BG--GR": 1.5}, index=CLOCK[::4])
    monkeypatch.setattr("euroenergy.march_sequence_audit.SWISS", ["CH--AT"])
    result = score(rows, (first, second))
    assert result["swiss"]["count"] == 672 and result["swiss"]["mae_mw"] == 1.
    assert result["balkan"]["count"] == 168 and result["balkan"]["mae_mw"] == 0.
    assert result["redispatch_mwh"] == 336.
    with pytest.raises(ValueError, match="Unmatched"):
        errors(first, first.iloc[:-1])
    with pytest.raises(ValueError, match="Missing"):
        score(rows[1:], (first, second))


def test_held_actions_check_island_balance_thermal_and_local_action_limits():
    nodes = pd.DataFrame(index=["a", "b"])
    edges = pd.DataFrame({"bus0": ["a"], "bus1": ["b"], "kind": ["lines"],
                          "rating_mw": [7.], "susceptance_mw": [500.]}, index=["one"])
    routing = GridRouting(Grid(nodes, edges, {}))
    empty = np.zeros((5, 2))
    changed = empty.copy()
    changed[0, 1] = changed[1, 0] = 4.
    def held(powers, actions=empty, optimum=0.):
        return fixed_actions(routing, {"out": np.ones(1)}, empty, powers, np.zeros(1), actions, optimum)

    metrics, excess, invalid = held(changed)
    assert metrics["exports_mw"]["out"] == pytest.approx(4.)
    assert excess == invalid == 0.
    with pytest.raises(ValueError, match="improves"):
        held(changed, optimum=1.)
    result, excess, invalid = held(changed*2)
    assert result is None and excess == pytest.approx(1.) and invalid == 0.
    actions = empty.copy()
    actions[0, 1] = 2.
    assert held(changed, actions) == (None, 0., 2.)
    changed[0, 0] = 1.
    with pytest.raises(ValueError, match="components"):
        held(changed)


def test_fixed_action_comparison_uses_paired_quarters_and_separates_cost_ties():
    def row(value, cost=1.):
        return {"exports_mw": dict.fromkeys(SWISS, value), "objective": cost}

    meter = pd.DataFrame(0., index=CLOCK[:3], columns=SWISS)
    reference = [row(3.), row(91.), row(7.)]
    changed = [(row(2.), 0., 0.), (None, 2., 0.), (row(9., 3.), 0., 0.)]
    solved = [row(6.), row(92.), row(3.)]
    result = paired_results(reference, changed, solved, meter)
    assert result["feasible_quarters"] == 2 and result["same_cost_quarters"] == 1
    assert result["feasible"]["reference_mae_mw"] == 5.
    assert result["feasible"]["held_actions_mae_mw"] == 5.5
    assert result["feasible"]["reoptimized_mae_mw"] == 4.5
    assert result["same_cost"] == {"reference_mae_mw": 3., "held_actions_mae_mw": 2.,
                                   "reoptimized_mae_mw": 6., "max_routing_difference_mw": 4.}
    assert "feasible" not in paired_results(reference, [changed[1]]*3, solved, meter)


def test_reproduced_cold_solution_allows_new_timing_but_requires_identical_vectors():
    row = {"arrays_sha256": "a", "sha256": "file1", "seconds": 2., "used": "highs-ipm"}
    assert cold_digest([row]) == cold_digest([{**row, "sha256": "file2", "seconds": 3.}])
    assert cold_digest([row]) != cold_digest([{**row, "arrays_sha256": "b"}])


def test_archived_sequences_cover_all_meters_and_expose_solver_and_placement_risk():
    proof = json.loads(WEEK.read_bytes())
    report = json.loads(Path("docs/benchmarks/march-2026-swiss-grid-sequence.json").read_bytes())
    assert report["forecast_eligible"] is False and report["meter_evidence_digest"] == proof["meter_evidence_digest"]
    cases = report["cases"]
    assert set(cases) == {"reference", "documented", "high_voltage", "canton", "combined"}
    assert len({r["points_digest"] for r in cases.values()}) == 5
    for label, row in cases.items():
        assert row["quarters"] == 672 and row["identical_points"] and row["forecast_eligible"] is False
        assert row["cold_grid_summary_sha256"] == proof["summary_sha256"]["original"]
        assert row["swiss"]["count"] == 2688 and row["balkan"]["count"] == 1176
        assert row["additional_artificial_mwh"] == row["additional_unserved_mwh"] == 0.
        assert row["maxima"]["certificate"]["objective_difference"] <= 1e-3
        assert max(row["maxima"]["residuals"].values()) <= 1e-4
        if label != "reference":
            assert row["allocation"]["market_changed"] is False
            assert row["swiss"]["mae_mw"] > cases["reference"]["swiss"]["mae_mw"]
            fixed = row["held_reference_actions"]
            assert 0 <= fixed["same_cost_quarters"] <= fixed["feasible_quarters"] < 672
    comparison = cases["reference"]["solver_comparison"]
    assert comparison["max_abs_objective_difference"] < 1e-3
    assert comparison["max_abs_border_difference_mw"]["CH--IT-North"] > 900.
    assert cases["canton"]["held_reference_actions"]["same_cost_quarters"] == 34
    assert cases["documented"]["held_reference_actions"]["feasible_quarters"] == 1
    details = cases["combined"]["allocation"]
    for group, key in (("demand", "served_mwh"), ("nuclear", "generation_mwh")):
        split = details[group]
        assert split["allocated_mwh"] + split["fallback_mwh"] == pytest.approx(split[key])
    assert details["demand"]["matched_buses"] == 185 and len(details["demand"]["matched_groups"]) == 16
    assert sorted(details["availability"]["units_at_zero_quarters"].values()) == [0, 0, 48, 672]
