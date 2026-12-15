"""Lossless DC-grid diagnostics at fixed nodal injections and fixed branch ratings."""

from collections import defaultdict, deque

import numpy as np
from scipy import sparse
from scipy.optimize import linprog
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import splu

from euroenergy.grid import EQUATION_TOLERANCE_MW


def _circulations(origin, destination):
    """Integer cycle basis on the AC islands, including loops, parallel links and converter buses."""
    tree = defaultdict(list)
    chords, columns = [], []
    for edge, (a, b) in enumerate(zip(origin, destination, strict=True)):
        # Sending +1 from a to b needs a return path from b to a.
        queue, parent = deque([b]), {b: None}
        while queue and a not in parent:
            u = queue.popleft()
            for v, index, sign in tree[u]:
                if v not in parent:
                    parent[v] = (u, index, sign)
                    queue.append(v)
        if a not in parent:
            tree[a].append((b, edge, 1))
            tree[b].append((a, edge, -1))
            continue
        cycle = np.zeros(len(origin))
        cycle[edge] = 1
        while a != b:
            a, index, sign = parent[a]
            cycle[index] = sign
        columns.append(cycle)
        chords.append(edge)
    matrix = np.column_stack(columns) if columns else np.zeros((len(origin), 0))
    return np.asarray(chords, dtype=int), matrix


def _maximum(values):
    return float(np.max(np.abs(values), initial=0.))


