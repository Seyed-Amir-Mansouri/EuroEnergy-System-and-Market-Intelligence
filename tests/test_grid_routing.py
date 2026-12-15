import numpy as np
import pandas as pd
import pytest

from euroenergy.french_route_bounds import FullAngleRange
from euroenergy.grid import Grid, physical_dispatch
from euroenergy.grid_routing import GridRouting


def _grid(rows):
    links = pd.DataFrame(rows, columns=["bus0", "bus1", "kind", "rating_mw", "susceptance_mw"])
    buses = pd.DataFrame(index=sorted(set(links.bus0) | set(links.bus1)))
    return Grid(buses, links, {})


def _parallel():
    return _grid([("A", "B", "lines", 12., 50.), ("C", "D", "transformers", 4., 15.),
                  ("A", "C", "links", 40., np.nan), ("B", "D", "links", 50., np.nan)])


def test_two_islands_one_loop_transformer_binds_in_both_directions():
    grid = _parallel()
    route = GridRouting(grid)
    assert route.count == 2 and len(route.chords) == 1
    base = np.array([0., 0., 10., 0.])
    directions = np.array([[0., 0., 1., 0.], [0., 0., 1., 1.]])
    points = route.limits(base, directions)
    observed = np.einsum("ij,ikj->ik", directions, points)
    np.testing.assert_allclose(observed, [[6., 14.], [10., 10.]])
    for bounds, direction in zip(observed, directions, strict=True):
        np.testing.assert_allclose(bounds, FullAngleRange(grid).limits(base, direction), atol=1e-8)
    for endpoint in points.reshape(-1, route.m):
        route.audit(endpoint, np.array([10., 0., -10., 0.]))
    for fixed in ([2], [3]):
        fixed_points = route.limits(base, directions, fixed=fixed)
        np.testing.assert_allclose(fixed_points, np.broadcast_to(base, fixed_points.shape))
    for fixed in ([1], [3, 3]):
        with pytest.raises(ValueError, match="controlled"):
            route.limits(base, directions, fixed=fixed)


def test_passive_triangle_rejects_circulating_power_despite_nodal_balance():
    grid = _grid([("A", "B", "lines", 8., 20.), ("B", "C", "lines", 8., 20.), ("A", "C", "lines", 8., 20.)])
    route = GridRouting(grid)
    assert route.response.shape == (3, 0)
    net = np.array([3., 0., -3.])
    flow = route.passive_flows(net)
    np.testing.assert_allclose(flow, [1., 1., 2.])
    pair = route.limits(flow, np.array([[1., 0., 0.]]))
    np.testing.assert_allclose(pair[0, 0], pair[0, 1])
    with pytest.raises(ValueError, match="Unverified"):
        route.audit(flow + np.array([1., 1., -1.]), net)
    with pytest.raises(ValueError, match="Unverified"):
        route.audit(flow * 6., net * 6.)
    with pytest.raises(ValueError, match="balance"):
        route.passive_flows(net + 1.)


def test_decomposition_keeps_disconnected_components_separate():
    route = GridRouting(_parallel())
    base = np.array([0., 0., 10., 0.])
    final = np.array([2., -2., 12., 2.])
    change = np.array([4., 0., -4., 0.])
    with pytest.raises(ValueError, match="component"):
        route.passive_flows(change)
    parts, imbalances, error = route.decompose(base, final, {"actions": change})
    assert error < 1e-8
    np.testing.assert_allclose(sum(parts.values()), final - base, atol=1e-9)
    assert imbalances["actions"] == imbalances["controls"] == 4.
    with pytest.raises(ValueError, match="explain"):
        route.decompose(base, final, {"actions": change + 1.})
    with pytest.raises(ValueError, match="Reserved"):
        route.decompose(base, final, {"controls": change})


def test_control_loop_in_a_single_ac_component_and_dc_only_converter_nodes():
    grid = _grid([("a", "b", "lines", 9., 7.), ("b", "c", "converters", 4., np.nan),
                  ("c", "d", "links", 7., np.nan), ("d", "a", "converters", 6., np.nan),
                  ("a", "b", "links", 2., np.nan)])
    route = GridRouting(grid)
    assert route.count == 3 and len(route.chords) == 2
    cuts = np.eye(5)
    results = route.limits(np.zeros(5), cuts)
    full = FullAngleRange(grid)
    for i, d in enumerate(cuts):
        np.testing.assert_allclose(results[i] @ d, full.limits(np.zeros(5), d), atol=1e-8)
    np.testing.assert_allclose(results[0] @ cuts[0], [-6., 6.])
    np.testing.assert_allclose(results[2] @ cuts[2], [-4., 4.])


def test_parallel_controls_without_passive_links_and_dispatch_solver_record():
    grid = _grid([("X", "Y", "links", 6., np.nan), ("X", "Y", "links", 8., np.nan)])
    route = GridRouting(grid)
    assert len(route.chords) == 1
    choices = route.limits(np.array([2., 1.]), np.eye(2))
    np.testing.assert_allclose(choices[0, :, 0], [-5., 6.])
    log = []
    flow, buses = physical_dispatch(grid, np.array([3., -3.]), np.zeros(2), np.zeros(2), np.zeros(2),
                                    enforce_thermal=True, prefer_ipm=True, solver_log=log)
    assert log == ["highs-ipm"] and flow.sum() == pytest.approx(3.)
    assert buses.unserved_mw.sum() == buses.unmodelled_injection_mw.sum() == 0.


def test_invalid_topology_and_directions_fail_before_range_solver():
    grid = _parallel()
    route = GridRouting(grid)
    for directions in (np.empty((0, 4)), np.ones((1, 2)), np.zeros((1, 4)), np.full((1, 4), np.nan)):
        with pytest.raises(ValueError):
            route.limits(np.zeros(4), directions)
    for column, value in [("bus0", "absent"), ("rating_mw", 0.), ("susceptance_mw", -1.),
                          ("kind", "unknown"), ("susceptance_mw", np.nan)]:
        invalid = _parallel()
        invalid.branches.loc[0, column] = value
        with pytest.raises(ValueError):
            GridRouting(invalid)
