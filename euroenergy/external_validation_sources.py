"""Acquire independent exchange observations separately from market reconstruction inputs."""

import argparse
import json
from pathlib import Path

import pandas as pd

from euroenergy import external_trade_sources as sources
from euroenergy import entsoe_evidence as api
from euroenergy.balkan_exchanges import FIXED, FREE
from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.entsoe_schedule import STEP
from euroenergy.external_trade import checked_direction
from euroenergy.external_validation_plan import ARCHIVE, PIN, STUDY, read_external_plan
from euroenergy.italian_independent_inputs import acquire_nordic_window, acquire_terna
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import _validation_queries


def border_requests(window):
    span = read_external_plan()["windows"][window]
    start, stop = pd.Timestamp(span["start"]), pd.Timestamp(span["end_exclusive"])
    clock = pd.date_range(start, stop, freq=STEP, inclusive="left")
    tasks = {}
    for pair in sources.BORDERS + FREE + FIXED:
        for zone in pair:
            check_zone_delivery_window(BIDDING_ZONE_EIC[zone], start, stop)
        for key, query in _validation_queries(pair, start, stop):
            if pair in sources.BORDERS or query["documentType"] == "A11":
                tasks[key] = query
    if len(clock) != 672 or len(tasks) != 56:
        raise ValueError("Unexpected external validation scope")
    spec = dict(sources.metadata(), study=STUDY, plan_sha256=PIN, window=window,
                start_utc=start.isoformat(), end_exclusive_utc=stop.isoformat())
    return clock, tasks, spec


def acquire_borders(data, window, attempt):
    _, tasks, spec = border_requests(window)
    sources.acquire(data/ARCHIVE/"borders"/window, attempt, tasks=tasks, spec=spec)


def audit_inputs(data, window):
    from euroenergy.external_validation_plan import external_inputs
    from euroenergy.routing_inputs import inputs, nordic_inputs
    from euroenergy.routing_national import coverage

    span = external_inputs()[0]["windows"][window]
    _, _, national = coverage(data, span)
    if window == "winter_trade":
        from euroenergy.external_validation_load import audit

        zonal = nordic_inputs(data, window, span, geography=STUDY)
        zonal["terna_diagnostic"] = audit(data, 1)
        if zonal["terna_diagnostic"]["complete_terna_total_load"]:
            raise ValueError("Recheck winter controls against the changed Terna file")
    else:
        zonal = inputs(data, window, span, geography=STUDY)
    eligible = ("terna" in zonal and zonal["norway"]["complete"]
                and not any(g["remaining_missing_utc"] for g in national["public_power_load_gaps"].values()))
    return {"schema_version": 1, "plan_sha256": PIN, "forecast_eligible": False,
            "complete_load_inputs": eligible,
            "source_publication_history_verified": False, "national": national, "zonal": zonal}


def observations(data, window, attempts):
    """Keep net imports undefined wherever either directional series is missing."""
    clock, tasks, spec = border_requests(window)
    root = data/ARCHIVE/"borders"/window
    pending, docs, failures = sources.captures(root, attempts, tasks=tasks, spec=spec)
    receipts = {str(i): _sha256(root/f"capture-{i:02}"/"source-receipt.json") for i in range(1, attempts+1)}
    net, rows, gaps = {}, {}, {}
    for pair in sources.BORDERS + FREE + FIXED:
        for kind in (("A11", "A09") if pair in sources.BORDERS else ("A11",)):
            parts = []
            for a, b in (pair, pair[::-1]):
                key = f"{kind}-{a}-to-{b}"
                if key in pending:
                    row = {"request": tasks[key], "issue": failures[key][-1]}
                else:
                    folder, entry = docs[key]
                    if "issue" not in entry:
                        values, rows[key] = checked_direction(folder, entry, tasks[key], a, b, kind, clock)
                        parts.append(values)
                        continue
                    if _sha256(folder/(key+".xml")) != entry["sha256"]:
                        raise ValueError("Changed exchange response")
                    row = {**entry, "receipt_sha256": _sha256(folder/"source-receipt.json")}
                rows[key] = dict(row, missing_utc=api._spans(clock), native_intervals=0)
                parts.append(pd.Series(float("nan"), index=clock))
            incoming = parts[1]-parts[0]
            net[kind, pair] = incoming
            if incoming.isna().any():
                gaps[kind+"-"+"--".join(pair)] = api._spans(clock[incoming.isna()])
    return net, {**spec, "receipts": receipts, "failures": failures, "net_missing_utc": gaps,
                 "positive": "import_into_first_endpoint", "documents": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--acquire-terna", action="store_true")
    mode.add_argument("--acquire-nordic", action="store_true")
    mode.add_argument("--borders", choices=("winter_trade", "summer_trade", "both"))
    mode.add_argument("--audit-borders", choices=("winter_trade", "summer_trade"))
    mode.add_argument("--audit-inputs", choices=("winter_trade", "summer_trade"))
    parser.add_argument("--attempt", type=int, default=1)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    plan = read_external_plan()
    if args.acquire_terna:
        acquire_terna(args.data, plan=plan)
    elif args.acquire_nordic:
        from euroenergy.external_validation_plan import external_inputs

        for name in external_inputs()[0]["windows"]:
            acquire_nordic_window(args.data, STUDY, name)
    elif args.borders:
        for name in plan["windows"] if args.borders == "both" else (args.borders,):
            acquire_borders(args.data, name, args.attempt)
    elif args.audit_borders or args.audit_inputs:
        if not args.output or args.attempt < 1:
            parser.error("Provide a new --output path and a positive --attempt count")
        if args.audit_inputs:
            report = audit_inputs(args.data, args.audit_inputs)
            print(args.audit_inputs, report["national"]["status"], report["zonal"]["norway"]["missing_area_quarters"])
        else:
            _, report = observations(args.data, args.audit_borders, args.attempt)
            print(args.audit_borders, report["net_missing_utc"])
        args.output.parent.mkdir(exist_ok=True, parents=True)
        with args.output.open("x", encoding="utf-8", newline="\n") as out:
            json.dump(report, out, indent=2, allow_nan=False)
            out.write("\n")
