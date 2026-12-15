"""Acquire native Italian load and production for the two locked 2026 validation windows."""

import argparse
import json
import os
from pathlib import Path

import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.entsoe_schedule import API_URL
from euroenergy.italian_generation import TERMS, ZONES
from euroenergy.italian_validation_plan import ARCHIVE, PIN, read_italian_plan
from euroenergy.zonal_inputs import _capture_zonal_documents, _queries


ROOT = Path("data")/ARCHIVE/"actuals"


def jobs(window):
    period = read_italian_plan()["windows"][window]
    start, stop = pd.Timestamp(period["calibration_start"]), pd.Timestamp(period["end_exclusive"])
    for zone in ZONES:
        check_zone_delivery_window(BIDDING_ZONE_EIC[zone], start, stop)
    spec = {"zones": ZONES, "borders": [], "valid_from_utc": period["calibration_start"],
            "valid_to_utc": period["end_exclusive"]}
    return dict(_queries(spec))


def header(window):
    return {"schema_version": 1, "source": API_URL, "terms": TERMS, "plan_sha256": PIN, "window": window,
            "usage": "historical_reconstruction", "forecast_eligible": False}


def receipts(root, window, attempts):
    pending, docs, failures = jobs(window), {}, {}
    for i in range(1, attempts+1):
        folder = root/window/f"capture-{i:02}"
        if not pending and not folder.exists():
            break
        record = json.loads((folder/"source-receipt.json").read_bytes())
        files = record.pop("files")
        if not pending or record != header(window) or set(files) != set(pending):
            raise ValueError(f"Changed Italian request scope in {folder}")
        for key, row in files.items():
            if row["request"] != pending[key]:
                raise ValueError("Changed domain, date or document type")
            if "issue" in row:
                failures.setdefault(key, []).append(row["issue"])
            else:
                docs[key] = (folder, row)
                del pending[key]
    return pending, docs, failures


def acquire(root, attempt):
    token = os.environ.get("ENTSOE_API_KEY")
    if attempt < 1 or not token:
        raise ValueError("Expected a positive capture number and ENTSOE_API_KEY")
    for window in read_italian_plan()["windows"]:
        pending, _, _ = receipts(root, window, attempt-1)
        if not pending:
            continue
        folder = root/window/f"capture-{attempt:02}"
        folder.mkdir(parents=True, exist_ok=False)
        report = dict(header(window), files={})
        _capture_zonal_documents(list(pending.items()), folder, report, token)
        print(window, {k: v.get("issue", "received") for k, v in report["files"].items()}, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--attempt", type=int, default=1)
    acquire(**vars(parser.parse_args()))
