"""Preserve French nuclear registers and signed quarter-hour observations in the common source inventory."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import french_unit_check as study
from euroenergy.french_unit_sources import DAYS, DATES, ROOT, TERMS, queries, registers
from euroenergy.national_inventory import append_inventory
from euroenergy.routing_inventory import verified, verified_parent
from euroenergy.source_contract import digest, source, summarize
from euroenergy.sources import _sha256


BASE = Path("docs/benchmarks")
PARENT = "fb179a69fb16855a2a331960003b1fda6a0687fc93318a3c1f50cd1158ff538f"
CHECK = "e7389f445a25767c5efe2c406f96a1b1e17aa39409ce24f247264d7d5d80daaa"
AUDIT = "c660a7b25069ef466ce3ea893773dbddb11ddca08cd412682b52d6982a0523d4"
LINKS = "02664dac8e0e3ad6e215ec9c3780c5caaeab6de68db54adb09e2a0abc45509b3"


def common_fields(evidence):
    return dict(availability_basis="retrospective_capture", receipt_sha256=study.RECEIPT,
                  source=evidence["source"], study_sha256=CHECK, zone_eic=study.ZONE,
                  confirmed_injections=0, unit_to_resource_sha256=LINKS)


def register_rows(evidence):
    common = common_fields(evidence)
    rows = []
    for (key, request), day in zip(registers(), DATES, strict=True):
        entry = evidence["registers"][key]
        rows.append(source("registered_generation_capacity", "A95/B11", "validation_only", ["FR"],
                           entry["sha256"], TERMS, **common, series_id=day, implementation_date=day,
                           request=request, document=entry["document"], native_minutes=None,
                           requested_utc=entry["requested_utc"], retrieved_utc=entry["received_utc"],
                           created_utc=entry["created_utc"], counts=evidence["register_audit"]["endpoints"][day]))
    return rows


def records(evidence, identifiers):
    common = common_fields(evidence)
    rows = register_rows(evidence)
    days = DAYS.tz_convert("UTC")
    for (key, request), start, stop, segment in zip(queries(), days[:-1], days[1:], evidence["segments"], strict=True):
        entry = evidence["files"][key]
        if (key != segment["key"] or stop-start != pd.Timedelta(minutes=15*segment["quarters"])
                or segment["generation_cells"]+segment["withdrawal_cells"] != 57*segment["quarters"]
                or digest(list(identifiers)) != segment["unit_order_sha256"] or digest(identifiers) != LINKS):
            raise ValueError("Invalid A73 matrix, identities or direction counts")
        rows.append(source("actual_generation_by_unit", "A73/A16/B14", "validation_only", ["FR"],
                           entry["sha256"], TERMS, **common, series_id=key, eic=[study.ZONE],
                           unit_eics=list(identifiers), registered_resources=list(identifiers.values()),
                           delivery_start_utc=start.isoformat(), delivery_end_exclusive_utc=stop.isoformat(),
                           native_minutes=15, curve="A03", reported_basis="unspecified", request=request,
                           document_id=entry["document_id"], document_revision=entry["revision"],
                           requested_utc=entry["requested_utc"], created_utc=entry["created_utc"],
                           available_at_utc=entry["retrieved_utc"], direction_basis="in_generation_out_withdrawal",
                           **segment))
    return rows


def _expected():
    return verified(BASE/"march-2026-french-unit-check.json", CHECK)["sources"]


def validate(row):
    """Reject altered register dates, unit identities, source revision metadata or sign conventions."""
    evidence = _expected()
    key = row.get("series_id")
    if not isinstance(key, str) or (key not in DATES and key not in evidence["files"]):
        raise ValueError("Unknown French unit source")
    if key in DATES:
        expected = register_rows(evidence)[DATES.index(key)]
    else:
        units, parents = row.get("unit_eics", []), row.get("registered_resources", [])
        if (not isinstance(units, list) or not isinstance(parents, list) or len(units) != 57 or len(parents) != 57
                or not all(isinstance(v, str) for v in units+parents) or len(set(units)) != 57):
            raise ValueError("Incomplete French generating units")
        identities = dict(zip(units, parents, strict=True))
        expected = next(r for r in records(evidence, identities) if r["series_id"] == key)
    if digest(row) != digest(expected):
        raise ValueError("Changed French evidence or use")


def collect(root, study_dir):
    report = verified(study_dir/"verified.json", CHECK)
    check = verified(study_dir/"audit.json", AUDIT)
    units, mw, generation, evidence = study.capture(root)
    if (evidence != report["sources"] or report["forecast_eligible"] or check["forecast_eligible"]
            or check["study_sha256"] != CHECK or check["cells"] != mw.size or report["confirmed_injections"]
            or any(_sha256(study_dir/k) != sha for k, sha in report["files"].items())):
        raise ValueError("Unverified French unit study or files")
    links = pd.read_csv(study_dir/"unit-links.csv", index_col="unit_eic")
    identities = {uid: units[uid]["resource_eic"] for uid in mw}
    if (not links.index.is_unique or links.resource_eic.to_dict() != identities or links.confirmed_injection.any()
            or links.forecast_eligible.any() or not links.zone_eic.eq(study.ZONE).all()):
        raise ValueError("Changed French register linkage or bus evidence")
    for name, actual in (("mw", mw), ("generation-direction", generation)):
        saved = pd.read_csv(study_dir/(name+".csv"), index_col=0, parse_dates=[0], float_precision="round_trip")
        if not saved.equals(actual):
            raise ValueError("Changed French native observations")
    signed = float(np.where(generation.values, mw.values, -mw.values).sum()/4)
    if (abs(signed-check["signed_mwh"]) > 1e-6 or mw.shape != (672, 57)
            or report["production_cells"] != int(generation.values.sum())):
        raise ValueError("Unreconciled signed French generation")
    rows = records(evidence, identities)
    return rows, {"schema_version": 1, "forecast_eligible": False, "study_sha256": CHECK, "audit_sha256": AUDIT,
                  "unit_to_resource_sha256": LINKS, "native_quarters": sum(r["quarters"] for r in rows[2:]),
                  "a95_snapshots": 2, "a73_documents": 8, "window_quarters": len(mw),
                  "units": len(units), "matched_unit_quarters": mw.size, "signed_mwh": signed,
                  "capacity_mw": report["capacity_mw"], "confirmed_injections": report["confirmed_injections"],
                  "production_cells": report["production_cells"], "withdrawal_cells": report["withdrawal_cells"],
                  "records": summarize(rows)}


def build(root, study_dir, original, output):
    parent = verified(BASE/"source-inventory-external-trade-2026.json", PARENT)
    previous, base = verified_parent(original, parent, "external_trade")
    rows, evidence = collect(root, study_dir)
    return append_inventory(original, output, previous, base, rows, evidence, "french_units")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT/"capture-01")
    for arg in ("study-dir", "original", "output"):
        parser.add_argument("--"+arg, required=True, type=Path)
    result = build(**vars(parser.parse_args()))
    print(result["records"], result["records_sha256"])
