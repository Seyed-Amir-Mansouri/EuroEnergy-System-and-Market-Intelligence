"""Check alternative branch routings at the independent replay's archived noon dispatch."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.balkan_grid_week import verify
from euroenergy.french_solvers import adjustment, scheduled
from euroenergy.grid import EQUATION_TOLERANCE_MW
from euroenergy.grid_routing import GridRouting
from euroenergy.grid_sequence import GAP_TOL
from euroenergy.sources import _sha256


def corridor(branches):
    """Include just the specified link and its two dedicated converters."""
    name = "relation/8184633-300-DC"
    link = branches.loc[name]
    endpoints = {link.bus0, link.bus1}
    touching = branches.bus0.isin(endpoints) | branches.bus1.isin(endpoints)
    converters = branches[touching & branches.kind.eq("converters")]
    if (link.kind != "links" or link.rating_mw != 1200 or len(endpoints) != 2 or touching.sum() != 3
            or len(converters) != 2 or set(converters.bus0) != endpoints):
        raise ValueError("Unexpected Swedish DC circuit")
    return np.flatnonzero(touching)


def compare_noon(folder, checkpoint, grid, cuts, powers, row):
    files = ("grid_branches.csv", "grid_redispatch.csv")
    branches, buses = [pd.read_csv(folder/f, index_col=0, float_precision="round_trip") for f in files]
    if (not branches.index.equals(grid.branches.index) or not buses.index.equals(grid.buses.index)
            or any(not pd.to_datetime(t.utc_start, utc=True).eq(pd.Timestamp(row["utc_start"])).all()
                   for t in (branches, buses))
            or not np.allclose(buses.scheduled_injection_mw, scheduled(powers), rtol=0, atol=1e-5)
            or _sha256(checkpoint) != row["file_sha256"]):
        raise ValueError("Unmatched original and sequential schedules")
    cold = branches.constrained_flow_mw.to_numpy()
    actions = buses[["up_mw", "down_mw", "unserved_mw", "unmodelled_injection_mw",
                     "unmodelled_withdrawal_mw"]].to_numpy().T
    routing = GridRouting(grid)
    before = verify(cold, actions, powers, routing, cuts)
    with np.load(checkpoint, allow_pickle=False) as archive:
        x = archive["primal"]
    warm = x[:routing.m]
    held = x[routing.m+routing.n:].reshape(5, routing.n)
    after = verify(warm, held, powers, routing, cuts)
    if abs(after["objective"]-row["objective"]) > 1e-6 or abs(before["objective"]-after["objective"]) > GAP_TOL:
        raise ValueError("No equivalent-cost comparison at this point")
    delta = abs(cold-warm)
    changed = delta > 1.
    result = {"utc_start": row["utc_start"], "archived_sha256": {f: _sha256(folder/f) for f in files},
              "archived": before, "chronological": after, "branches_above_1_mw": int(changed.sum()),
              "above_1_mw_by_kind": branches.kind[changed].value_counts().to_dict(),
              "max_cut_difference_mw": float(max(abs(before["exports_mw"][k]-after["exports_mw"][k]) for k in cuts)),
              "net_actions_changed_buses": int((abs(adjustment(actions)-adjustment(held)) > 1e-5).sum()),
              "max_change_mw": float(delta.max()), "largest": {}}
    for i in np.flatnonzero(np.isclose(delta, delta.max(), rtol=0., atol=1e-6)):
        branch = branches.iloc[i]
        result["largest"][branches.index[i]] = {"area0": branch.area0, "area1": branch.area1,
                                                 "archived_mw": float(cold[i]), "chronological_mw": float(warm[i])}
    # Keep chronological actions, including all other controllable links, fixed.
    indices = corridor(grid.branches)
    alternative = warm.copy()
    alternative[indices] = cold[indices]
    shift = routing.active @ (warm[routing.controls]-alternative[routing.controls])
    alternative[routing.ac] += routing.passive_flows(shift)
    overload = np.maximum(abs(alternative)-routing.ratings, 0.)
    result["fixed_actions"] = {"changed_control_branches": int((abs(cold[indices]-warm[indices]) > 1.).sum()),
                               "max_overload_mw": float(overload.max())}
    if overload.max() <= EQUATION_TOLERANCE_MW:
        result["fixed_actions"]["verified"] = verify(alternative, held, powers, routing, cuts)
    return result


def run(root, output):
    from euroenergy.external_validation_grid import setup, save

    reference = root/"controls-01/summer_trade"
    _, (grid, cuts, schedules, spec) = setup(Path("data"), reference, "summer_trade", root/"summer-run-01",
                                             "reference", root/"summer-verification.json")
    results = []
    for repeat in ("01", "02"):
        archive = root/"summer-grid/reference"/repeat
        report = json.loads((archive/"summary.json").read_bytes())
        if any(report[k] != v for k, v in spec.items()):
            raise ValueError("Unmatched grid case or period")
        row = report["solutions"][48]
        results.append(compare_noon(reference/"joint", archive/"048.npz", grid, cuts, schedules[48], row))
    if results[0] != results[1]:
        raise ValueError("Unreproduced noon sensitivity")
    save(output, {**spec, "diagnostic": "post_hoc", "repeats": len(results), "noon": results[0]})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
