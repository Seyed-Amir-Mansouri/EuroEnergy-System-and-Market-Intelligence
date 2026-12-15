"""Collect base replay data separately from the frozen ENTSO-E price panel."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
from itertools import groupby
import json
from pathlib import Path
import time

import pandas as pd
import requests

from euroenergy.nordic_plan import read_nordic_plan
from euroenergy.replay_archive import verify_replay_sources
from euroenergy.sources import _valid_grid_file, download, market_folder, replay_downloads
from euroenergy.validation_plan import read_plan


def acquire_danish(folder, window):
    """Keep calibration and replay settlement documents separate on the provider's UTC clock."""
    endpoint = "https://api.energidataservice.dk/dataset/ProductionConsumptionSettlement"
    parts = {"calibration": ("calibration_start", "start"), "week": ("start", "end_exclusive")}
    folder = Path(folder)
    folder.mkdir(exist_ok=True, parents=True)
    records = {}
    for label, (first, last) in parts.items():
        path = folder / f"ProductionConsumptionSettlement-{label}-limit500.json"
        receipt = path.with_suffix(".receipt.json")
        query = {"start": window[first].removesuffix("Z"), "end": window[last].removesuffix("Z"),
                 "timezone": "UTC", "limit": 500}
        url = requests.Request("GET", endpoint, params=query).prepare().url
        if not path.exists() and not receipt.exists():
            for attempt in range(3):
                response = requests.get(endpoint, params=query, timeout=(10, 55), allow_redirects=False)
                if response.status_code != 429 or attempt == 2:
                    break
                retry = response.headers.get("Retry-After", "")
                if retry.isdecimal():
                    delay = max(1, int(retry))
                elif retry:
                    delay = max(1, (pd.Timestamp(retry) - pd.Timestamp.now(tz="UTC")).total_seconds())
                else:
                    delay = 65
                print(f"Energinet {label} HTTP 429. Retrying in {delay:.0f} seconds.", flush=True)
                time.sleep(delay)
            if response.status_code != 200 or response.url != url:
                raise ValueError(f"Unexpected Danish {label} response HTTP {response.status_code}")
            raw, payload = response.content, response.json()
            if payload["dataset"] != "ProductionConsumptionSettlement" or len(payload["records"]) != 336:
                raise ValueError("Unexpected Danish settlement inventory")
            source = {"url": url, "status": response.status_code, "records": len(payload["records"]),
                      "retrieved_utc": datetime.now(timezone.utc).isoformat(),
                      "last_modified": response.headers.get("Last-Modified"), "sha256": hashlib.sha256(raw).hexdigest()}
            with path.open("xb") as file:
                file.write(raw)
            with receipt.open("x", encoding="utf-8") as file:
                file.write(json.dumps(source, indent=2) + "\n")
        record = json.loads(receipt.read_bytes())
        if record["url"] != url or pd.Timestamp(record["retrieved_utc"]).tzinfo is None:
            raise ValueError("Danish settlement query or retrieval time differs from the fixed request")
        records[label] = record
    from euroenergy.settlement_replay import _danish_production

    times = pd.date_range(window["calibration_start"], window["end_exclusive"], freq="15min", inclusive="left")
    _danish_production(folder, times)
    return records


def _collect(items):
    # A separate serial queue per Energy-Charts endpoint, including retries.
    # The HTTP session handles Retry-After. Cache hits need no delay.
    result = []
    next_request = 0
    for item in items:
        if item.path.parent.name in {"public_power", "cbet"} and not item.path.exists():
            time.sleep(max(0, next_request - time.monotonic()))
            next_request = time.monotonic() + 31
        if item.md5 and item.path.exists() and not _valid_grid_file(item, item.path):
            raise ValueError(f"Preserve and review the changed grid file {item.path.name}")
        result.append(download(item))
    return result


def acquire_base(root, start, end):
    archive = market_folder(root, start, end)
    manifest = archive / "sources.json"
    if not manifest.exists():
        items = [i for i in replay_downloads(root, start, end) if i.path.parent.name != "price"]
        groups = [list(group) for _, group in groupby(sorted(items, key=lambda x: x.url), key=lambda x: x.url)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            receipts = [record for batch in pool.map(_collect, groups) for record in batch]
        archive.mkdir(parents=True, exist_ok=True)
        with manifest.open("x", encoding="utf-8") as file:
            file.write(json.dumps(receipts, indent=2) + "\n")
    return verify_replay_sources(root, start, end, separate_prices=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--nordic", action="store_true", help="Require the frozen August and October plan")
    group.add_argument("--routing", action="store_true", help="Require the frozen June and September plan")
    group.add_argument("--italian", action="store_true", help="Require the frozen May and late November plan")
    group.add_argument("--external", action="store_true", help="Require the frozen January and July trade plan")
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--danish-only", action="store_true", help="Collect Energinet production settlements")
    args = parser.parse_args()
    if args.external:
        from euroenergy.external_validation_plan import read_external_plan

        plan = read_external_plan(args.plan)
    elif args.italian:
        from euroenergy.italian_validation_plan import read_italian_plan

        plan = read_italian_plan(args.plan)
    elif args.routing:
        from euroenergy.routing_plan import read_routing_plan

        plan = read_routing_plan(args.plan)
    else:
        plan = read_nordic_plan(args.plan) if args.nordic else read_plan(args.plan)
    for name, window in plan["windows"].items():
        if window["role"] == "independent":
            print(f"Checking {name}", flush=True)
            if args.danish_only:
                records = acquire_danish(args.root / "raw/nordic-independent" / name / "energinet", window)
                print(name, {part: item["records"] for part, item in records.items()}, flush=True)
                continue
            result = acquire_base(args.root, window["calibration_start"], window["end_exclusive"])
            print(name, result["status_counts"], flush=True)
