"""Append June and September national observations to the verified inventory without changing the prior studies."""

import argparse
import hashlib
import json
from pathlib import Path

from euroenergy import british_audit, national_inventory
from euroenergy.nordic_evidence import BENCHMARKS
from euroenergy.routing_plan import PLAN_DIGEST, read_routing_plan
from euroenergy.source_contract import digest, summarize


PARENT = "62bc2e1f898b3914a021b3d8a6c4ff19ad371504d99a8e3f4c5cc5064b8d5637"
COVERAGE = "ec543133e7446f67a5da16c25650a510e71bb2ab5c02ad92d4db43a0f808bc02"


def verified(path, fingerprint):
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != fingerprint:
        raise ValueError(f"Different benchmark {path.name}")
    return json.loads(raw)


def verified_parent(original, benchmark, field):
    read = national_inventory.read
    previous = read(original, "records")
    base = read(original, "inventory")
    if (read(original, "verified") != benchmark or base[field] != benchmark["extension"]
            or base["entsoe"] != benchmark["entsoe"]
            or any(base[k] != v or benchmark[k] != v for k, v in summarize(previous).items())):
        raise ValueError(f"Require the preceding verified {field} inventory")
    for name in ("gfs-receipts", "planning-files"):
        field = name.replace("-", "_") + "_sha256"
        if digest(read(original, name)) != benchmark[field] or base[field] != benchmark[field]:
            raise ValueError("Weather or planning evidence changed")
    return previous, base


def check_coverage(span, expected, actual):
    national = actual["national"]
    missing = expected["public_power_load_gaps"]
    gaps = national["load_gaps_before_substitution"]
    if (expected["window"] != span or expected["manifest_sha256"] != actual["manifest_sha256"]
            or expected["unavailable"] != actual["unavailable_inputs"]
            or expected["power_files_with_load"]+1 != national["reporters"] or set(missing) != set(gaps)):
        raise ValueError("National reporters, unavailable sources or dates differ from the routing audit")
    for country, row in gaps.items():
        coverage = missing[country]
        if (row["missing_utc"] != coverage["missing_utc"]
                or row["calibration_missing"] != coverage["missing_calibration_quarters"]
                or row["evaluation_missing"] != coverage["missing_replay_quarters"]
                or row["interpolable_evaluation"]+row["unresolved_evaluation"] != row["evaluation_missing"]):
            raise ValueError(f"Different national demand coverage for {country}")


def build(data, original, output):
    if output.exists():
        raise FileExistsError("Use a fresh output directory for the two routing weeks")
    studies = read_routing_plan()["windows"]
    coverage = verified(BENCHMARKS / "routing-independent-national-2026.json", COVERAGE)
    if coverage["plan_sha256"] != PLAN_DIGEST or coverage["forecast_eligible"] is not False:
        raise ValueError("Unexpected validation plan or eligibility")
    previous, base = verified_parent(original, verified(BENCHMARKS / "source-inventory-national-2026.json", PARENT),
                                     "national")
    british, inputs = british_audit.panels(data, studies)
    additional, windows, imported = national_inventory.collect_windows(data, previous, studies, british)
    for window, span in studies.items():
        check_coverage(span, coverage["windows"][window], windows[window])
    extension = {"plan_sha256": PLAN_DIGEST, "coverage_sha256": COVERAGE,
                 "scope": "Native observations before substitutions. No replication verdict or forecast eligibility.",
                 "additional": summarize(additional), "windows": windows, "british": british,
                 "gb_inputs_sha256": digest(inputs), "trade_sha256": digest(imported)}
    return national_inventory.append_inventory(original, output, previous, base, additional, extension, "routing")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--original", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    result = build(**vars(parser.parse_args()))
    print(result["records"], result["records_sha256"])
