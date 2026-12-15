"""Audit Nordic JAO inputs and compare published projections to measured flows without running a market case."""

import argparse
import json
from pathlib import Path
import shutil

import numpy as np
import pandas as pd

from euroenergy import nordic_archive as jao
from euroenergy import nordic_domain as domain
from euroenergy import nordic_domain_audit as audit
from euroenergy import nordic_meter_panel, nordic_meters
from euroenergy.jao_evidence import records
from euroenergy.nordic_evidence import BENCHMARKS, proof
from euroenergy.nordic_independent_validation import _physical
from euroenergy.nordic_plan import read_nordic_plan
from euroenergy.source_contract import digest, summarize
from euroenergy.sources import _sha256


def meter_comparison(meters, belt, projected, clock):
    """Report each excluded quarter by cause and count terminal hours separately."""
    links = read_nordic_plan()["validation"]["meter_quarters_utc"]
    if (set(meters) != set(links) or not meters.columns.is_unique or not meters.index.equals(clock)
            or not projected.index.equals(clock) or list(projected) != list(domain.BORDERS)
            or set(belt) != {"west_mw", "east_mw"} or not belt.columns.is_unique or not belt.index.equals(clock[::4])
            or clock.empty or len(clock) % 4 or clock[0] != clock[0].floor("h")
            or not clock.equals(pd.date_range(clock[0], periods=len(clock), freq="15min"))
            or not np.isfinite(belt.to_numpy()).all() or np.isinf(meters.to_numpy()).any()
            or np.isinf(projected.to_numpy()).any()):
        raise ValueError("Invalid JAO, meter or terminal clock and geography")
    flows = nordic_meters.cuts(projected)
    matched = meters[links].notna() & flows[links].notna()
    if not matched.any().all() or flows["DK1--DK2"].isna().any():
        raise ValueError("Insufficient physical comparisons or incomplete terminal support")
    scores = _physical(meters, belt, flows, pd.Series(True, index=clock))
    missing_meter = int(meters.isna().sum().sum())
    missing_projection = int(flows[links].isna().sum().sum())
    overlap = int((meters[links].isna() & flows[links].isna()).sum().sum())
    if (scores["quarterly"]["count"] != int(matched.sum().sum())
            or scores["quarterly"]["count"] + missing_meter + missing_projection - overlap != meters.size
            or any(scores["great_belt"][side]["count"] != len(belt) for side in belt)):
        raise ValueError("Missing or fabricated physical comparisons")
    return {"possible_quarters_across_cuts": meters.size, "missing_meter": missing_meter,
            "missing_projection": missing_projection, "both_missing": overlap, **scores}


def _match(values, expected):
    if (set(values) != set(expected) or any(not np.isclose(v, expected[k], atol=1e-8, rtol=0)
                                           for k, v in values.items())):
        raise ValueError("JAO or meter comparison differs from the original study")


