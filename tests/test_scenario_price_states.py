"""Prevent disconnected price ties from being described as shortage propagation."""

import numpy as np

from scripts.scenario_price_states import classify, open_links


def test_only_strictly_interior_equal_price_edges():
    p = np.array([[10., 10., 10., 8.]])
    edges = np.array([[0, 0, 1, 2], [1, 2, 2, 3]])
    flows = np.array([[1., 0., -1., 0.]])
    valid = open_links(p, flows, -np.ones_like(flows), np.ones_like(flows), edges)
    assert valid.tolist() == [[False, True, False, False]]


def test_linked_price_is_distinct_from_unconnected_tie():
    p = np.array([4000., 4000., 4000., 4000., 42.])
    edges = np.array([[0, 1], [1, 2]])
    shortage = np.array([True, False, False, False, False])
    blank = np.zeros(5, dtype=bool)
    result = classify(p, edges, shortage, blank, blank, blank)
    assert result.tolist() == [7, 6, 6, 5, 0]


def test_offer_overlap_and_active_storage():
    p = np.full(6, 90.)
    edges = np.array([[0], [1]])
    generation = np.array([1, 0, 1, 0, 0, 0], dtype=bool)
    dsr = np.array([0, 1, 0, 1, 0, 0], dtype=bool)
    active = np.array([0, 0, 1, 1, 1, 0], dtype=bool)
    assert classify(p, edges, np.zeros(6, dtype=bool), generation, dsr, active).tolist() == [4, 4, 2, 3, 1, 0]
