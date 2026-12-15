"""Solve the NO5 to NO2 flow ambiguity experiment without loading the March meters."""

import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd
import scipy

from euroenergy import cut_range, grid, zonal_flow
from euroenergy.norwegian_spatial import STUDY
from euroenergy.sources import _sha256


REFERENCE = Path("docs/benchmarks/march-2026-norwegian-spatial.json")
CASES = ("control", "both")
CHUNK = 24


def _fingerprint(model, label, signed):
    return {
        "schema_version": 1, "case": label, "objective": "minimum_redispatch_then_absolute_path_deviation",
        "bounds": "lower_and_upper_at_fixed_action_limits", "point_rule": "midpoint",
        "path_tolerance_mw": cut_range.PATH_TOLERANCE_MW, "residual_tolerance_mw": grid.EQUATION_TOLERANCE_MW,
        "bound_tolerance_mw": cut_range.BOUND_TOLERANCE_MW, "numpy": np.__version__, "scipy": scipy.__version__,
        "cut_branches": signed.to_dict(), "replay_sha256": model["sources"]["replay_sha256"],
        "grid_sha256": model["sources"]["grid_sha256"], "registry_sha256": model["sources"]["registry_sha256"],
        "spatial_files_sha256": model["spatial_files_sha256"] if label == "both" else {},
        "code_sha256": {p.name: hashlib.sha256(p.read_text(encoding="utf-8").encode()).hexdigest()
                        for p in (Path(__file__), Path(cut_range.__file__), Path(grid.__file__), Path(zonal_flow.__file__))},
    }


def _part(path, index, config, solve):
    if not path.exists():
        started = perf_counter()
        rows = [solve(i) for i in index]
        part = {"metadata": config, "first": index.start, "seconds": perf_counter() - started, "rows": rows}
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(part, allow_nan=False, sort_keys=True), encoding="utf-8")
        temp.replace(path)
    part = json.loads(path.read_bytes())
    if (part["first"] != index.start or part["metadata"] != config or len(part["rows"]) != len(index)
            or not np.isfinite(part["seconds"]) or part["seconds"] < 0):
        raise ValueError(f"{path.name} has different physical inputs, parameters or software")
    return part


def generate(replay, grid_dir, registry, crosswalk, country_assignments, spatial, output, label):
    reference = json.loads(REFERENCE.read_bytes())
    folders = ((replay, reference["sources"]["replay_sha256"]), (grid_dir, reference["sources"]["grid_sha256"]),
               (spatial, reference["spatial_files_sha256"]))
    if label not in CASES or any(_sha256(folder / f) != h for folder, hashes in folders for f, h in hashes.items()):
        raise ValueError("Expected the archived March split replay, grid and Norwegian weights")
    allocation = ({"norway_spatial": spatial, "spatial_demand": "all", "spatial_hydro": True}
                  if label == "both" else {})
    region, powers, boundary, signed, _, timeline, digest, _ = zonal_flow._prepare_regional_flow(
        replay, grid_dir, registry, crosswalk, "NO5", "NO2", country_assignments=country_assignments,
        preserve_net=True, **allocation,
    )
    if not timeline.equals(STUDY) or digest != reference["sources"]["registry_sha256"]:
        raise ValueError("Unexpected regional dates or registry")
    directions = boundary.anchor(region)
    config = _fingerprint(reference, label, signed)
    config["dispatch_sha256"] = hashlib.sha256(powers.astype("<f8").tobytes() + boundary.targets.astype("<f8").tobytes()).hexdigest()

    def solve(i):
        return cut_range.cut_range(region, powers[i], (directions, boundary.targets[i]), signed)

    dest = output / label
    dest.mkdir(parents=True, exist_ok=True)
    records, seconds = [], 0.
    for i in range(0, len(timeline), CHUNK):
        index = range(i, min(i + CHUNK, len(timeline)))
        part = _part(dest / f"part-{i:04d}.json", index, config, solve)
        seconds += part["seconds"]
        records.extend(part["rows"])
        if index.stop % 96 == 0:
            print(label, index.stop, "quarters", round(seconds, 2), "solve seconds", flush=True)
    table = pd.DataFrame(records, index=timeline)
    table.index.name = "utc_start"
    table["midpoint_mw"] = (table.lower_mw + table.upper_mw) / 2
    path = dest / "solutions.csv"
    table.to_csv(path, lineterminator="\n")
    receipt = {**config, "quarters": len(timeline), "solve_seconds": seconds, "solutions_sha256": _sha256(path)}
    (dest / "receipt.json").write_text(json.dumps(receipt, sort_keys=True, indent=2, allow_nan=False) + "\n",
                                       encoding="utf-8")
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("replay", "grid-dir", "registry", "crosswalk", "country-assignments", "spatial", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--cases", nargs="+", choices=CASES, default=CASES)
    args = vars(parser.parse_args())
    for name in args.pop("cases"):
        generate(**args, label=name)