class GridRouting:
    """Factor passive lines once. Free controls form balanced cycles between AC components.

    Each chord of the control graph has its own independent unit flow change.
    Tree controls follow by island balance. Nodal balance and the AC angle laws
    then determine all remaining flow changes without a new dispatch decision.
    """

    def __init__(self, grid):
        buses, lines = grid.buses.index, grid.branches
        self.n, self.m = len(buses), len(lines)
        left = buses.get_indexer(lines.bus0)
        right = buses.get_indexer(lines.bus1)
        self.ratings = lines.rating_mw.to_numpy(dtype=float)
        passive = lines.kind.isin(["lines", "transformers"]).to_numpy()
        if (not self.n or not self.m or not buses.is_unique or not lines.index.is_unique
                or np.any(left < 0) or np.any(right < 0) or np.any(left == right)
                or not np.isfinite(self.ratings).all() or self.ratings.min() <= 0
                or not np.array_equal(~passive, lines.kind.isin(["links", "converters"]).to_numpy())
                or not np.array_equal(passive, lines.susceptance_mw.notna().to_numpy())):
            raise ValueError("Invalid physical topology, branch kinds or ratings")
        self.ac = np.flatnonzero(passive)
        self.controls = np.flatnonzero(~passive)
        self.incidence = sparse.csc_matrix(
            (np.repeat([1., -1.], self.m), (np.r_[left, right], np.tile(np.arange(self.m), 2))),
            shape=(self.n, self.m),
        )
        self.passive = self.incidence[:, self.ac]
        self.active = self.incidence[:, self.controls]
        beta = lines.susceptance_mw.to_numpy(dtype=float)[self.ac]
        if not np.isfinite(beta).all() or np.any(beta <= 0):
            raise ValueError("Expected finite positive AC susceptances")
        self.angle_flows = sparse.diags(beta, format="csr") @ self.passive.T
        laplacian = (self.passive @ self.angle_flows).tocsc()
        self.count, self.components = connected_components(laplacian, directed=False)
        self.nonreference = np.ones(self.n, dtype=bool)
        self.nonreference[np.unique(self.components, return_index=True)[1]] = False
        keep = self.nonreference
        self.factor = splu(laplacian[keep, :][:, keep]) if keep.any() else None
        self.members = sparse.csr_matrix(
            (np.ones(self.n), (self.components, np.arange(self.n))), shape=(self.count, self.n),
        )
        self.sizes = np.bincount(self.components)
        chords, cycles = _circulations(self.components[left[~passive]], self.components[right[~passive]])
        self.chords = self.controls[chords]
        self.response = np.zeros((self.m, len(chords)))
        self.response[self.controls] = cycles
        if len(chords):
            self.response[self.ac] = self.passive_flows(-(self.active @ cycles))
        if (_maximum(self.incidence @ self.response) > 1e-7
                or not np.array_equal(self.response[self.chords], np.eye(len(chords)))):
            raise ValueError("Control response violates nodal balance or independence")

    def passive_flows(self, injections):
        """Map one or more columns of component-balanced injection changes to oriented AC flows."""
        injections = np.asarray(injections, dtype=float)
        if (injections.ndim not in (1, 2) or injections.shape[0] != self.n or not np.isfinite(injections).all()
                or _maximum(self.members @ injections) > EQUATION_TOLERANCE_MW):
            raise ValueError("AC injection columns must balance on each connected component")
        angles = np.zeros_like(injections)
        if self.factor is not None:
            angles[self.nonreference] = self.factor.solve(injections[self.nonreference])
        flow = self.angle_flows @ angles
        if not np.isfinite(flow).all() or _maximum(self.passive @ flow - injections) > EQUATION_TOLERANCE_MW:
            raise ValueError("Unreconciled passive flow solution")
        return flow

    def audit(self, flow, net):
        if (flow.shape != (self.m,) or net.shape != (self.n,)
                or not np.isfinite(flow).all() or not np.isfinite(net).all()):
            raise ValueError("Invalid flow or net injection")
        achieved = self.incidence @ flow
        # The saved flow can have a small LP residual. Test its loop law separately
        # from the difference between achieved and requested nodal injections.
        restored = self.passive_flows(self.passive @ flow[self.ac])
        gaps = {"balance_mw": _maximum(achieved - net), "angle_mw": _maximum(restored - flow[self.ac]),
                "overload_mw": float(np.max(np.abs(flow) - self.ratings, initial=0.))}
        if max(gaps.values()) > EQUATION_TOLERANCE_MW:
            raise ValueError(f"Unverified grid point {gaps}")
        return gaps

    def decompose(self, first, second, injections):
        """Attribute a flow difference to nodal changes and controls with explicit balancing.

        A component that changes its net injection has to change its controls.
        Center each contribution uniformly on that component. The offsets cancel
        in the total. Return each raw imbalance so this convention is visible.
        """
        if (first.shape != (self.m,) or second.shape != first.shape or not injections
                or not np.isfinite(first).all() or not np.isfinite(second).all()
                or any(np.shape(v) != (self.n,) for v in injections.values())):
            raise ValueError("Invalid branch or bus dimensions for flow attribution")
        delta = second - first
        shifts = np.column_stack(list(injections.values()))
        if (shifts.shape[0] != self.n or not np.isfinite(shifts).all()
                or _maximum(shifts.sum(axis=1) - self.incidence @ delta) > 2 * EQUATION_TOLERANCE_MW):
            raise ValueError("Changed injections do not explain the saved flow difference")
        residual = self.incidence @ delta - shifts.sum(axis=1)
        shifts = np.column_stack([shifts, residual, -(self.active @ delta[self.controls])])
        imbalance = self.members @ shifts
        centered = shifts - (imbalance / self.sizes[:, None])[self.components]
        pieces = np.zeros((self.m, shifts.shape[1]))
        pieces[self.ac] = self.passive_flows(centered)
        pieces[self.controls, -1] = delta[self.controls]
        error = _maximum(pieces.sum(axis=1) - delta)
        if error > 2 * EQUATION_TOLERANCE_MW:
            raise ValueError("Flow decomposition fails the AC equations")
        keys = [*injections, "solver_residual", "controls"]
        if len(set(keys)) != len(keys):
            raise ValueError("Reserved flow attribution key")
        return dict(zip(keys, pieces.T, strict=True)), dict(zip(keys, map(_maximum, imbalance.T), strict=True)), error

    def limits(self, flow, directions, *, fixed=()):
        """Min/max each signed cut separately, keeping all bus injections and thermal limits.

        Rows that cannot bind over the independent chord box need no LP row.
        Each extremum is verified on the full network before it is returned.
        """
        self.audit(flow, self.incidence @ flow)
        cuts = np.asarray(directions, dtype=float)
        if (cuts.ndim != 2 or cuts.shape[0] == 0 or cuts.shape[1] != self.m or not np.isfinite(cuts).all()
                or not np.all(np.any(cuts != 0, axis=1))):
            raise ValueError("Expected nonempty finite cut directions")
        fixed = list(fixed)
        if not set(fixed).issubset(self.controls) or len(set(fixed)) != len(fixed):
            raise ValueError("Only unique controlled branch indices can be held fixed")
        if not len(self.chords):
            return np.broadcast_to(flow, (len(cuts), 2, self.m)).copy()
        t = self.response
        upper = np.maximum(0., self.ratings - flow)
        lower = np.maximum(0., self.ratings + flow)
        upper[fixed], lower[fixed] = 0., 0.
        hi, lo = upper[self.chords], lower[self.chords]
        pos, neg = np.maximum(t, 0), np.maximum(-t, 0)
        up = (pos @ hi + neg @ lo) > upper
        down = (neg @ hi + pos @ lo) > lower
        up[self.chords] = down[self.chords] = False
        lhs = sparse.csc_matrix(np.vstack([t[up], -t[down]]))
        rhs = np.r_[upper[up], lower[down]]
        bounds = np.column_stack([-lo, hi])
        solutions = []
        for objective in cuts @ t:
            pair = []
            for sign in (1, -1):
                if _maximum(objective) <= 1e-11:
                    pair.append(flow)
                    continue
                lp = linprog(sign * objective, A_ub=lhs, b_ub=rhs, bounds=bounds, method="highs-ds")
                if not lp.success:
                    raise ValueError(f"Unresolved fixed-dispatch range {lp.message}")
                change = t @ lp.x
                point = flow + change
                if (not np.isfinite(point).all() or _maximum(change[fixed]) > EQUATION_TOLERANCE_MW
                        or _maximum(self.incidence @ change) > EQUATION_TOLERANCE_MW
                        or np.max(np.abs(point) - self.ratings) > EQUATION_TOLERANCE_MW):
                    raise ValueError("Infeasible fixed-dispatch endpoint")
                pair.append(point)
            solutions.append(pair)
        points = np.asarray(solutions)
        values = np.einsum("ij,ikj->ik", cuts, points)
        if np.any(values[:, 0] > cuts @ flow + 1e-5) or np.any(values[:, 1] < cuts @ flow - 1e-5):
            raise ValueError("Fixed-dispatch range excludes the reference")
        return points
