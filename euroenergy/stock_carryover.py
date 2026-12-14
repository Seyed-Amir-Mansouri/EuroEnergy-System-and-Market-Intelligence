"""Check how the February 2043 NOS3 policy affects the following month."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.planning_identity import REGISTRY, metadata, read_identity
from euroenergy.scenario_run import (
    ARCHIVE_NAME, INDEX_NAME, WINDOW_FIELDS, _load_archive_window, _read_archive_index,
)
from euroenergy.sources import _sha256
from euroenergy.stock_native_validation import PARENT, _changes, _effect, _period
from euroenergy.stock_reference import STORE, native_receipt
from euroenergy.stock_validation import (
    HARD, PENALTY, ROLES, TARGET, _difference, _read, _verify,
)


START = pd.Timestamp("2043-02-01T00:00Z")
MARCH = pd.Timestamp("2043-03-01T00:00Z")
STOP = pd.Timestamp("2043-04-01T00:00Z")
END = pd.Timestamp("2043-04-03T23:00Z")
QUARTER = pd.Timedelta(minutes=15)
FIELDS = (*WINDOW_FIELDS, *HARD, TARGET, PENALTY)


def _extract(root, areas, digest, start, end):
    summary = _read(root / "summary.json")
    if summary["areas"] != areas or summary["scenario_sha256"] != digest:
        raise ValueError(f"{root} has different geography or configuration")
    calendar = _read_archive_index(root, summary)
    selected = calendar[(calendar.utc_start < end) & (calendar.utc_end > start)]
    if (selected.empty or selected.iloc[0].utc_start > start or selected.iloc[-1].utc_end < end):
        raise ValueError("Missing scored quarters")
    collected = {k: [] for k in FIELDS}
    with ZipFile(root / ARCHIVE_NAME) as archive:
        for row in selected.itertuples(index=False):
            first = max(0, int((start - row.utc_start) / QUARTER))
            last = min(row.intervals, int((end - row.utc_start) / QUARTER))
            block = _load_archive_window(archive, row.window, FIELDS, True)
            for key, values in block.items():
                collected[key].append(values[first:last])
    arrays = {k: np.concatenate(v) for k, v in collected.items()}
    if any(len(v) != (end - start) // QUARTER or not np.isfinite(v).all() for v in arrays.values()):
        raise ValueError("Incomplete committed market or storage array")
    return arrays


def _check_followthrough(control, previous, corrected, slot, march):
    maxima = {}
    for key in HARD:
        maxima[key] = max(_difference(case[key], control[key], key) for case in (previous, corrected))
    if control[TARGET].any():
        raise ValueError("Unexpected control stock policy")
    _difference(previous[PENALTY], corrected[PENALTY], PENALTY)
    for case in (previous, corrected):
        active = case[TARGET] > 0.
        expected = np.zeros_like(active)
        expected[95:march + 192:96, slot] = True
        if not np.array_equal(active, expected) or (case[TARGET] < 0.).any():
            raise ValueError("Reserve policy extended beyond the original 30 checkpoints")
    return maxima


def compare(prior, work, native_report):
    prefix, receipt = native_receipt(prior, 2043)
    study = _read(native_report)["years"]["2043"]
    scope = _read(prior / f"{prefix}.through-mar-followthrough-audit.json")
    base = work / "native-no5-2043"
    extended = base / "through-march"
    original = prior / (PARENT + "-2043-first-half-balance")
    previous = prior / (prefix + "-followthrough-through-mar-balance")
    roots = [original, previous, extended]
    audit = _read(base / "march-physical.json")
    digest = study["runs"]["NO5"]["configuration_sha256"]
    assignment = metadata(read_identity(REGISTRY))
    summary = _verify(extended, audit, digest, pd.Timestamp(receipt["start"]), END)
    stores = list(summary["end_storage_mwh"])
    areas = summary["areas"]
    hashes = [scope["baseline_archive_sha256"], scope["physical_audit"]["archive_sha256"],
              audit["archive_sha256"]]
    if (assignment != summary["planning_assignment"] or assignment != audit["planning_assignment"]
            or _sha256(base / "scenario.json") != digest
            or list(receipt["opening_storage_mwh"]) != stores or len(stores) != 141 or len(areas) != 120
            or _sha256(base / "trial" / ARCHIVE_NAME) != study["runs"]["NO5"]["archive_sha256"]
            or scope["original_archive_sha256"] != study["runs"]["NO3"]["archive_sha256"]
            or scope["physical_audit"]["index_sha256"] != _sha256(previous / INDEX_NAME)
            or any(_sha256(path / ARCHIVE_NAME) != expected
                   for path, expected in zip(roots[:2], hashes[:2], strict=True))):
        raise ValueError("Different February archives or follow-up study")
    slot = stores.index(STORE)
    march = int((MARCH - START) // QUARTER)
    inputs = [receipt["source_config_sha256"], receipt["config_sha256"]["target"], digest]
    cases = [_extract(root, areas, key, START, STOP) for root, key in zip(roots, inputs, strict=True)]
    maximum = _check_followthrough(*cases, slot, march)
    runs = {}
    for role, arrays, key, path, archive in zip(ROLES, cases, inputs, roots, hashes, strict=True):
        short = base / "trial" if role == "NO5" else prior / (prefix + ("-target" if role == "NO3" else "-control"))
        short_key = study["runs"][role]["configuration_sha256"]
        if (_sha256(short / ARCHIVE_NAME) != study["runs"][role]["archive_sha256"]
                or _sha256(short / INDEX_NAME) != study["runs"][role]["index_sha256"]):
            raise ValueError(f"Different short {role} archive")
        original_month = _extract(short, areas, short_key, START, MARCH)
        differences = {k: _difference(arrays[k][:march], original_month[k], k) for k in FIELDS}
        runs[role] = {"configuration_sha256": key, "archive_sha256": archive,
                      "index_sha256": _sha256(path / INDEX_NAME), "february_reproduction": differences,
                      "february": _period(arrays, areas, slot, slice(0, march)),
                      "march": _period(arrays, areas, slot, slice(march, None)),
                      "both": _period(arrays, areas, slot, slice(None))}
    return {"schema_version": 1, "basis": "retrospective_planning_sensitivity",
            "source_receipt_sha256": study["inputs"]["receipt_sha256"],
            "registry_sha256": assignment["canonical_sha256"], "start": START.isoformat(),
            "end_exclusive": STOP.isoformat(), "archive_end_exclusive": END.isoformat(),
            "maximum_hard_input_differences": maximum,
            "physical_residuals_NO5": {k: v for k, v in audit.items() if k.startswith("max_")},
            "NO5_reserve": audit["reservoir_target_checks"][STORE], "runs": runs,
            "NO5_minus_control": {k: _effect(runs["control"][k], runs["NO5"][k])
                                  for k in ("february", "march", "both")},
            "march_changed_cells_NO3_to_NO5": _changes(cases[1], cases[2], slice(march, None))}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prior", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--native-report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = compare(args.prior, args.work, args.native_report)
    with args.output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