def collect(data, window):
    if window == "march":
        folder = data / jao.DEFAULT.relative_to("data")
        original = json.loads((BENCHMARKS / "march-2026-nordic-domain.json").read_bytes())
        products = original["jao"]
        missing = []
    else:
        folder = data / audit.ARCHIVE / window / "capture-01"
        original = proof("nordic-independent-jao-2026")["windows"][window]
        products, missing = original["products"], original["unavailable_projections"]
    evidence = {}
    constraints, monitors = domain.load_domain(folder, evidence, window=window)
    if set(evidence) != {"domain", "monitor"} or audit.unavailable_intervals(monitors) != missing:
        raise ValueError("Unexpected market inputs or different unavailable transfer factors")
    # Read published positions and resulting flows only after fixing the constraint and monitor sets.
    _, published, checks = domain.check_published(folder, constraints, monitors, evidence, window=window)
    rows, counts = [], {}
    for kind in jao.PRODUCTS:
        batch = records(folder, window, kind, evidence[kind], missing, products[kind])
        counts[kind] = {"batches": len(batch), "native_quarters": sum(r["native_intervals"] for r in batch),
                        "published_rows": sum(r["published_rows"] for r in batch),
                        "usable_rows": sum(r["usable_rows"] for r in batch)}
        rows.extend(batch)
    if (checks["checked_constraints"] != counts["domain"]["usable_rows"]
            or counts["monitor"] != counts["outcome"]
            or checks["checked_directional_flows"] != counts["monitor"]["usable_rows"]):
        raise ValueError("Incomplete constraint or flow accounting")
    if window == "march":
        receipts = {}
        meters, belt = nordic_meters.measurements(data, receipts)
        if receipts != original["meter_receipt_or_source_sha256"]:
            raise ValueError("March meter sources changed")
    else:
        meters, belt, receipts = nordic_meter_panel.measurements(data, window)
        span = read_nordic_plan()["windows"][window]
        if {**span, **receipts} != proof("nordic-independent-meters-2026")["windows"][window]:
            raise ValueError("Different independent meter archive")
    clock = jao.study_clock(window)
    meter = meter_comparison(meters, belt, published, clock)
    if window == "march":
        _match(checks, original["published_position_check"])
        previous = original["meter_comparison_mw"]["jao_published"]
        _match(meter["quarterly"], previous["quarterly"])
        _match({k: v["mae"] for k, v in meter["cuts"].items()}, previous["by_cut_mae"])
        for side in belt:
            _match(meter["great_belt"][side], previous["great_belt_hourly"][side])
    if window == "august":
        replay = proof("august-2026-nordic-replay")
        _match(checks, replay["jao_reconciliation"])
        previous = replay["jao_meter_comparison_mw"]
        _match(meter["quarterly"], previous["quarterly"])
        for group in ("cuts", "great_belt"):
            for name in previous[group]:
                _match(meter[group][name], previous[group][name])
    report = {"start_utc": clock[0].isoformat(), "end_exclusive_utc": (clock[-1]+pd.Timedelta(minutes=15)).isoformat(),
              "products": counts, "unavailable_projections": missing, "records": summarize(rows),
              "published_position_check": checks, "meter_evidence_sha256": digest(receipts),
              "published_vs_meter_mw": meter}
    return rows, report


def _read(folder, key):
    return json.loads((folder / (key + ".json")).read_bytes())


def parent(folder):
    benchmark = _read(BENCHMARKS, "source-inventory-nordic-2026")
    rows, report = _read(folder, "records"), _read(folder, "inventory")
    if (any(report[k] != value or benchmark[k] != value for k, value in summarize(rows).items())
            or report["nordic_independent"] != benchmark["extension"] or report["entsoe"] != benchmark["entsoe"]):
        raise ValueError("JAO extension requires the verified Nordic inventory")
    for name in ("gfs-receipts", "planning-files"):
        field = name.replace("-", "_") + "_sha256"
        if digest(_read(folder, name)) != benchmark[field] or report[field] != benchmark[field]:
            raise ValueError("Different weather or planning records")
    return rows, report


def build(data, original, output):
    if output.exists():
        raise FileExistsError("Use a fresh JAO inventory directory")
    previous, base = parent(original)
    additional, windows = [], {}
    for window in ("march", *read_nordic_plan()["windows"]):
        batch, windows[window] = collect(data, window)
        additional.extend(batch)
    rows = previous + additional
    extension = {"preceding_records_sha256": digest(previous), "additional": summarize(additional), "windows": windows,
                 "scope": "Published JAO flows compared with meters. No market simulation or October model score."}
    report = {**base, **summarize(rows), "jao": extension}
    output.mkdir(parents=True, exist_ok=False)
    for name in ("records", "inventory"):
        with (output / (name + ".json")).open("x", encoding="utf-8", newline="\n") as out:
            json.dump(rows if name == "records" else report, out, indent=2, allow_nan=False)
            out.write("\n")
    for name in ("gfs-receipts.json", "planning-files.json"):
        shutil.copyfile(original / name, output / name)
        if _sha256(output / name) != _sha256(original / name):
            raise ValueError("Auxiliary files changed during the extension")
    saved = _read(output, "records")
    if saved != rows or _read(output, "inventory") != report:
        raise ValueError("Saved records differ from the original inventory or fresh JAO checks")
    verified = {"schema_version": 1, **summarize(saved), "unchanged_records": len(previous), "extension": extension,
                **{k: report[k] for k in ("entsoe", "gfs_receipts_sha256", "planning_files_sha256")}}
    with (output / "verified.json").open("x", encoding="utf-8", newline="\n") as out:
        json.dump(verified, out, indent=2, allow_nan=False)
        out.write("\n")
    return verified


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--original", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = build(args.data, args.original, args.output)
    print(result["records"], result["records_sha256"])
