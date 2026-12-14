"""Cross-check registry-enabled runs against the original market and continuous dispatch."""

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.planning_identity import REGISTRY, metadata, read_identity
from euroenergy.scenario_run import (
    ARCHIVE_NAME, INDEX_NAME, MARKET_INPUT_FIELDS, WINDOW_FIELDS, _load_archive_window,
)
from euroenergy.sources import _sha256


def opening_input(source, scenario, output=None):
    """Derive or independently hash the opening experiment with the original storage horizon."""
    from contextlib import nullcontext

    master = json.loads((scenario / "summary.json").read_bytes())
    if _sha256(source) != master["scenario_sha256"]:
        raise ValueError("Opening experiment needs the original scenario inputs")
    bounds = {k: master[k] for k in ("start", "end_exclusive")}
    prefix = b'{"storage_minimum_envelope_utc":' + json.dumps(bounds).encode() + b','
    digest = hashlib.sha256(prefix)
    with source.open("rb") as src:
        if src.read(1) != b"{":
            raise ValueError("Expected the archived JSON object")
        with (output.open("xb") if output is not None else nullcontext()) as stream:
            if stream:
                stream.write(prefix)
            while chunk := src.read(1024 * 1024):
                digest.update(chunk)
                if stream:
                    stream.write(chunk)
    return digest.hexdigest()


def _check_assignment(folder, assignment):
    summary = json.loads((folder / "summary.json").read_bytes())
    if summary["planning_assignment"] != assignment:
        raise ValueError(f"Different planning reference in {folder}")
    return summary


def _replay(original, linked, assignment):
    summary = _check_assignment(linked, assignment)
    if summary["replay_intervals"] != 672 or len(summary["market_areas"]) != 47:
        raise ValueError("Expected the joint March replay")
    result = {}
    for key in ("price_comparison", "native_prices", "grid_borders", "grid_branches", "grid_redispatch"):
        name = key + ".csv"
        if _sha256(original / name) != _sha256(linked / name):
            raise ValueError(f"Different physical or price export {key}")
        result[name] = _sha256(linked / name)
    mapping = assignment["bidding_zone_to_node"]
    for key in ("zonal_clearing", "generation_dispatch", "border_exchanges"):
        name = key + ".csv"
        reference = pd.read_csv(original / name)
        annotated = pd.read_csv(linked / name)
        pd.testing.assert_frame_equal(reference, annotated[reference.columns], check_exact=True)
        for endpoint in (["area"] if "area" in reference else ["origin", "destination"]):
            prefix = "" if endpoint == "area" else endpoint + "_"
            zones = annotated[endpoint].where(annotated[endpoint].isin(mapping))
            if (not zones.map(mapping).equals(annotated[prefix + "reference_planning_node"])
                    or not zones.map(BIDDING_ZONE_EIC).equals(annotated[prefix + "bidding_zone_eic"])):
                raise ValueError(f"Unmatched planning label in {key}")
        result[name] = {"identical_original_rows": len(reference), "sha256": _sha256(linked / name)}
    return result


def _first_window(root):
    with ZipFile(root / ARCHIVE_NAME) as archive:
        return _load_archive_window(archive, 1, (*WINDOW_FIELDS, *MARKET_INPUT_FIELDS, "initial_mwh",
                                                 "minimum_energy_mwh", "maximum_energy_mwh", "inflow_mw"), True)


def _reproduce_day(scenario, work, assignment, inputs):
    original = _first_window(scenario)
    master = json.loads((scenario / "summary.json").read_bytes())
    expected = {"short": master["scenario_sha256"], "matched": opening_input(inputs, scenario)}
    report = {}
    for label, folder in (("short", "solve-01"), ("matched", "solve-02")):
        path = work / folder
        result = _check_assignment(path, assignment)
        if (result["scenario_sha256"] != expected[label] or result["variants"] or master["variants"]
                or result["start"] != master["start"] or result["areas"] != master["areas"]
                or result["intervals"] != 192 or result["lookahead_hours"] != 48):
            raise ValueError("Expected the same 48-hour opening window")
        if label == "matched" and result["storage_minimum_envelope_utc"] != {
            k: master[k] for k in ("start", "end_exclusive")
        }:
            raise ValueError("Different storage horizon")
        fresh = _first_window(path)
        if any(fresh[k].shape != v.shape for k, v in original.items()):
            raise ValueError("Different opening window shape")
        maxima = {k: float(np.max(np.abs(fresh[k] - v))) for k, v in original.items()}
        if not np.isfinite(list(maxima.values())).all():
            raise ValueError("Non-finite opening window")
        if label == "matched" and max(maxima.values()) > 1e-6:
            raise ValueError("Full-horizon opening solution differs from the original")
        report[label] = {"scenario_sha256": result["scenario_sha256"], "max_difference": maxima,
                         "committed_quarters": 96, "lookahead_quarters": 192,
                         "changed_openings": int((abs(original["initial_mwh"] - fresh["initial_mwh"]) > 1e-6).sum())}
    return report


