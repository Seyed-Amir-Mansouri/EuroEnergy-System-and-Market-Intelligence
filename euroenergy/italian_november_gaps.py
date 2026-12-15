"""Recheck the missing November day separately for prices and zonal generation."""

import argparse
import json
import os
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy.independent_prices import _capture, _requests
from euroenergy.italian_allocation_check import read_window
from euroenergy.italian_generation import _document, production
from euroenergy.italian_independent_actuals import header, jobs
from euroenergy.italian_validation_plan import ARCHIVE, PIN, read_italian_plan
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import _capture_zonal_documents


WINDOW = "late_november"


def run(data, output, *, acquire=False):
    plan = read_italian_plan()
    token = os.environ.get("ENTSOE_API_KEY") if acquire else None
    if acquire and not token:
        raise ValueError("Set ENTSOE_API_KEY for day-specific requests")
    root = data/ARCHIVE
    daily = root/"day-check-01"
    if acquire:
        daily.mkdir(parents=True, exist_ok=True)
    evidence = {"schema_version": 1, "plan_sha256": PIN, "forecast_eligible": False, "price": {}, "generation": {}}
    for name, zone, q in _requests(plan):
        if name != WINDOW or zone not in ("DE-LU", "FR"):
            continue
        query = dict(q, periodStart="202611202300", periodEnd="202611212300")
        entry = _capture(daily, name, zone, query, token, plan_sha256=PIN)
        if entry["http_status"] != 200 or not entry.get("sha256"):
            raise ValueError("Missing daily price response")
        raw = (daily/f"{name}-{zone}.xml").read_bytes()
        doc = ElementTree.fromstring(raw)
        sequences = [s.findtext("{*}classificationSequence_AttributeInstanceComponent.position") or "unnumbered"
                     for s in doc.findall("{*}TimeSeries")]
        reasons = [r.findtext("{*}code") for r in doc.findall("{*}Reason")]
        evidence["price"][zone] = dict(request=query, sequences=sequences, reasons=reasons,
                                       sha256=entry["sha256"], receipt_sha256=_sha256(daily/f"{name}-{zone}.json"))
    folder = root/"actuals"/WINDOW/"day-check-01"
    queries = {n: dict(q, periodStart="202611182300", periodEnd="202611192300")
               for n, q in jobs(WINDOW).items() if n.startswith("A75-")}
    if acquire and not folder.exists():
        folder.mkdir(parents=True)
        _capture_zonal_documents(list(queries.items()), folder, dict(header(WINDOW), files={}), token)
    receipt = folder/"source-receipt.json"
    report = json.loads(receipt.read_bytes())
    files = report.pop("files")
    if set(files) != set(queries) or report != header(WINDOW):
        raise ValueError("Changed daily production receipt")
    full, _, _ = read_window(root/"actuals", WINDOW, 2, published_only=True)
    clock = pd.date_range("2026-11-18T23:00Z", periods=96, freq="15min")
    evidence["generation_receipt_sha256"] = _sha256(receipt)
    for name, query in queries.items():
        zone = name[4:]
        raw = (folder/(name+".xml")).read_bytes()
        stop = pd.Timestamp(ElementTree.fromstring(raw).findtext("{*}time_Period.timeInterval/{*}end"))
        if pd.isna(stop) or not clock[0] < stop <= clock[-1]+pd.Timedelta(minutes=15):
            raise ValueError("Invalid daily response interval")
        # A partial response can corroborate an omission but cannot fill it.
        delivered = clock[clock < stop]
        doc = _document(raw, files[name], query, delivered)
        values, mask = production(doc, zone, delivered, inspect_gaps=True, published_only=True)
        values = values.reindex(clock)
        mask = mask.reindex(clock, fill_value=False)
        repeated = full.loc[clock, zone]
        # An entirely absent series in this day's response must have no corresponding full-window observations.
        if (not set(values).issubset(repeated) or not np.array_equal(
                values.reindex(columns=repeated.columns).to_numpy(), repeated.to_numpy(), equal_nan=True)):
            raise ValueError(f"Different daily generation values or directional coverage for {zone}")
        evidence["generation"][zone] = {"request": query, "response_end_exclusive_utc": stop.isoformat(),
                                       "published_cells": int(mask.sum().sum()),
                                       "hours_without_any_readings": float((~mask.any(axis=1)).sum()/4),
                                       "sha256": files[name]["sha256"]}
    output.parent.mkdir(exist_ok=True, parents=True)
    with output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(evidence, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--acquire", action="store_true")
    run(**vars(parser.parse_args()))
