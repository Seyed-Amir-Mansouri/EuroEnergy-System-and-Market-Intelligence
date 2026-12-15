"""Extend the national archive audit to the Italian and external trade studies without filling gaps."""

import argparse
from pathlib import Path

import pandas as pd

from euroenergy import british_audit, british_demand_check, national_inventory
from euroenergy.external_validation_plan import BENCHMARKS, LOAD_DIGESTS, PIN as EXTERNAL, load_evidence
from euroenergy.italian_validation_plan import PIN as ITALIAN
from euroenergy.national_periods import additional_periods
from euroenergy.routing_inventory import check_coverage, verified, verified_parent
from euroenergy.source_contract import digest, summarize


PARENT = "4567bfb59a327f63522983e11ee660a6f9c98dd198e6b2d98fbc6a26d44ebd72"
BRITISH = "5cd3a0c289a65fd4feef4632ab8fefa8c24d6bcb284af7f496bfe74267e3f866"
COUNTRIES = {
    "late_november": "d57e3d53c1988414284e20791d5c4e256cc9893e05ff7ca35eedd4779b6964a1",
    "may": "3e7703560e4396237287269e777fc736692c778601c1a4bb680cdce7d0fa58a6",
}


def expected(window, uk):
    if window in LOAD_DIGESTS:
        return load_evidence(window)["national"]
    name = window.replace("_", "-")
    report = verified(BENCHMARKS/f"italian-independent-{name}-country-2026.json", COUNTRIES[window])
    if report["plan_sha256"] != ITALIAN or report["forecast_eligible"]:
        raise ValueError("Unexpected Italian study or usage")
    evidence = report[window]
    if window == "late_november":
        # The previous public_power check covered Energy-Charts only. NESO is a separate source.
        evidence["public_power_load_gaps"]["GB"] = dict(missing_utc=uk["missing_neso_utc"],
            missing_calibration_quarters=0, missing_replay_quarters=2*uk["indo_only_half_hours"])
    return evidence


def collect(data, previous):
    studies = additional_periods()
    uk = british_demand_check.audit(data)
    if uk != verified(BENCHMARKS/"gb-late-november-demand-2026.json", BRITISH):
        raise ValueError("Changed GB observations or gap comparison")
    (start, stop), = uk["missing_neso_utc"]
    absent = [t.isoformat() for t in pd.date_range(start, stop, inclusive="left", freq="30min")]
    british, inputs = british_audit.panels(data, studies, absent_demand={"late_november": absent})
    added, windows, imported = national_inventory.collect_windows(data, previous, studies, british)
    for window, span in studies.items():
        check_coverage(span, expected(window, uk), windows[window])
    neso, = (r for r in added if r.get("national_period") == "late_november" and r["dataset"] == "NESO/ND")
    if (neso["normalized_values_sha256"] != uk["neso_mw_sha256"]
            or neso["missing_native"] != {"absent_timestamp": len(absent), "null_value": 0}
            or neso["native_intervals"] != uk["observed_neso_half_hours"]
            or british["late_november"]["replay_mw_sha256"] is not None):
        raise ValueError("Incorrect NESO demand coverage or substitution")
    return added, dict(schema_version=1, forecast_eligible=False, additional=summarize(added),
                       plans_sha256={"italian": ITALIAN, "external": EXTERNAL},
                       national_sha256={**COUNTRIES, **LOAD_DIGESTS}, gb_check_sha256=BRITISH,
                       gb_inputs_sha256=digest(inputs), trade_sha256=digest(imported),
                       windows=windows, british=british)


def build(data, original, output):
    parent = verified(BENCHMARKS/"source-inventory-external-independent-2026.json", PARENT)
    previous, base = verified_parent(original, parent, "external_independent")
    added, evidence = collect(data, previous)
    return national_inventory.append_inventory(original, output, previous, base, added, evidence, "additional_national")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--original", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    result = build(**vars(parser.parse_args()))
    print(result["records"], result["records_sha256"])
