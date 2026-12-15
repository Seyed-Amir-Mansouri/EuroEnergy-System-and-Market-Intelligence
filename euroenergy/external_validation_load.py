"""Audit missing Terna load records and check the same dates in ENTSO-E without replacing any inputs."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import external_trade_sources as sources, terna
from euroenergy import entsoe_evidence as api
from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.external_validation_plan import ARCHIVE, PIN, STUDY, read_external_plan
from euroenergy.italian_market import ZONES
from euroenergy.routing_load import gaps
from euroenergy.sources import _sha256


ROOT = Path("data")/ARCHIVE/"italian-load"


def requests():
    span = read_external_plan()["windows"]["winter_trade"]
    start, stop = pd.Timestamp(span["calibration_start"]), pd.Timestamp(span["end_exclusive"])
    clock = pd.date_range(start, stop, freq="15min", inclusive="left")
    tasks = {}
    for zone in ZONES:
        eic = BIDDING_ZONE_EIC[zone]
        check_zone_delivery_window(eic, start, stop)
        tasks["A65-"+zone] = {"documentType": "A65", "processType": "A16", "outBiddingZone_Domain": eic,
                              "periodStart": start.strftime("%Y%m%d%H%M"), "periodEnd": stop.strftime("%Y%m%d%H%M")}
    spec = dict(sources.metadata(), study=STUDY, plan_sha256=PIN, window="winter_trade",
                start_utc=start.isoformat(), end_exclusive_utc=stop.isoformat(), usage={"A65": "coverage_check_only"})
    return clock, tasks, spec


def coverage(frame, name, clock):
    """Report Italian local gaps on the UTC grid, preserving the aggregate as a separate observation."""
    if name not in ("TotalLoad", "MarketLoad"):
        raise ValueError("Expected an Italian demand product")
    zone_names = {z.removeprefix("IT-"): z for z in ZONES}
    stamps = pd.to_datetime(frame.Date).dt.tz_localize("Europe/Rome").dt.tz_convert("UTC")
    wide = frame.assign(utc=stamps).pivot(index="utc", columns="Bidding Zone", values=terna.MONTHLY[name][1])
    if set(wide) != {*zone_names, "Italy"} or not stamps.dt.floor("15min").equals(stamps):
        raise ValueError("Unexpected Terna load geography or alignment")
    full = wide.rename(columns=zone_names).reindex(clock)
    valid = full.dropna()
    if (valid.empty or not np.isfinite(valid).all().all() or valid.lt(0.).any().any()
            or valid.Italy.le(0).any() or not np.allclose(valid.drop(columns="Italy").sum(axis=1),
                                                         valid.Italy, rtol=0., atol=.01)):
        raise ValueError("Unreconciled Terna national load")
    missing = full.isna()
    return full, {"complete_quarters": len(valid), "expected_quarters": len(clock),
                  "missing_cells": int(missing.values.sum()),
                  "missing_utc": {key: api._spans(clock[missing[key]]) for key in full if missing[key].any()},
                  "observed_mw_sha256": api._values_digest(valid)}


def audit(data, attempts):
    from euroenergy.italian_generation import _document

    clock, tasks, spec = requests()
    folder = data/ARCHIVE/"italian-load"
    pending, docs, failures = sources.captures(folder, attempts, tasks=tasks, spec=spec)
    if pending or failures.keys()-docs.keys():
        raise ValueError("Unresolved corroborating source")
    rows, records = {}, {}
    for key, query in tasks.items():
        path, entry = docs[key]
        raw = api._checked_xml(path, key, query, entry)
        root = _document(raw, entry, query, clock)
        if root.findtext("{*}TimeSeries/{*}objectAggregation") != "A01":
            raise ValueError("Unexpected A65 aggregation")
        zone = key.removeprefix("A65-")
        values = gaps(raw, zone, clock)
        if not np.isfinite(values.dropna()).all() or values.dropna().lt(0.).any():
            raise ValueError("Invalid A65 load")
        rows[zone] = values
        records[key] = {**entry, "receipt_sha256": _sha256(path/"source-receipt.json"),
                        "missing_utc": api._spans(clock[values.isna()]), "quarters": int(values.count())}
    actual = pd.DataFrame(rows)
    report = {**spec, "documents": records, "failures": failures, "imputed_cells": 0, "terna": {}}
    for name in ("TotalLoad", "MarketLoad"):
        frame, source = terna._monthly_data(data/"raw/terna", name, clock)
        raw, details = coverage(frame, name, clock)
        zonal = raw.drop(columns="Italy")[actual.columns]
        difference = (zonal-actual).abs().stack()
        report["terna"][name] = {**details, **source, "a65_matching_cells": len(difference),
                                 "mae_mw": float(difference.mean()) if len(difference) else None,
                                 "max_abs_mw": float(difference.max()) if len(difference) else None,
                                 "a65_observed_where_terna_missing": int((zonal.isna() & actual.notna()).values.sum())}
    report["complete_terna_total_load"] = not report["terna"]["TotalLoad"]["missing_cells"]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attempt", type=int, default=1)
    parser.add_argument("--audit", type=Path)
    args = parser.parse_args()
    if args.audit:
        report = audit(Path("data"), args.attempt)
        with args.audit.open("x", encoding="utf-8", newline="\n") as out:
            json.dump(report, out, indent=2, allow_nan=False)
            out.write("\n")
    else:
        _, tasks, spec = requests()
        sources.acquire(ROOT, args.attempt, tasks=tasks, spec=spec)
