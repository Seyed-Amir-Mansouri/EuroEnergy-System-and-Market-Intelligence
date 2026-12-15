"""Extend the verified European inventory with five national comparison archives and German-Swedish checks."""

import argparse
from collections import Counter
import json
from pathlib import Path
import shutil

from euroenergy import entsoe_evidence as api
from euroenergy import german_swedish_exchange, national_checks, national_observations
from euroenergy.national_periods import periods
from euroenergy.nordic_evidence import BENCHMARKS
from euroenergy.nordic_inventory import documents
from euroenergy.replay_archive import verify_replay_sources
from euroenergy.source_contract import digest, summarize
from euroenergy.sources import _sha256, market_folder


# All reporting countries before restricting to active markets, measured before the alias and priority checks.
TRADE_BASELINE = "ffd2fb56a2ecddb87898fea508cc9e20d7778fe18c77939e9392c5e3024f848e"


def read(folder, name):
    return json.loads((folder / (name + ".json")).read_bytes())


def support(rows):
    by_field = {}
    for row in rows:
        counts = by_field.setdefault(row["field"], Counter())
        counts[row["coverage"]] += 1
        counts["native_intervals"] += row["native_intervals"]
        counts["covered_quarters"] += row["covered_quarters"]
        counts.update(row["missing_native"])
    return {k: dict(v) for k, v in sorted(by_field.items())}


def collect_windows(data, previous, studies, british):
    additional, windows, imported = [], {}, {}
    for window, span in studies.items():
        start, stop = span["calibration_start"], span["end_exclusive"]
        folder = market_folder(data, start, stop)
        audit = verify_replay_sources(data, start, stop, separate_prices=window != "march")
        if audit["manifest_sha256"] != british[window]["manifest_sha256"]:
            raise ValueError(f"{window} differs from the verified national manifest")
        rows, values, excluded = national_observations.read(folder, window, audit)
        extra, observations = german_swedish_exchange.observations(data, window, previous)
        trade, imported[window] = national_checks.commercial(folder, window, values, audit, observations)
        power = national_checks.demand_and_supply(folder, window, values, british[window])
        failed = [r for r in audit["sources"] if r["status"] != "available"]
        batch = rows + extra
        check = summarize(batch)
        windows[window] = {
            "calibration_start": start, "start": span["start"], "end_exclusive": stop,
            "manifest_sha256": audit["manifest_sha256"], "available_files_excluding_grid": len(values),
            "unavailable_inputs": failed, "excluded_derived_series": excluded, "evidence": check,
            "series_support": support(rows), "reuse": dict(Counter(r["terms"] for r in rows)),
            "new_exchange_documents": summarize(extra), "commercial": trade, "national": power,
        }
        additional.extend(batch)
        print(window, len(batch), "records", trade["paired"], "paired reporters", flush=True)
    return additional, windows, imported


def collect(data, previous):
    british = read(BENCHMARKS, "gb-settlement-2026")["windows"]
    additional, windows, imported = collect_windows(data, previous, periods(), british)
    if digest(imported) != TRADE_BASELINE:
        raise ValueError("National importer differs from the original exchange panel")
    return additional, {
        "additional": summarize(additional), "windows": windows, "original_trade_sha256": TRADE_BASELINE,
        "reproduced_trade_sha256": digest(imported), "reference_commit": "4f4b37d",
        "scope": "Native observations before substitutions. No model selection, price scoring or eligibility assertion.",
    }


def parent(folder):
    benchmark = read(BENCHMARKS, "source-inventory-jao-2026")
    rows, report = read(folder, "records"), read(folder, "inventory")
    if (any(report[k] != value or benchmark[k] != value for k, value in summarize(rows).items())
            or report["jao"] != benchmark["extension"] or report["entsoe"] != benchmark["entsoe"]):
        raise ValueError("Require the verified source inventory through the JAO comparison")
    for name in ("gfs-receipts", "planning-files"):
        field = name.replace("-", "_") + "_sha256"
        if digest(read(folder, name)) != benchmark[field] or report[field] != benchmark[field]:
            raise ValueError("Different weather or planning records")
    return rows, report


def build(data, original, output):
    if output.exists():
        raise FileExistsError("Use a fresh national inventory directory")
    previous, base = parent(original)
    additional, extension = collect(data, previous)
    return append_inventory(original, output, previous, base, additional, extension, "national")


def append_inventory(original, output, previous, base, additional, extension, field):
    if field in base or not additional or output.exists():
        raise ValueError("Require new inventory records, a new extension and a fresh directory")
    rows = previous + additional
    api_summary = api.inventory(list(documents(rows)))
    extension["preceding_records_sha256"] = digest(previous)
    report = {**base, **summarize(rows), field: extension,
              "entsoe": {k: api_summary[k] for k in base["entsoe"]}}
    output.mkdir(parents=True, exist_ok=False)
    for name, value in (("records", rows), ("inventory", report)):
        with (output / (name + ".json")).open("x", encoding="utf-8", newline="\n") as out:
            json.dump(value, out, indent=2, allow_nan=False)
            out.write("\n")
    for name in ("gfs-receipts.json", "planning-files.json"):
        shutil.copyfile(original / name, output / name)
        if _sha256(output / name) != _sha256(original / name):
            raise ValueError("Different supporting files")
    saved = read(output, "records")
    if saved != rows or read(output, "inventory") != report:
        raise ValueError("National data or preceding evidence changed on disk")
    result = {"schema_version": 1, **summarize(saved), "unchanged_records": len(previous), "extension": extension,
              **{k: report[k] for k in ("entsoe", "gfs_receipts_sha256", "planning_files_sha256")}}
    with (output / "verified.json").open("x", encoding="utf-8", newline="\n") as out:
        json.dump(result, out, indent=2, allow_nan=False)
        out.write("\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--original", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = build(args.data, args.original, args.output)
    print(result["records"], result["records_sha256"])
