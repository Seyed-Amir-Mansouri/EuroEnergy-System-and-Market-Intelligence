"""Cross-check the reduced French export ranges against full nodal and angle equations."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
from scipy.optimize import linprog

from euroenergy.french_independent import save
from euroenergy.french_solvers import METHODS, adjustment, check_actions, inputs, scheduled
from euroenergy.french_windows import ROOT
from euroenergy.grid import EQUATION_TOLERANCE_MW, _dispatch_lp
from euroenergy.grid_routing import GridRouting
from euroenergy.sources import _sha256


def solutions(folder, grid, times, reference, fingerprint):
    report = json.loads((folder / "summary.json").read_bytes())
    rows = report["solutions"]
    if (report["schema_version"] != 1 or report["forecast_eligible"] is not False
            or report["reference_digest"] != fingerprint or len(rows) != len(times) * 4):
        raise ValueError("Unexpected solver inputs or solution count")
    for day, (stamp, dispatches) in enumerate(times.items()):
        for c, (case, powers) in enumerate(dispatches.items()):
            for m, method in enumerate(METHODS):
                row = rows[4 * day + 2 * c + m]
                path = folder / f"{day}-{case}-{method}.npz"
                if (row["utc_start"] != stamp.isoformat() or row["requested"] != method or row["case"] != case
                        or row["used"] not in (*METHODS, "highs-ds-no-presolve")
                        or not np.isfinite(row["seconds"]) or row["seconds"] <= 0 or row["sha256"] != _sha256(path)):
                    raise ValueError("Unverified solver file or sample order")
                with np.load(path, allow_pickle=False) as data:
                    if (list(data["bus_ids"]) != list(grid.buses.index)
                            or list(data["branch_ids"]) != list(grid.branches.index)):
                        raise ValueError("Different buses or branches")
                    flow, actions = data["flow_mw"], data["actions_mw"]
                if any(row[k] != v for k, v in check_actions(powers, actions).items()):
                    raise ValueError("Different objective or power adjustment")
                if not m and not np.array_equal(flow, reference[day, c]):
                    raise ValueError("Original dispatch flows failed exact replication")
                yield day, case, method, powers, flow, actions, row


class FullAngleRange:
    """Independent check using the production dispatch equations with every bus adjustment fixed."""

    def __init__(self, grid):
        n = len(grid.buses)
        self.ratings = grid.branches.rating_mw.to_numpy()
        m = len(self.ratings)
        zeros = np.zeros(n)
        _, constraints, _ = _dispatch_lp(grid, zeros, zeros, zeros, zeros, True)
        self.matrix = constraints["A_eq"][:, :m+n]
        self.rhs = constraints["b_eq"]
        self.angle_bounds = constraints["bounds"][m:m+n]
        self.padding = zeros

    def limits(self, flow, direction):
        # Solve for a change in angles and flows relative to the stored dispatch.
        # The right-hand side is zero since net injections cannot change.
        bounds = list(zip(-self.ratings - flow, self.ratings - flow, strict=True)) + self.angle_bounds
        values = []
        for sign in (1, -1):
            result = linprog(np.r_[sign * direction, self.padding], A_eq=self.matrix, b_eq=self.rhs,
                             bounds=bounds, method="highs-ds")
            if not result.success:
                raise ValueError(f"Unverified full-angle endpoint {result.message}")
            endpoint = flow + result.x[:len(flow)]
            if (not np.isfinite(result.x).all() or np.max(np.abs(self.matrix @ result.x)) > EQUATION_TOLERANCE_MW
                    or np.max(np.abs(endpoint) - self.ratings) > EQUATION_TOLERANCE_MW):
                raise ValueError("Full-angle solution failed feasibility")
            values.append(float(direction @ endpoint))
        return values


def run(root, allocations, original, folder, output):
    if output.exists():
        raise FileExistsError(output)
    grid, cuts, times, reference, fingerprint = inputs(root, allocations, original)
    direction = cuts["DE-LU"]
    init = perf_counter()
    full = FullAngleRange(grid)
    full_init = perf_counter() - init
    init = perf_counter()
    routing = GridRouting(grid)
    reduced_init = perf_counter() - init
    rows = []
    for day, case, method, powers, flow, actions, row in solutions(folder, grid, times, reference, fingerprint):
        net = scheduled(powers) + adjustment(actions)
        routing.audit(flow, net)
        started = perf_counter()
        values = full.limits(flow, direction)
        slow = perf_counter() - started
        started = perf_counter()
        extremal = routing.limits(flow, direction[None, :])[0]
        reduced = extremal @ direction
        fast = perf_counter() - started
        error = float(np.max(np.abs(values - reduced)))
        if error > EQUATION_TOLERANCE_MW:
            raise ValueError(f"DE-LU limits disagree by {error} MW")
        for point in extremal:
            routing.audit(point, net)
        rows.append({"utc_start": row["utc_start"], "case": case, "requested": method,
                     "full_seconds": slow, "reduced_seconds": fast, "full_mw": values,
                     "reduced_mw": reduced.tolist(), "max_difference_mw": error})
        print(day, case, method, round(slow, 3), round(fast, 3), error, flush=True)
    save(output, {
        "schema_version": 1, "forecast_eligible": False, "reference_digest": fingerprint,
        "solver_sha256": _sha256(folder / "summary.json"), "border": "DE-LU",
        "full_variables": full.matrix.shape[1], "reduced_variables": len(routing.chords),
        "full_initialization_seconds": full_init, "reduced_initialization_seconds": reduced_init, "results": rows,
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    for key in ("allocations", "original", "folder", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    run(**vars(parser.parse_args()))
