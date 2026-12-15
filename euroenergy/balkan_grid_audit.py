"""Audit March physical flows and compare complete UTC hours with ENTSO-E A11 meters."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import balkan_grid as study
from euroenergy.balkan_exchanges import observations
from euroenergy.balkan_topology import NEW, extend
from euroenergy.converter_path import gb_check
from euroenergy.french_grid import _match
from euroenergy.french_solvers import METHODS, adjustment, check_actions, scheduled
from euroenergy.grid import EQUATION_TOLERANCE_MW
from euroenergy.grid_routing import GridRouting
from euroenergy.nordic_replay import REFERENCE
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256


HOURS = study.TIMES[::4]
BORDERS = [a+"--"+b for a, b in study.PAIRS]


def observed(net, *, hours=HOURS, clock=study.CLOCK):
    columns = {}
    for pair, name in zip(study.PAIRS, BORDERS, strict=True):
        series = net["A11", *pair]
        if not series.index.equals(clock[::4]) or not np.isfinite(series.loc[hours]).all():
            raise ValueError(f"Unmatched hourly A11 measurements for {name}")
        columns[name] = series.loc[hours]
    return pd.DataFrame(columns)


def hourly(frame, *, times=study.TIMES):
    hours = times[::4]
    if (not frame.index.equals(times) or list(frame) != BORDERS
            or not times.is_unique or not times.is_monotonic_increasing
            or not times.floor("h").equals(hours.repeat(4))
            or not np.array_equal(times.minute, np.tile([0, 15, 30, 45], len(hours)))
            or not np.isfinite(frame.values).all()):
        raise ValueError("Expected complete ordered quarters and physical boundaries")
    return frame.groupby(frame.index.floor("h")).mean().loc[hours]


def errors(model, measured, *, hours=HOURS):
    if any(not x.index.equals(hours) or list(x) != BORDERS or not np.isfinite(x.values).all()
           for x in (model, measured)):
        raise ValueError("Different hourly samples, missing values or border order")
    gap = model - measured
    accounts = {}
    for zone in ("BG", "GR"):
        sign = np.array([int(a == zone)-int(b == zone) for a, b in study.PAIRS])
        delta = gap.to_numpy() @ sign
        accounts[zone] = {"mae_mw": float(abs(delta).mean()), "bias_mw": float(delta.mean()),
                          "modeled_mean_mw": float((model.to_numpy() @ sign).mean()),
                          "metered_mean_mw": float((measured.to_numpy() @ sign).mean())}
    return {"border_hours": int(gap.size), "mae_mw": float(gap.abs().values.mean()),
            "matched_net_exports": accounts,
            "bias_mw": float(gap.values.mean()),
            "by_border": {k: {"mae_mw": float(gap[k].abs().mean()), "bias_mw": float(gap[k].mean()),
                              "opposite": int((model[k]*measured[k] < -1e-6).sum()),
                              "model_mw": model[k].to_list()} for k in BORDERS}}


def receipt(path, spec, method):
    row = json.loads(path.with_suffix(".json").read_bytes())
    if (set(row) != set(spec) | {"seconds", "used", "sha256"} or any(row[k] != v for k, v in spec.items())
            or row["used"] != method or not np.isfinite(row["seconds"]) or row["seconds"] <= 0
            or row["sha256"] != _sha256(path)):
        raise ValueError("Unexpected solution, method, clock or dispatch checksum")
    with np.load(path, allow_pickle=False) as stored:
        return row, stored["flow"], stored["actions"]


def read_run(folder, method, grid, cuts, samples, routing, topology, archived):
    report = json.loads((folder / "summary.json").read_bytes())
    rows = report.pop("solutions")
    source = {"schema_version": 1, "forecast_eligible": False, "market_sha256": study.benchmark_hash(),
              "grid_sha256": study.GRID_HASH, "requested": method, "branches": len(grid.branches),
              "buses": len(grid.buses), "crossings": {k: int(abs(v).sum()) for k, v in cuts.items()}}
    if topology:
        source["extension"] = topology
    elif method == METHODS[0]:
        gap = report["archived_first_max_mw"]
        if not 0 <= gap <= EQUATION_TOLERANCE_MW:
            raise ValueError("Failed opening snapshot verification")
        source["archived_first_max_mw"] = gap
    if report != source or len(rows) != len(study.TIMES)*len(study.CASES):
        raise ValueError("Unverified source, topology or solution count")
    result = {}
    for j, case in enumerate(study.CASES):
        flows, objective, residuals, exports, energy, times = [], [], [], [], [], []
        for i, t in enumerate(study.TIMES):
            path = folder / f"{i:02d}-{case}.npz"
            spec = {"case": case, "utc_start": t.isoformat(), "fingerprint": digest(source)}
            row, flow, actions = receipt(path, spec, method)
            powers = samples[t, case]
            checks = check_actions(powers, actions)
            gaps = routing.audit(flow, scheduled(powers) + adjustment(actions))
            values = {k: float(v @ flow) for k, v in cuts.items()}
            if rows[i*len(study.CASES)+j] != {**row, **checks, "residuals": gaps, "exports_mw": values}:
                raise ValueError("Recomputed solution differs from the verified inputs or reported metrics")
            if not (topology or i or j) and method == METHODS[0]:
                _match(flow, archived, "Reference market opening grid")
            flows.append(flow)
            exports.append(values)
            objective.append(checks["objective"])
            residuals.append(gaps)
            energy.append(actions.sum(axis=1)/4)
            times.append(row["seconds"])
        frame = pd.DataFrame(exports, index=study.TIMES)
        stats = {"energy_mwh": dict(zip([k[:-3]+"_mwh" for k in study.FIELDS],
                                        np.sum(energy, axis=0).tolist(), strict=True)),
                 "seconds": float(sum(times)), "max_residuals": pd.DataFrame(residuals).max().to_dict()}
        if topology:
            index = grid.branches.index.get_loc(NEW)
            outward = np.array(flows)[:, index] * cuts["BG--GR"][index]
            stats["added_line"] = {"mean_bg_export_mw": float(outward.mean()),
                                   "max_abs_mw": float(abs(outward).max()),
                                   "peak_fraction_of_proxy": float(abs(outward).max()/routing.ratings[index])}
        result[case] = (np.array(flows), frame, np.array(objective), stats)
    return result


def line_effect(routing, original, second, cuts):
    """Hold the achieved bus injections and DC transfers fixed. Report any resulting overload."""
    if (original.shape != (len(study.TIMES), routing.m-1) or second.shape != (len(study.TIMES), routing.m)
            or routing.ac[-1] != routing.m-1):
        raise ValueError("Expected a single passive line appended to the reference branches")
    rerouted = np.column_stack((original, np.zeros(len(original))))
    net = routing.incidence @ rerouted.T
    rerouted[:, routing.ac] = routing.passive_flows(routing.passive @ rerouted[:, routing.ac].T).T
    residual = float(np.abs(routing.incidence @ rerouted.T - net).max())
    overload = np.maximum(0., np.abs(rerouted)-routing.ratings)
    if residual > EQUATION_TOLERANCE_MW:
        raise ValueError("Adding the line changed the fixed bus injections")
    impact = {k: float(np.max(np.abs((second-rerouted) @ v))) for k, v in cuts.items()}
    return {"max_bus_change_mw": residual, "max_overload_mw": float(overload.max()),
            "quarters_over_limit": int((overload.max(axis=1) > EQUATION_TOLERANCE_MW).sum()),
            "max_reoptimized_vs_fixed_export_gap_mw": impact,
            "max_abs_bg_gr_change_at_fixed_injections_mw":
                float(np.max(np.abs(rerouted @ cuts["BG--GR"] - original @ cuts["BG--GR"][:-1])))}


def paired(first, second, meters, grid, *, same_problem=False):
    a, f, u, _ = first
    b, g, v, _ = second
    if a.shape != (len(study.TIMES), len(grid.branches)) or b.shape[1] < a.shape[1]:
        raise ValueError("Unmatched branch inventory")
    delta = np.abs(b[:, :a.shape[1]]-a)
    i, j = np.unravel_index(delta.argmax(), delta.shape)
    branch = grid.branches.iloc[j]
    change = (hourly(g) - meters).abs() - (hourly(f) - meters).abs()
    comparison = {"max_quarterly_export_difference_mw": float((g-f).abs().values.max()),
                  "max_common_branch_difference_mw": float(delta[i, j]),
                  "largest_branch_change": {"branch": branch.name, "kind": branch.kind,
                                            "utc_start": study.TIMES[i].isoformat(),
                                            "areas": grid.buses.area.loc[[branch.bus0, branch.bus1]].tolist(),
                                            "first_mw": float(a[i, j]), "second_mw": float(b[i, j]),
                                            "rating_mw": float(branch.rating_mw)},
                  "max_abs_objective_difference": float(abs(v-u).max()),
                  "mae_change_mw": float(change.values.mean()),
                  "mae_change_by_border_mw": change.mean().to_dict(),
                  "improved_hours": int((change < -EQUATION_TOLERANCE_MW).values.sum()),
                  "worse_hours": int((change > EQUATION_TOLERANCE_MW).values.sum())}
    if same_problem and not np.allclose(u, v, rtol=1e-7, atol=1e-4):
        raise ValueError("Solver objectives disagree")
    return comparison


def run(runs, grid_root, output, reference=REFERENCE, data=Path("data")):
    grid, cuts, samples, _, archived = study.inputs(reference, runs)
    second, topology = extend(grid)
    alternative = study.boundaries(second)
    report = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_development_only",
              "market_sha256": study.benchmark_hash(), "grid_sha256": study.GRID_HASH,
              "buses": len(grid.buses), "crossings": {k: int(abs(v).sum()) for k, v in cuts.items()},
              "added_line": topology, "hours_utc": [h.isoformat() for h in HOURS], "quarters_per_case": len(study.TIMES),
              "solutions": {}, "solver_changes": {}, "market_changes": {}, "grid_changes": {}, "input_checks": {}}
    for key, x, y in zip(("demand", "generation", "headroom", "supply", "absorption"),
                         zip(*(samples[t, "reference"] for t in study.TIMES), strict=True),
                         zip(*(samples[t, "both"] for t in study.TIMES), strict=True), strict=True):
        changes = np.abs(np.array(y)-np.array(x))
        report["input_checks"][key] = {"max_change_mw": float(changes.max()),
                                       "changed_quarters": int((changes.max(axis=1) > 1e-6).sum())}
    runs_checked = {}
    report["british_control"] = {}
    for label, network, boundary, extra in (("original", grid, cuts, None), ("extended", second, alternative, topology)):
        routing = GridRouting(network)
        for method in METHODS:
            suffix = "-second" if extra else ""
            folder = grid_root / ("grid-"+method.split("-")[1]+suffix+"-01")
            cases = read_run(folder, method, network, boundary, samples, routing, extra, archived)
            name = label+"_"+method
            runs_checked[name] = cases
            report["solutions"][name] = {"summary_sha256": _sha256(folder / "summary.json")}
            if extra:
                for case in study.CASES:
                    original = runs_checked["original_"+method][case][0]
                    cases[case][3]["fixed_injection_test"] = line_effect(routing, original, cases[case][0], boundary)
        ds, ipm = (runs_checked[label+"_"+method]["reference"][0] for method in METHODS)
        report["british_control"][label] = gb_check(network, routing, ds, ipm, boundary)
    net, _, proof = observations(data)
    if proof != json.loads(study.BENCHMARK.read_bytes())["evidence"]["initial"]:
        raise ValueError("Meter evidence does not match the archived market comparison")
    meters = observed(net)
    report["meter"] = {"evidence_digest": digest(proof), "product": "A11", "net_mw": meters.to_dict("list")}
    for name, cases in runs_checked.items():
        for case, (_, frame, _, stats) in cases.items():
            report["solutions"][name][case] = {**stats, **errors(hourly(frame), meters)}
        network = second if name.startswith("extended_") else grid
        report["market_changes"][name] = paired(cases["reference"], cases["both"], meters, network)
    for case in study.CASES:
        for label in ("original", "extended"):
            ds, ipm = (runs_checked[label+"_"+method][case] for method in METHODS)
            network = second if label == "extended" else grid
            report["solver_changes"][label+"_"+case] = paired(ds, ipm, meters, network, same_problem=True)
        for method in METHODS:
            old, new = (runs_checked[k+"_"+method][case] for k in ("original", "extended"))
            report["grid_changes"][method+"_"+case] = paired(old, new, meters, grid)
    with output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("runs", "grid-root", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--data", type=Path, default=Path("data"))
    run(**vars(parser.parse_args()))
