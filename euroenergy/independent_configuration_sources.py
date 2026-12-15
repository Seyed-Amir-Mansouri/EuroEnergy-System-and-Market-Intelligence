"""Capture dated A95 evidence for the five complete independent four-country replays."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from time import sleep

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.planning_window_audit import ORIGINAL
from euroenergy.planning_windows import INDEX, INDEX_SHA
from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256
from euroenergy.swiss_configuration_sources import API_URL, TERMS, retrieve
from euroenergy.zone_configuration_sources import ZONES


ROOT = Path("data/raw/entsoe/priority-independent-configuration-2026")


def boundaries():
    studies = verified(INDEX, INDEX_SHA)["windows"]
    fields = ("calibration_start", "start", "end_exclusive")
    return {name: [studies[name][key][:10] for key in fields] for name in ORIGINAL}


def requests():
    dates = sorted({d for window in boundaries().values() for d in window})
    tasks = {}
    for zone in ZONES:
        for day in dates:
            tasks[f"{zone}-A95-{day}.xml"] = {
                "documentType": "A95", "businessType": "B11", "biddingZone_Domain": BIDDING_ZONE_EIC[zone],
                "implementation_DateAndOrTime": day}
    return tasks


def header():
    return dict(schema_version=1, purpose="historical_mapping", forecast_eligible=False,
                planning_windows_sha256=INDEX_SHA, windows=boundaries(), terms=TERMS, source=API_URL)


def captures(root, attempts):
    if attempts < 0:
        raise ValueError("Invalid number of captures")
    pending, documents, receipts, failed = requests(), {}, [], {}
    for attempt in range(1, attempts+1):
        folder = root/f"capture-{attempt:02}"
        path = folder/"receipt.json"
        report = json.loads(path.read_bytes())
        if (any(report.get(k) != v for k, v in header().items()) or report["prior_receipts"] != receipts
                or not report["files"] or list(report["files"]) != list(pending)[:len(report["files"])]):
            raise ValueError("Changed configuration scope, capture order or retry chain")
        receipts.append(_sha256(path))
        for name, row in report["files"].items():
            if row["source"] != API_URL or row["terms"] != TERMS or row["request"] != pending[name]:
                raise ValueError("Different configuration source or request")
            if "sha256" in row:
                file = folder/name
                if _sha256(file) != row["sha256"] or file.stat().st_size != row["bytes"]:
                    raise ValueError("Different configuration document")
            if "issue" in row:
                failed.setdefault(name, []).append(dict(attempt=attempt, **row))
            elif row.get("status") == 200 and row.get("sha256") and row.get("series", 0) > 0:
                documents[name] = (folder, row, receipts[-1])
                del pending[name]
            else:
                raise ValueError("Missing or incomplete configuration receipt")
    return pending, documents, receipts, failed


def acquire(root, attempt):
    token = os.environ.get("ENTSOE_API_KEY")
    if not token:
        raise ValueError("Set ENTSOE_API_KEY to acquire configuration records")
    pending, _, history, _ = captures(root, attempt-1)
    if not pending:
        raise ValueError("No outstanding configuration requests")
    output = root/f"capture-{attempt:02}"
    output.mkdir(exist_ok=False, parents=True)
    evidence = dict(header(), prior_receipts=history, files={})
    names = list(pending)

    def download(name):
        row = retrieve(output, name, API_URL, pending[name], token)
        if "issue" in row and "received_utc" not in row:
            row["failed_utc"] = datetime.now(timezone.utc).isoformat()
        return row

    with ThreadPoolExecutor(max_workers=3) as pool:
        for begin in range(0, len(names), 3):
            batch = names[begin:begin+3]
            rows = list(pool.map(download, batch))
            evidence["files"].update(zip(batch, rows, strict=True))
            temp = output/"receipt.partial"
            temp.write_text(json.dumps(evidence, indent=2, allow_nan=False)+"\n", encoding="utf-8", newline="\n")
            temp.replace(output/"receipt.json")
            print(begin+len(batch), len(names), batch[-1], [r.get("issue") for r in rows], flush=True)
            if any(row.get("status") in {401, 403, 429} for row in rows):
                raise ValueError("Access or rate limit. See partial receipt.")
            sleep(.5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--attempt", type=int, required=True)
    acquire(**vars(parser.parse_args()))