def _switch(directory, assignment):
    result = _check_assignment(directory, assignment)
    if result["intervals"] != 8:
        raise ValueError("Expected four quarters on either side of the phase change")
    labels = {n: z for z, n in assignment["bidding_zone_to_node"].items()}
    report = {}
    for table in ("prices", "generation", "storage", "exchanges"):
        rows = pd.read_csv(directory / f"{table}.csv.gz", parse_dates=["utc_start"])
        expected = np.where(rows.utc_start.dt.year == 2029, 2028, 2030)
        if not np.array_equal(rows.planning_year, expected) or set(expected) != {2028, 2030}:
            raise ValueError(f"Wrong planning year on {table}")
        for endpoint in (["area"] if table != "exchanges" else ["origin", "destination"]):
            prefix = "" if endpoint == "area" else endpoint + "_"
            zones = rows[endpoint].map(labels)
            if (not zones.equals(rows[prefix + "historical_zone_reference"])
                    or not zones.map(BIDDING_ZONE_EIC).equals(rows[prefix + "historical_zone_eic"])):
                raise ValueError("Different historical reference")
        report[table] = len(rows)
    for link in ("ITCA--ITS1", "ITCA--ITSI"):
        other = "--".join(reversed(link.split("--")))
        selected = rows.loc[rows.border.isin([link, other])].copy()
        active = selected.lower_mw.ne(0) | selected.upper_mw.ne(0)
        if (len(selected) != 16 or not selected[active].groupby("utc_start").size().eq(1).all()
                or not active.equals(selected.border.eq(link) == selected.planning_year.eq(2028))):
            raise ValueError("Reversed link counted twice or assigned to the wrong phase")
    return report


def _coverage(audit, identity):
    phases = audit["phases"]
    if (sum(p["quarters"] for p in phases.values()) != 844224
            or set(phases) != {p["profile"] for p in identity["phases"]}):
        raise ValueError("Missing planning quarters")
    inventory = {}
    mapped = {n: z for z, n in identity["bidding_zone_to_node"].items()}
    for node, kind in identity["planning_nodes"].items():
        blocks = {y: p["nodes"][node] for y, p in phases.items()}
        active = [y for y, row in blocks.items() if row["connected"]]
        energy = {k: sum(row[k] for row in blocks.values()) for k in phases["2026"]["totals"]}
        unused = not active and all(abs(v) < 1e-6 for v in energy.values())
        inventory[node] = {"kind": kind, "zone_reference": mapped.get(node), "connected_phases": active,
                           "status": "inferred_reference" if node in mapped else
                           "unused" if unused else "planning_only", **energy}
    return {"by_phase": {y: {k: v for k, v in p.items() if k != "nodes"} for y, p in phases.items()},
            "nodes": inventory}


def benchmark(scenario, original, work, output, inputs):
    identity = read_identity(REGISTRY)
    assignment = metadata(identity)
    audit = json.loads((work / "audit-01.json").read_bytes())
    if (audit["assignment"] != assignment or audit["archive_sha256"] != _sha256(scenario / ARCHIVE_NAME)
            or audit["index_sha256"] != _sha256(scenario / INDEX_NAME)
            or audit["summary_sha256"] != _sha256(scenario / "summary.json")):
        raise ValueError("Continuous archive changed since the audit")
    report = {"schema_version": 1, "scope": "Historical identity and physical planning compatibility",
              "continuous": {k: v for k, v in audit.items() if k != "phases"},
              "audit_sha256": _sha256(work / "audit-01.json"),
              "replay": _replay(original, work / "replay-01", assignment),
              "opening_window": _reproduce_day(scenario, work, assignment, inputs),
              "year_boundary_export_rows": _switch(work / "switch-01", assignment), **_coverage(audit, identity)}
    with output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(report, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario-dir", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--original-replay", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    benchmark(args.scenario_dir, args.original_replay, args.work, args.output, args.inputs)
