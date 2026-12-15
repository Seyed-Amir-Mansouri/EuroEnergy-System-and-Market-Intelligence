"""Identify the feasible trade ranges of a lossless zonal market at fixed optimal cost.

Demand, load shedding, artificial balance and any fixed trades stay at the replay values.
Only independent box limits are supported. These ranges are not grid flow constraints.
"""

from collections import deque

import numpy as np
from scipy import sparse
from scipy.optimize import linprog


TOL = 1e-6
FLOW_EPS = 1e-9


def _return_path(graph, capacity, start, stop, excluded, limit):
    """Residual max flow back from the receiving zone, excluding both sides of the target link."""
    if limit <= FLOW_EPS:
        return 0.
    residual = capacity.copy()
    residual[excluded] = residual[excluded ^ 1] = 0.
    pushed = 0.
    while limit-pushed > FLOW_EPS:
        parent = [None] * len(graph)
        parent[start] = (-1, -1)
        queue = deque([start])
        while queue and parent[stop] is None:
            vertex = queue.popleft()
            for other, edge in graph[vertex]:
                if residual[edge] > FLOW_EPS and parent[other] is None:
                    parent[other] = (vertex, edge)
                    queue.append(other)
                    if other == stop:
                        break
        if parent[stop] is None:
            # At exhaustion the reachable cut certifies optimality, including parallel corridors.
            cut = sum(capacity[edge] for node, row in enumerate(graph) if parent[node] is not None
                      for other, edge in row if parent[other] is None and (edge//2 != excluded//2))
            if abs(cut-pushed) > TOL:
                raise ValueError("The return path fails its residual cut check")
            return pushed
        path, node = [], stop
        while node != start:
            node, edge = parent[node]
            path.append(edge)
        amount = min(limit-pushed, *(residual[e] for e in path))
        for edge in path:
            residual[edge] -= amount
            residual[edge ^ 1] += amount
        pushed += amount
    return pushed


class TradeRanges:
    """Reuse fixed area, offer and corridor order for many independent intervals."""

    def __init__(self, areas, offers, corridors):
        if (not areas.is_unique or not offers.index.is_unique or not corridors.index.is_unique
                or not len(corridors) or not np.isfinite(offers.price).all()):
            raise ValueError("Need distinct market labels and finite bid prices")
        self.zones = len(areas)
        self.offer_at = areas.get_indexer(offers.area)
        self.costs = offers.price.to_numpy(dtype=float)
        self.origin = areas.get_indexer(corridors.origin)
        self.target = areas.get_indexer(corridors.destination)
        if ((self.origin == self.target).any() or min(np.r_[self.origin, self.target, self.offer_at]) < 0):
            raise ValueError("Unknown or identical market endpoints")
        self.pairs = list(zip(self.origin.tolist(), self.target.tolist(), strict=True))
        self.count = len(self.pairs)
        cols = np.arange(self.count)
        self.incidence = sparse.csc_matrix(
            (np.r_[-np.ones(self.count), np.ones(self.count)], (np.r_[self.origin, self.target], np.r_[cols, cols])),
            shape=(self.zones, self.count))
        generation = sparse.csc_matrix((np.ones(len(offers)), (self.offer_at, np.arange(len(offers)))),
                                       shape=(self.zones, len(offers)))
        self.balance = sparse.hstack((generation, self.incidence), format="csc")
        self.objective = np.r_[self.costs, np.zeros(self.count)]

    def certify(self, prices, dispatch, available, trades, lower, upper, requirements):
        """Check feasibility and complementary slackness with the original market prices."""
        for data, n in ((prices, self.zones), (requirements, self.zones), (dispatch, len(self.costs)),
                        (available, len(self.costs)), (trades, self.count), (lower, self.count), (upper, self.count)):
            if np.shape(data) != (n,) or not np.isfinite(data).all():
                raise ValueError("Unexpected market vectors")
        if (np.any(lower > upper) or np.any(available < 0)
                or np.max(np.abs(self.balance @ np.r_[dispatch, trades] - requirements)) > TOL):
            raise ValueError("Invalid bounds or balance in the archived market")
        for values, lo, hi, reduced in (
                (trades, lower, upper, prices[self.origin]-prices[self.target]),
                (dispatch, np.zeros_like(dispatch), available, self.costs-prices[self.offer_at])):
            if (np.any(values < lo-TOL) or np.any(values > hi+TOL)
                    or np.any((reduced > 0) & (values > lo+TOL))
                    or np.any((reduced < 0) & (values < hi-TOL))):
                raise ValueError("Primal bounds or marginal price certificate failed")

    def intervals(self, prices, dispatch, available, trades, lower, upper, requirements):
        self.certify(prices, dispatch, available, trades, lower, upper, requirements)
        graph, capacity = [[] for _ in range(self.zones)], []

        def connect(i, j, up, down):
            edge = len(capacity)
            graph[i].append((j, edge))
            graph[j].append((i, edge+1))
            capacity.extend((max(0., float(up)), max(0., float(down))))

        # Positive reduced cost fixes a variable at its lower bound, negative at its upper.
        for k, (i, j) in enumerate(self.pairs):
            if prices[i] == prices[j]:
                connect(i, j, upper[k]-trades[k], trades[k]-lower[k])
            else:
                connect(i, j, 0., 0.)

        def limits():
            endpoints = np.empty((self.count, 2))
            for k, (i, j) in enumerate(self.pairs):
                endpoints[k, 0] = trades[k] - _return_path(graph, capacity, i, j, 2*k, capacity[2*k+1])
                endpoints[k, 1] = trades[k] + _return_path(graph, capacity, j, i, 2*k, capacity[2*k])
            return endpoints

        fixed = limits()
        # Redistribution among marginal offers at the same price preserves cost exactly.
        flexible = self.costs == prices[self.offer_at]
        groups = {}
        for k in np.flatnonzero(flexible & (available > FLOW_EPS)):
            price = self.costs[k]
            if price not in groups:
                groups[price] = len(graph)
                graph.append([])
            connect(groups[price], self.offer_at[k], available[k]-dispatch[k], dispatch[k])
        optimal = limits()
        if (np.any(optimal[:, 0] > fixed[:, 0]+TOL) or np.any(optimal[:, 1] < fixed[:, 1]-TOL)
                or np.any(optimal[:, 0] < lower-TOL) or np.any(optimal[:, 1] > upper+TOL)):
            raise ValueError("Inconsistent optimal trade intervals")
        return fixed, optimal

    def linear_check(self, column, dispatch, available, trades, lower, upper, requirements):
        """Independent full LP with fixed generation or with only total offer expenditure fixed."""
        if not 0 <= column < self.count:
            raise ValueError("Unknown commercial corridor")
        fixed = (self.incidence, self.incidence @ trades, np.column_stack((lower, upper)))
        budget = self.costs @ dispatch
        optimal = (sparse.vstack((self.balance, sparse.csr_matrix(self.objective)), format="csc"),
                   np.r_[requirements, budget],
                   np.column_stack((np.r_[np.zeros_like(available), lower], np.r_[available, upper])))
        result = np.empty((2, 2))
        for case, (matrix, rhs, bounds) in enumerate((fixed, optimal)):
            direction = np.zeros(len(bounds))
            direction[len(bounds)-self.count+column] = 1.
            for endpoint, sign in enumerate((1, -1)):
                lp = linprog(sign*direction, A_eq=matrix, b_eq=rhs, bounds=bounds, method="highs-ds")
                if (not lp.success or not np.isfinite(lp.x).all() or np.max(abs(matrix @ lp.x-rhs)) > 1e-5
                        or (lp.x < bounds[:, 0]-TOL).any() or (lp.x > bounds[:, 1]+TOL).any()):
                    raise ValueError(f"Unverified full LP endpoint {lp.message}")
                result[case, endpoint] = direction @ lp.x
        return result


    def minimum_deviation(self, dispatch, available, trades, lower, upper, requirements,
                          columns, targets, *, redispatch):
        """Joint L1 minimum on selected borders. Use zero targets for an observation-free secondary solve."""
        if (len(columns) != len(targets) or not len(columns) or len(set(columns)) != len(columns)
                or min(columns) < 0 or max(columns) >= self.count or not np.isfinite(targets).all()):
            raise ValueError("Invalid selected borders or targets")
        if redispatch:
            matrix = sparse.vstack((self.balance, sparse.csr_matrix(self.objective)), format="csc")
            rhs = np.r_[requirements, self.costs @ dispatch]
            bounds = np.column_stack((np.r_[np.zeros_like(available), lower], np.r_[available, upper]))
        else:
            matrix = self.incidence
            rhs = self.incidence @ trades
            bounds = np.column_stack((lower, upper))
        n, m = matrix.shape[1], len(columns)
        selector = sparse.csc_matrix((np.ones(m), (np.arange(m), np.asarray(columns)+n-self.count)), shape=(m, n))
        absolute = sparse.bmat([[selector, -sparse.eye(m)], [-selector, -sparse.eye(m)]], format="csc")
        equalities = sparse.hstack((matrix, sparse.csc_matrix((len(rhs), m))), format="csc")
        lp = linprog(np.r_[np.zeros(n), np.ones(m)], A_eq=equalities, b_eq=rhs, A_ub=absolute,
                     b_ub=np.r_[targets, -targets], bounds=np.vstack((bounds, np.tile((0., np.inf), (m, 1)))),
                     method="highs-ds")
        if not lp.success:
            raise ValueError(f"Unverified joint optimum {lp.message}")
        results = lp.x[:n]
        flow = results[-self.count:]
        if (not np.isfinite(lp.x).all() or np.max(abs(matrix @ results-rhs)) > 1e-5
                or (results < bounds[:, 0]-TOL).any() or (results > bounds[:, 1]+TOL).any()
                or np.max(abs(np.abs(flow[columns]-targets)-lp.x[n:])) > TOL):
            raise ValueError("Invalid joint trade deviation or market equality")
        return flow
