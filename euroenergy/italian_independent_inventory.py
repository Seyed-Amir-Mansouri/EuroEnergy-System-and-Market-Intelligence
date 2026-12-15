"""Append complete Web API deliveries from the prespecified Italian studies to the verified inventory."""

import argparse
from pathlib import Path

import pandas as pd

from euroenergy import entsoe_evidence as api
from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.independent_panel import RIGHTS
from euroenergy.italian_allocation_check import read_window
from euroenergy.italian_generation import TERMS
from euroenergy.italian_generation_replay import INVENTORY as PARENT, INVENTORY_SHA as PARENT_SHA
from euroenergy.italian_independent_actuals import receipts
from euroenergy.italian_independent_contract import MAY_INPUTS, MAY_SHA
from euroenergy.italian_may_replay import ALLOCATION, ALLOCATION_PIN
from euroenergy.italian_panel_audit import inspect
from euroenergy.italian_validation_plan import (
    ARCHIVE, COVERAGE, COVERAGE_SHA, PIN, STUDY, inventory, read_italian_plan,
)
from euroenergy.national_inventory import append_inventory
from euroenergy.nordic_panel import PRODUCTS, audit
from euroenergy.routing_inventory import verified, verified_parent
from euroenergy.source_contract import VERSION, digest, summarize
from euroenergy.sources import _sha256


def price_and_capacity(data):
    report = audit(data, attempts=2, italian=True)
    windows, coverage = inspect(data, report)
    expected = verified(COVERAGE, COVERAGE_SHA)
    if windows != inventory() or coverage != {k: v for k, v in expected.items() if k != "complete_panel_sha256"}:
        raise ValueError("Unexpected change to complete or rejected documents")
    rows = []
    for name, window in report["windows"].items():
        clock = pd.date_range(window["calibration_start"], window["end_exclusive"], freq="15min", inclusive="left")
        for group, (kind, _) in PRODUCTS.items():
            for key, entry in window[group]["documents"].items():
                if "issue" in entry:
                    continue
                meta = entry["metadata"]
                areas = key.split("-to-")
                if (meta["receipt_sha256"] != entry["attempts"][-1]["receipt_sha256"]
                        or meta["out_domain"] != BIDDING_ZONE_EIC[areas[0]]
                        or meta["in_domain"] != BIDDING_ZONE_EIC[areas[-1]]):
                    raise ValueError("Wrong receipt or commercial orientation")
                source = dict(meta, native_resolutions=[meta["resolution"]])
                row = api.record(source, kind, areas, clock, clock, "validation_only", RIGHTS, meta["receipt_sha256"])
                rows.append(dict(row, study_period=name))
    return rows, len(coverage["issues"])


def italian_actuals(data):
    root = data/ARCHIVE/"actuals"
    expected = verified(ALLOCATION, ALLOCATION_PIN)["cases"]
    rows, excluded = [], []
    for name in read_italian_plan()["windows"]:
        production, demand, evidence = read_window(root, name, 2)
        raw, repeated, _ = read_window(root, name, 2, published_only=True)
        if (any(expected[name][k] != v for k, v in evidence.items()) or not repeated.equals(demand)
                or not production.where(raw.notna()).equals(raw)):
            raise ValueError("Changed zonal observations or source masks")
        clock = demand.index
        pending, files, _ = receipts(root, name, 2)
        if pending:
            raise ValueError("Unresolved actuals archive")
        for key in sorted(files):
            kind, zone = key.split("-", 1)
            location, entry = files[key]
            if kind == "A75" and (production[zone].isna().any().any()
                                  or any(k.endswith("-out") for k in production[zone])):
                excluded.append([name, key])
                continue
            role = "historical_reconstruction" if name == "may" else "validation_only"
            row = api.record(entry, kind, [zone], clock, clock, role, TERMS, _sha256(location/"source-receipt.json"))
            if kind == "A65":
                row["normalized_mw_sha256"] = api._values_digest(demand[zone])
            else:
                row["directional_coverage"] = {
                    k: {"published_quarters": int(s.count()), "inactive_paired_quarters": int(s.isna().sum()),
                        "published_positions_sha256": digest(s.notna().tolist()),
                        "published_mw_sha256": api._values_digest(s.dropna())} for k, s in raw[zone].items()}
            rows.append(dict(row, study_period=name))
    return rows, excluded


def norwegian_market(data):
    folder = data/"raw/nordic-independent/may/no"
    registry = data/"local"/STUDY/"may/NO.json"
    expected = verified(MAY_INPUTS, MAY_SHA)["may"]["norway"]
    actuals, _, rows = api.market(registry, folder)
    if (expected["documents"] != len(rows) or not expected["complete"]
            or _sha256(registry) != expected["registry_sha256"]
            or any(r["receipt_sha256"] != expected["receipt_sha256"] for r in rows)):
        raise ValueError("Unexpected Norwegian archive")
    for row in rows:
        row.update(study_period="may", registry_sha256=expected["registry_sha256"])
        if row["dataset"] == "A65":
            row["normalized_mw_sha256"] = api._values_digest(actuals[row["areas"][0]].load)
    return rows


def collect(data):
    panel, rejected = price_and_capacity(data)
    local, excluded = italian_actuals(data)
    norway = norwegian_market(data)
    rows = [dict(r, schema=VERSION, plan_sha256=PIN) for r in panel+local+norway]
    if (len(panel), rejected, len(local), len(excluded), len(norway)) != (84, 24, 21, 7, 38):
        raise ValueError("Changed independent coverage or eligibility")
    delivery = api.inventory(rows)
    for group in delivery["by_dataset"].values():
        counts = group["source_cadences_minutes"]
        group["source_cadences_minutes"] = {str(minutes): n for minutes, n in counts.items()}
    evidence = {"schema_version": 1, "plan_sha256": PIN, "forecast_eligible": False,
                "coverage_sha256": COVERAGE_SHA, "italian_sha256": ALLOCATION_PIN, "may_inputs_sha256": MAY_SHA,
                "excluded_price_or_capacity": rejected, "excluded_actuals": excluded, "delivery": delivery,
                "periods": {name: summarize([r for r in rows if r["study_period"] == name])
                            for name in read_italian_plan()["windows"]}}
    return rows, evidence


def build(data, original, output):
    prior, base = verified_parent(original, verified(PARENT, PARENT_SHA), "italian_generation")
    rows, evidence = collect(data)
    return append_inventory(original, output, prior, base, rows, evidence, "italian_independent")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--original", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    summary = build(**vars(parser.parse_args()))
    print(summary["records"], summary["records_sha256"])
