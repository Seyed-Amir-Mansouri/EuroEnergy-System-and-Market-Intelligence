"""Apply the frozen French allocation design without using regional evaluation outcomes."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.french_archive import DEFAULT
from euroenergy.french_geography import REGIONS, checked_areas
from euroenergy.french_observations import BALANCE, LOAD
from euroenergy.french_spatial import FUELS, allocate, market_values
from euroenergy.french_window_data import check_gaps, read_rte
from euroenergy.french_windows import FINGERPRINT, PLAN, ROOT, period, windows
from euroenergy.source_contract import summarize
from euroenergy.sources import _sha256


CASES = ("equal_sites", "profile_and_generation", "prior_load_and_generation")
PRIMARY = ("load", "generation", "net_import")


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def joint(root, window):
    spec = windows()[window]
    middle = "nordic-independent-2026/controls-01" if window == "august" else "independent-2026"
    path = root / middle / window / "comparison.json"
    if _sha256(path) != spec["comparison_sha256"]:
        raise ValueError(f"{window} differs from the frozen 47-area replay")
    files = json.loads(path.read_bytes())["results"]["joint"]["sha256"]
    return path.parent / "joint", files


def _prepare(buses, folder, root, output, records, window, spec):
    report = {"role": spec["role"], "inputs": {}, "status": "unscored"}

    def get(purpose):
        data, entries, provenance = read_rte(folder, window, purpose)
        records.extend(entries)
        report["inputs"][purpose] = provenance
        return data

    prior = get("calibration")
    if prior is None:
        return report
    prior = prior[[LOAD, *FUELS]]
    if spec["role"] == "fresh":
        national = get("national")
        if national is None:
            return report
        supply = national[list(FUELS)]
        # No headroom observations in this conditional allocation test. Never export or solve with these zeros.
        market = (national[LOAD], supply, supply * 0.)
    else:
        directory, files = joint(root, window)
        clock = pd.date_range(*period(window, "evaluation"), freq="15min", inclusive="left")
        report["comparison_sha256"] = spec["comparison_sha256"]
        market = market_values(directory, files, clock, spec["comparison_sha256"])[:3]
    destination = output / window
    destination.mkdir()
    load, generation, _ = market
    step_hours = 168 / len(load)
    report.update(intervals=len(load), national_load_mwh=float(load.sum() * step_hours),
                  national_generation_mwh=float(generation.sum().sum() * step_hours), cases={})
    unresolved = buses.region.isna().to_numpy()
    for name, powers, _, gap, duration in allocate(buses, None, market, prior, cases=CASES):
        path = destination / (name + ".npz")
        extra = {"headroom_mw": powers[2]} if spec["role"] == "transfer" else {}
        np.savez_compressed(path, bus_ids=np.asarray(buses.index, dtype=str),
                            utc_start_ns=load.index.as_unit("ns").asi8,
                            load_mw=powers[0], generation_mw=powers[1], **extra)
        report["cases"][name] = {
            "arrays_sha256": _sha256(path), "max_national_change_mw": gap, "allocation_seconds": duration,
            "unassigned_load_mwh": float(powers[0][:, unresolved].sum() * step_hours),
            "unassigned_generation_mwh": float(powers[1][:, unresolved].sum() * step_hours),
        }
    report["status"] = "allocated"
    return report


def read_arrays(path, expected, buses, clock, *, grid):
    if _sha256(path) != expected:
        raise ValueError("French bus allocations have changed")
    fields = ["load_mw", "generation_mw"] + (["headroom_mw"] if grid else [])
    with np.load(path, allow_pickle=False) as data:
        if (set(data.files) != {"bus_ids", "utc_start_ns", *fields}
                or not np.array_equal(data["bus_ids"], buses)
                or not np.array_equal(data["utc_start_ns"], clock.as_unit("ns").asi8)):
            raise ValueError("French bus identifiers, clock or quantities changed")
        arrays = tuple(data[key] for key in fields)
    if any(v.shape != (len(clock), len(buses)) or not np.isfinite(v).all() or v.min() < -1e-6 for v in arrays):
        raise ValueError("Invalid allocation values")
    return arrays


def metrics(error, keep):
    if (error.shape != (336, 12) or not np.isfinite(error.values).all() or not error.index.equals(keep.index)
            or not error.columns.equals(keep.columns) or not keep.values.any()):
        raise ValueError("Expected complete paired native French panels")
    absolute = error.abs()
    daily = absolute.groupby(absolute.index.strftime("%Y-%m-%d")).mean().mean(axis=1)
    return {"pairs": error.size, "mae_mw": float(absolute.values.mean()), "bias_mw": float(error.values.mean()),
            "regional_mae_mw": absolute.mean().to_dict(), "daily_mae_mw": daily.to_dict(),
            "within_5mw_balance_mae_mw": float(absolute.values[keep.values].mean())}


def score(arrays, buses, clock, actual):
    if len(clock) not in (336, 672):
        raise ValueError("Expected 336 half-hours or 672 quarters")
    expected = pd.MultiIndex.from_product([clock[::len(clock) // 336], REGIONS])
    if not actual.index.equals(expected):
        raise ValueError("Incomplete RTE evaluation week")

    def aggregate(values):
        by_region = pd.DataFrame(values.T, index=buses.index, columns=clock).groupby(buses.region).sum().T
        return by_region.groupby(clock.floor("30min")).mean()

    demand, generation = map(aggregate, arrays[:2])
    keep = (actual.drop(columns=LOAD).sum(axis=1) - actual[LOAD]).abs().le(5).unstack()
    errors = {
        "load": demand - actual[LOAD].unstack(),
        "generation": generation - actual[list(FUELS)].sum(axis=1).unstack(),
        "net_import": demand - generation - actual[BALANCE].unstack(),
        "load_with_pumping": demand - (actual[LOAD] - actual.pompage).unstack(),
    }
    return {"within_5mw_balance_pairs": int(keep.values.sum()),
            **{name: metrics(diff, keep) for name, diff in errors.items()}}


def improvements(cases):
    control, candidate = cases[CASES[0]], cases[CASES[1]]
    return {key: candidate[key]["mae_mw"] < control[key]["mae_mw"] for key in PRIMARY}


def run(folder, checks, areas, root, output):
    spec = windows()
    buses, _, geo = checked_areas(DEFAULT, areas)
    if geo["bus_areas_sha256"] != json.loads(PLAN.read_bytes())["bus_areas_sha256"]:
        raise ValueError("Different French bus mapping")
    output.mkdir(parents=True, exist_ok=False)
    records = []
    panels = {w: _prepare(buses, folder, root, output, records, w, item) for w, item in spec.items()}
    report = {"schema_version": 1, "forecast_eligible": False, "plan_sha256": FINGERPRINT,
              "bus_areas_sha256": geo["bus_areas_sha256"], "buses": len(buses),
              "unassigned_buses": int(buses.region.isna().sum()), "windows": panels}
    save(output / "allocations.json", report)
    # All cases and all usable weeks have been fixed to disk before evaluation begins.
    for window, panel in panels.items():
        observation, entries, details = read_rte(folder, window, "evaluation")
        records.extend(entries)
        panel["evaluation"] = details
        if observation is None or panel["status"] != "allocated":
            panel["status"] = "unscored"
            print(window, "unscored", panel["inputs"]["calibration"].get("issue", details.get("issue")), flush=True)
            continue
        physical = panel["role"] == "transfer"
        clock = pd.date_range(*period(window, "evaluation"), freq="15min" if physical else "30min", inclusive="left")
        for label, item in panel["cases"].items():
            arrays = read_arrays(output / window / (label + ".npz"), item["arrays_sha256"],
                                 buses.index, clock, grid=physical)
            item.update(score(arrays, buses, clock, observation))
            print(window, label, *(round(item[k]["mae_mw"], 3) for k in PRIMARY), flush=True)
        panel.update(status="scored", improved=improvements(panel["cases"]))
    report["primary_success"] = all(p["status"] == "scored" and all(p["improved"].values())
                                    for p in panels.values() if p["role"] == "fresh")
    report.update(evidence=summarize(records), gap_checks=check_gaps(checks))
    save(output / "evidence.json", records)
    save(output / "summary.json", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("folder", "checks", "areas", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--root", type=Path, default=ROOT)
    run(**vars(parser.parse_args()))
