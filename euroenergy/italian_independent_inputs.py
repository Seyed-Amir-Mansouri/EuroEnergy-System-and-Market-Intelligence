"""Acquire and verify the national, operator and Nordic inputs for the frozen Italian comparison."""

import argparse
import json
from pathlib import Path

import pandas as pd

from euroenergy import terna
from euroenergy.italian_validation_plan import PIN, STUDY, may_inputs, read_italian_plan
from euroenergy.routing_inputs import inputs
from euroenergy.routing_national import coverage
from euroenergy.settlement import acquire_settlement
from euroenergy.zonal_inputs import acquire_zonal_archive


def acquire_terna(data, *, plan=None):
    for period in (read_italian_plan() if plan is None else plan)["windows"].values():
        clock = pd.date_range(period["calibration_start"], period["end_exclusive"], freq="15min", inclusive="left")
        for month in terna._months(clock):
            terna.acquire(data/"raw/terna", month, datasets=["TotalLoad", "MarketLoad",
                                                           "SchedInternalExchg", "PhysInternalFlow"])


def acquire_nordic(data):
    if list(may_inputs()[0]["windows"]) != ["may"]:
        raise ValueError("Unexpected validated window")
    acquire_nordic_window(data, STUDY, "may")


def acquire_nordic_window(data, study, window):
    registry = data/"local"/study/window
    base = data/"raw/nordic-independent"/window
    for zone, folder, acquire in (("SE", "se", acquire_settlement), ("DK", "dk", acquire_settlement),
                                  ("NO", "no-esett", acquire_settlement), ("NO", "no", acquire_zonal_archive)):
        if not (base/folder).exists():
            record = acquire(registry/(zone+".json"), base/folder)
            print(folder, {key: r["issue"] for key, r in record["files"].items() if "issue" in r})


def audit(data, output, window, *, national=False):
    if national:
        span = read_italian_plan()["windows"][window]
        _, _, details = coverage(data, span)
    else:
        if window != "may":
            raise ValueError("No complete late November validation panel")
        details = inputs(data, window, may_inputs()[0]["windows"][window], geography=STUDY)
    report = {"schema_version": 1, "plan_sha256": PIN, "forecast_eligible": False, window: details}
    output.parent.mkdir(exist_ok=True, parents=True)
    with output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--acquire-terna", action="store_true")
    mode.add_argument("--acquire-nordic", action="store_true")
    mode.add_argument("--national", choices=("may", "late_november"))
    mode.add_argument("--audit-may", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.acquire_terna:
        acquire_terna(args.data)
    elif args.acquire_nordic:
        acquire_nordic(args.data)
    elif not args.output:
        parser.error("Provide --output for an audit")
    else:
        audit(args.data, args.output, args.national or "may", national=bool(args.national))
