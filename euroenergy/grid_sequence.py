"""Reuse a fixed European dispatch LP across successive schedules and certify each optimum."""

from time import perf_counter

import numpy as np

from euroenergy.french_solvers import scheduled
from euroenergy.grid import EQUATION_TOLERANCE_MW, _dispatch_lp


DUAL_TOL = 1e-6
GAP_TOL = 1e-3


def certify(matrix, objective, rhs, lower, upper, x, dual):
    """Check all primal bounds and equations and reconstruct the dual lower bound.

    For a free column, a nonzero reduced cost outside roundoff invalidates the certificate.
    For a one-sided column, check that it is bounded in the improving direction.
    """
    if (matrix.shape != (len(rhs), len(objective)) or dual.shape != rhs.shape or x.shape != objective.shape
            or lower.shape != x.shape or upper.shape != x.shape or np.isnan(lower).any() or np.isnan(upper).any()
            or np.any(lower > upper) or not all(np.isfinite(a).all() for a in (x, dual, rhs, objective))):
        raise ValueError("Invalid dispatch dimensions or numbers")
    violation = max(float(np.max(lower-x)), float(np.max(x-upper)), 0.)
    residual = float(np.max(abs(matrix @ x-rhs)))
    reduced = objective - matrix.T @ dual
    endpoints = np.where(reduced >= 0., lower, upper)
    free = ~np.isfinite(endpoints)
    cost_error = float(np.max(abs(reduced[free]), initial=0.))
    reduced[free] = 0.
    contribution = reduced*np.where(free, 0., endpoints)
    gap = abs(float(np.sum(objective*x)-np.sum(rhs*dual)-contribution.sum()))
    slack = float(np.max(abs(x*reduced-contribution)))
    result = {"equations_mw": residual, "bounds_mw": violation, "dual_error": cost_error,
              "complementarity_error": slack, "objective_difference": gap}
    if (not np.isfinite(list(result.values())).all() or max(violation, residual) > EQUATION_TOLERANCE_MW
            or cost_error > DUAL_TOL or max(slack, gap) > GAP_TOL):
        raise ValueError(f"Unverified dispatch optimum {result}")
    return result


class DispatchSequence:
    """One mutable solver per grid and scenario. No meter data or cross-scenario basis sharing."""

    def __init__(self, grid, first):
        import highspy as hi

        self.api = hi
        self.n, self.m = len(grid.buses), len(grid.branches)
        self.offset = self.n+self.m
        load, generation, headroom, _, _ = self._inputs(first)
        self.cost, spec, _ = _dispatch_lp(grid, scheduled(first), headroom, generation, load, True)
        self.matrix, self.rhs = spec["A_eq"], spec["b_eq"]
        self.lower, self.upper = np.array(spec["bounds"], dtype=float).T.copy()
        self.lower[np.isnan(self.lower)] = -np.inf
        self.upper[np.isnan(self.upper)] = np.inf
        self.rows = np.arange(self.n, dtype=np.int32)
        self.cols = np.arange(self.offset, self.offset+3*self.n, dtype=np.int32)
        self.solver = hi.Highs()
        self.check(self.solver.setOptionValue("output_flag", False))
        self.check(self.solver.setOptionValue("threads", 1))
        self.check(self.solver.setOptionValue("solver", "simplex"))
        model = hi.HighsLp()
        model.num_col_, model.num_row_ = len(self.cost), len(self.rhs)
        model.col_cost_, model.col_lower_, model.col_upper_ = self.cost, self.lower, self.upper
        model.row_lower_, model.row_upper_ = self.rhs, self.rhs
        mat = model.a_matrix_
        mat.format_ = hi.MatrixFormat.kColwise
        mat.start_, mat.index_, mat.value_ = self.matrix.indptr, self.matrix.indices, self.matrix.data
        self.check(self.solver.passModel(model))
        self.version = self.solver.version()

    def check(self, status):
        if status != self.api.HighsStatus.kOk:
            raise ValueError(f"HiGHS rejected a dispatch update ({status})")

    def _inputs(self, powers):
        if (len(powers) != 5 or any(np.shape(a) != (self.n,) or not np.isfinite(a).all()
                                    or np.min(a) < 0. for a in powers)):
            raise ValueError("Require five nonnegative finite bus vectors")
        return powers

    def solve(self, powers):
        start = perf_counter()
        load, generation, headroom, _, _ = self._inputs(powers)
        self.rhs[:self.n] = scheduled(powers)
        self.upper[self.cols] = np.concatenate((headroom, generation, load))
        target = self.rhs[:self.n]
        self.check(self.solver.changeRowsBounds(len(self.rows), self.rows, target, target))
        self.check(self.solver.changeColsBounds(len(self.cols), self.cols, self.lower[self.cols], self.upper[self.cols]))
        for cold in (False, True):
            if cold:
                self.check(self.solver.clearSolver())
            status = self.solver.run()
            if status != self.api.HighsStatus.kOk or self.solver.getModelStatus() != self.api.HighsModelStatus.kOptimal:
                if not cold:
                    continue
                raise ValueError(f"Dispatch solve failed ({status}, {self.solver.getModelStatus()})")
            result = self.solver.getSolution()
            x, dual = np.array(result.col_value), np.array(result.row_dual)
            try:
                checks = certify(self.matrix, self.cost, self.rhs, self.lower, self.upper, x, dual)
            except ValueError:
                if cold:
                    raise
                continue
            seconds = perf_counter()-start
            return x, dual, {"seconds": seconds, "cold_retry": cold, "certificate": checks,
                             "iterations": self.solver.getInfo().simplex_iteration_count}

    def split(self, x):
        return x[:self.m], x[self.offset:].reshape(5, self.n)
