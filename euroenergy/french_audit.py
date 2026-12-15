"""Cross-check repeat allocations, native regional errors and directional cuts from saved flows."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.french_archive import DEFAULT
from euroenergy.french_geography import REGIONS, checked_areas
from euroenergy.french_independent import CASES, PRIMARY, joint, read_arrays, save
from euroenergy.french_meters import meters
from euroenergy.french_window_data import check_gaps, read_rte
from euroenergy.french_windows import BORDERS, FINGERPRINT, PLAN, ROOT, period, windows
from euroenergy.source_contract import summarize
from euroenergy.sources import _sha256


def _check(actual, expected):
    if np.shape(actual) != np.shape(expected) or not np.allclose(actual, expected, atol=1e-6, rtol=0):
        raise ValueError("Reconstructed French quantities disagree")


def _load(paths):
    regional, grid, meter = paths
    panels, network, results = [json.loads((p / "summary.json").read_bytes()) for p in paths]
    if (any(d["plan_sha256"] != FINGERPRINT or d["forecast_eligible"] is not False
            for d in (panels, network, results))
            or set(panels["windows"]) != set(windows())
            or results.pop("grid_sha256") != _sha256(grid / "summary.json")
            or network.pop("allocation_sha256") != _sha256(regional / "summary.json")
            or results.pop("allocation_sha256") != _sha256(regional / "summary.json")):
        raise ValueError("Changed scope or result chain")
    durations = {"allocations": {}, "grid": {}}
    for path, data in [(regional, panels), (meter, results)]:
        if summarize(json.loads((path / "evidence.json").read_bytes())) != data["evidence"]:
            raise ValueError("Changed evidence inventory")
    for w, item in panels["windows"].items():
        if "cases" in item:
            if list(item["cases"]) != list(CASES):
                raise ValueError("Incomplete French allocation comparison")
            durations["allocations"][w] = {}
            for case, values in item["cases"].items():
                if _sha256(regional / w / (case + ".npz")) != values["arrays_sha256"]:
                    raise ValueError("Different French allocation files")
                durations["allocations"][w][case] = values.pop("allocation_seconds")
    for w, data in network["windows"].items():
        if _sha256(grid / (w + ".npz")) != data["flows_sha256"]:
            raise ValueError("Different branch flow arrays")
        durations["grid"][w] = {}
        for case in CASES[:2]:
            times = [s[case].pop("solve_seconds") for s in data["samples"]]
            total = results["windows"][w]["comparison"]["cases"][case].pop("solve_seconds")
            if not all(np.isfinite(t) and t > 0 for t in times) or sum(times) != total:
                raise ValueError("Invalid constrained solver runtimes")
            durations["grid"][w][case] = total
    return (panels, network, results), durations


def _national(root, w, clock):
    directory, files = joint(root, w)

    def totals(name, cols):
        path = directory / name
        if _sha256(path) != files[name]:
            raise ValueError("Market table no longer matches the reference")
        rows = pd.read_csv(path, parse_dates=["utc_start"])
        result = rows.loc[rows.area.eq("FR")].groupby("utc_start")[cols].sum()
        if not result.index.equals(clock):
            raise ValueError("Missing French dispatch intervals")
        return result

    load = totals("zonal_clearing.csv", ["demand_mw", "unserved_mw"])
    gen = totals("generation_dispatch.csv", ["generation_mw", "available_mw"])
    return (load.demand_mw - load.unserved_mw, gen.generation_mw, gen.available_mw - gen.generation_mw)


def _regional(directory, w, panel, buses, reference, actual):
    physical = panel["role"] == "transfer"
    clock = pd.date_range(*period(w, "evaluation"), freq="15min" if physical else "30min", inclusive="left")
    gross = actual[["thermique", "bioenergies", "nucleaire", "hydraulique", "eolien", "solaire"]].sum(axis=1)
    target = (actual.consommation, gross, actual.ech_physiques, actual.consommation - actual.pompage)
    accepted = (gross + actual.ech_physiques + actual.pompage - actual.consommation).abs().le(5).values
    unplaced = buses.region.isna().values
    for case, evidence in panel["cases"].items():
        arrays = read_arrays(directory / w / (case + ".npz"), evidence["arrays_sha256"], buses.index, clock, grid=physical)
        for power, national in zip(arrays, reference, strict=True):
            _check(power.sum(axis=1), national)
            _check(power[:, unplaced], np.outer(national, buses.control_weight[unplaced]))
        # Directly add each region's columns and average adjacent quarters in chronological order.
        demand, generation = (np.column_stack([x[:, buses.region.eq(code).fillna(False).to_numpy(dtype=bool)].sum(axis=1)
                                              for code in REGIONS]).reshape(336, -1, 12).mean(axis=1).ravel()
                              for x in arrays[:2])
        for key, model, observed in zip((*PRIMARY, "load_with_pumping"),
                                         (demand, generation, demand - generation, demand), target, strict=True):
            errors = model - observed.to_numpy()
            scores = evidence[key]
            if scores["pairs"] != 4032 or evidence["within_5mw_balance_pairs"] != int(accepted.sum()):
                raise ValueError("Different sample sizes")
            _check(errors.mean(), scores["bias_mw"])
            absolute = np.abs(errors)
            _check(absolute.mean(), scores["mae_mw"])
            _check(absolute[accepted].mean(), scores["within_5mw_balance_mae_mw"])
            _check(absolute.reshape(7, -1).mean(axis=1), list(scores["daily_mae_mw"].values()))
            _check(absolute.reshape(-1, 12).mean(axis=0), [scores["regional_mae_mw"][c] for c in REGIONS])


def _grid(path, root, w, data, comparison, observed):
    folder, _ = joint(root, w)
    original = folder / "grid_branches.csv"
    if _sha256(original) != data["grid_branches_sha256"]:
        raise ValueError("Different grid control file")
    links = pd.read_csv(original, index_col="branch", float_precision="round_trip")
    clock = pd.date_range(*period(w, "meter"), freq="15min", inclusive="left")[48::96]
    with np.load(path / (w + ".npz"), allow_pickle=False) as archive:
        if (list(archive["branches"]) != list(links.index) or list(archive["cases"]) != list(CASES[:2])
                or not np.array_equal(archive["utc_start_ns"], clock.as_unit("ns").asi8)):
            raise ValueError("Unexpected branch ids or samples")
        flow = archive["flow_mw"]
    if (flow.shape != (7, 2, len(links)) or not np.isfinite(flow).all()
            or np.any(np.abs(flow) > links.rating_mw.to_numpy() + 1e-4)):
        raise ValueError("Invalid repeated branch solutions")
    _check(flow[0, 0], links.constrained_flow_mw)
    outgoing = links.area0.eq("FR")
    incoming = links.area1.eq("FR")
    cut = outgoing ^ incoming
    neighbour = links.area1.where(outgoing, links.area0).replace({"IT-North": "IT-NORD"})
    if set(neighbour[cut]) != set(data["paths"]) or set(data["paths"]) - set(BORDERS):
        raise ValueError("Unaccounted French boundary")
    signed = flow[:, :, cut.values] * np.where(outgoing[cut], 1, -1)
    values = {}
    for key in data["paths"]:
        mask = neighbour[cut].eq(key).values
        if int(mask.sum()) != data["paths"][key]:
            raise ValueError("Changed French corridor")
        values[key] = signed[:, :, mask].sum(axis=2)
        for i, sample in enumerate(data["samples"]):
            if pd.Timestamp(sample["utc_start"]) != clock[i]:
                raise ValueError("Wrong snapshot time")
            _check(values[key][i], [sample[case]["net_exports_mw"][key] for case in CASES[:2]])
    for idx, case in enumerate(CASES[:2]):
        report = comparison["cases"][case]
        if set(report["by_border"]) != set(observed).intersection(values):
            raise ValueError("Changed metered comparison")
        errors = []
        for key, row in report["by_border"].items():
            delivered = observed[key].loc[clock].values
            _check(delivered, comparison["observed_exports_mw"][key])
            diff = values[key][:, idx] - delivered
            _check([diff.size, np.abs(diff).mean(), diff.mean(), np.abs(diff).max()],
                   [row[k] for k in ("pairs", "mae_mw", "bias_mw", "max_abs_mw")])
            errors.extend(diff)
        _check(np.abs(errors).mean(), report["overall"]["mae_mw"])
        for field in ("up_mwh", "down_mwh", "unserved_mwh", "artificial_mwh"):
            _check(sum(s[case][field] for s in data["samples"]), report[field])
    return {key: float(np.diff(x, axis=1).mean()) for key, x in values.items()}


def run(first, second, areas, folder, checks, archive, retry, root, output):
    if any(p.samefile(q) for p, q in zip(first, second, strict=True)):
        raise ValueError("Two separate sets of allocations, grid flows and meter scores required")
    result, timings = _load(first)
    repeat, second_times = _load(second)
    if result != repeat:
        raise ValueError("French results or files differ on repeat")
    regional, grid, meter = result
    buses, _, mapping = checked_areas(DEFAULT, areas)
    if (mapping["bus_areas_sha256"] != json.loads(PLAN.read_bytes())["bus_areas_sha256"]
            or mapping["bus_areas_sha256"] != regional["bus_areas_sha256"]
            or regional["gap_checks"] != check_gaps(checks)):
        raise ValueError("Different geography or RTE archive diagnostics")
    rte_records, evaluation_records, a11_records, shifts, fresh = [], [], [], {}, []
    for w, spec in windows().items():
        item = regional["windows"][w]
        data = {}
        purposes = ("calibration", "national", "evaluation") if spec["role"] == "fresh" else ("calibration", "evaluation")
        for purpose in purposes:
            if purpose == "national" and data["calibration"] is None:
                continue
            data[purpose], rows, info = read_rte(folder, w, purpose)
            if purpose == "evaluation":
                evaluation_records.extend(rows)
            else:
                rte_records.extend(rows)
            expected = item["evaluation"] if purpose == "evaluation" else item["inputs"][purpose]
            if expected != info:
                raise ValueError("Different RTE archive")
        ready = all(d is not None for d in data.values())
        if item["role"] != spec["role"] or ready != (item["status"] == "scored"):
            raise ValueError("Different eligibility or role")
        if spec["role"] == "transfer":
            observed, rows, info = meters(w, archive, retry)
            a11_records.extend(rows)
            scored = meter["windows"][w]
            if ({k: v for k, v in scored.items() if k != "comparison"} != info
                    or ready != (w in grid["windows"]) or ready != ("comparison" in scored)):
                raise ValueError("Different A11 evidence or sample selection")
        if not ready:
            if spec["role"] == "fresh":
                fresh.append(False)
            continue
        if spec["role"] == "fresh":
            national = data["national"]
            reference = (national.consommation, national.drop(columns=["consommation", "pompage", "ech_physiques"]).sum(axis=1))
            control, candidate = [item["cases"][k] for k in CASES[:2]]
            fresh.append(all(control[k]["mae_mw"] > candidate[k]["mae_mw"] for k in PRIMARY))
        else:
            reference = _national(root, w, pd.date_range(*period(w, "meter"), freq="15min", inclusive="left"))
            shifts[w] = _grid(first[1], root, w, grid["windows"][w], scored["comparison"], observed)
        _regional(first[0], w, item, buses, reference, data["evaluation"])
    # The allocation workflow seals all inputs before reading any regional evaluation data.
    if (summarize(rte_records + evaluation_records) != regional["evidence"]
            or summarize(a11_records) != meter["evidence"]
            or len(fresh) != 2 or all(fresh) != regional["primary_success"]):
        raise ValueError("Inventory or primary result mismatch")
    if output.exists():
        raise FileExistsError(output)
    save(output, {"schema_version": 1, "forecast_eligible": False, "plan_sha256": FINGERPRINT,
                  "identical_arrays_and_scores": True, "seconds": [timings, second_times],
                  "regional": regional, "grid": grid, "meter": meter, "mean_export_shift_mw": shifts})
    print("Verified", output, shifts, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("first", "second"):
        parser.add_argument("--" + key, type=Path, nargs=3, metavar=("REGIONAL", "GRID", "METERS"), required=True)
    for key in ("areas", "folder", "checks", "archive", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--retry", type=Path)
    parser.add_argument("--root", type=Path, default=ROOT)
    run(**vars(parser.parse_args()))
