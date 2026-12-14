"""Receipt-checked Nordic JAO domains and border observations for prespecified UTC weeks."""

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import time

import pandas as pd
import requests

from euroenergy.nordic_plan import NORDIC_SHA256, read_nordic_plan


ROOT = "https://publicationtool.jao.eu/nordic/api/data/"
SOURCE = "https://publicationtool.jao.eu/PublicationHandbook/Nordic_PublicationTool_Handbook_v1.8.1.pdf"
START = pd.Timestamp("2026-03-23T00:00Z")
END = pd.Timestamp("2026-03-30T00:00Z")
CLOCK = pd.date_range(START, END, freq="15min", inclusive="left")
PRODUCTS = {
    # Never supply the post-clearing shadow price data to the market solver.
    "domain": ("finalComputation", {"NonRedundant": True}, 3, "historical_market_domain"),
    "monitor": ("finalComputation", {"CnecName": "Border_CNEC_"}, 6, "historical_flow_projection"),
    "outcome": ("fbDomainShadowPrice", {"CnecName": "Border_CNEC_"}, 6, "validation_only"),
    "positions": ("fbDomainShadowPrice", {"CnecName": "Netposition_"}, 12, "validation_only"),
}
DEFAULT = Path("data/raw/jao/nordic-domain-20260323/capture-01")


def study_clock(window):
    if window == "march":
        return CLOCK
    windows = read_nordic_plan()["windows"]
    if window not in windows:
        raise ValueError("Unknown frozen Nordic study window")
    spec = windows[window]
    return pd.date_range(spec["start"], spec["end_exclusive"], freq="15min", inclusive="left")


def batches(kind, *, window="march"):
    endpoint, selection, hours, use = PRODUCTS[kind]
    for first in study_clock(window)[::hours*4]:
        last = first + pd.Timedelta(hours=hours)
        request = {"skip": 0, "take": 2000, "FromUtc": first.isoformat(), "ToUtc": last.isoformat(),
                   "filter": json.dumps(selection)}
        yield first.strftime("%Y%m%dT%H%MZ"), {
            "schema_version": 1, "source": ROOT + endpoint, "parameters": request, "product": kind,
            "usage": use, "resolution_minutes": 15, "unit": "MW, dimensionless PTDF",
            "source_definition": SOURCE, "licence": "Review JAO publication terms before reuse",
            "original_publication_verified": False, "complete_revision_history": False,
            **({"window": window, "plan_sha256": NORDIC_SHA256} if window != "march" else {}),
        }


def validate(raw, query):
    obj = json.loads(raw)
    params = query["parameters"]
    active = {k.lower(): v for k, v in (obj["appliedFilter"] or {}).items() if v is not None}
    expected = {k.lower(): v for k, v in json.loads(params["filter"]).items()}
    rows = obj["data"]
    if (obj["rejected"] is not False or obj["skip"] != 0 or active != expected or not rows
            or not len(rows) == obj["totalRowsWithFilter"] <= obj["totalRows"]
            or len(rows) > params["take"] or len({record["id"] for record in rows}) != len(rows)):
        raise ValueError("Rejected, truncated, duplicated or incorrectly filtered Nordic archive")
    clock = pd.date_range(params["FromUtc"], params["ToUtc"], freq="15min", inclusive="left")
    if set(x["dateTimeUtc"] for x in rows) != set(clock.strftime("%Y-%m-%dT%H:%M:%SZ")):
        raise ValueError("Missing or unexpected delivery timestamp")
    updated = pd.Timestamp(obj["lastModifiedOn"])
    if updated.tzinfo is None or updated.utcoffset().total_seconds() or pd.isna(updated):
        raise ValueError("Missing UTC modification time")
    return obj


def read(folder, kind, *, window="march"):
    for name, query in batches(kind, window=window):
        path = Path(folder) / kind / name
        receipt = json.loads(path.with_suffix(".json").read_bytes())
        raw = gzip.decompress(path.with_suffix(".json.gz").read_bytes())
        if (any(receipt[k] != v for k, v in query.items()) or receipt["http_status"] != 200 or "issue" in receipt
                or hashlib.sha256(raw).hexdigest() != receipt["sha256"]):
            raise ValueError(f"Unverified JAO Nordic {kind} input for {name}")
        obj = validate(raw, query)
        retrieved = pd.Timestamp(receipt["retrieved_utc"])
        if (retrieved.tzinfo is None or retrieved.utcoffset().total_seconds()
                or pd.isna(retrieved) or retrieved < pd.Timestamp(obj["lastModifiedOn"])
                or len(obj["data"]) != receipt["rows"]
                or receipt["last_modified_utc"] != obj["lastModifiedOn"]):
            raise ValueError("Invalid JAO capture or version evidence")
        yield receipt, obj["data"]


def acquire(folder, kind, *, window="march"):
    folder = Path(folder) / kind
    folder.mkdir(parents=True, exist_ok=True)
    with requests.Session() as session:
        for name, query in batches(kind, window=window):
            path = folder / name
            source, receipt = path.with_suffix(".json.gz"), path.with_suffix(".json")
            if receipt.exists() or source.exists():
                if not (receipt.exists() and source.exists()):
                    raise ValueError(f"Review incomplete capture {path}")
                continue
            for attempt in range(3):
                record = {**query, "retrieved_utc": datetime.now(timezone.utc).isoformat()}
                try:
                    response = session.get(query["source"], params=query["parameters"], timeout=(12, 65),
                                           allow_redirects=False)
                    record.update(http_status=response.status_code, retrieved_utc=datetime.now(timezone.utc).isoformat())
                    if response.status_code != 200:
                        raise ValueError(f"HTTP {response.status_code}")
                    raw = response.content
                    obj = validate(raw, query)
                except (requests.RequestException, ValueError, KeyError) as error:
                    record["issue"] = str(error) if isinstance(error, ValueError) else type(error).__name__
                    attempt_path = folder / f"{name}-failed-{time.time_ns()}.json"
                    with attempt_path.open("x", encoding="utf-8") as file:
                        file.write(json.dumps(record, indent=2) + "\n")
                    print(name, record["issue"], flush=True)
                    if attempt == 2:
                        break
                    delay = 4 * (attempt + 1)
                    if record.get("http_status") == 429:
                        after = response.headers.get("Retry-After", "90")
                        delay = max(delay, int(after) if after.isdecimal() else 90)
                    time.sleep(delay)
                    continue
                record.update(sha256=hashlib.sha256(raw).hexdigest(), rows=len(obj["data"]),
                              last_modified_utc=obj["lastModifiedOn"])
                with source.open("xb") as file:
                    file.write(gzip.compress(raw, compresslevel=4, mtime=0))
                with receipt.open("x", encoding="utf-8") as file:
                    file.write(json.dumps(record, indent=2) + "\n")
                print(name, record["rows"], flush=True)
                break


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path)
    parser.add_argument("--window", choices=("march", "august", "october"), default="march")
    parser.add_argument("--kind", choices=PRODUCTS, required=True)
    parser.add_argument("--acquire", action="store_true")
    args = parser.parse_args()
    if args.folder is None:
        args.folder = (DEFAULT if args.window == "march" else
                       Path("data/raw/jao/nordic-independent-2026") / args.window / "capture-01")
    if args.acquire:
        acquire(args.folder, args.kind, window=args.window)
    print(args.kind, sum(len(rows) for _, rows in read(args.folder, args.kind, window=args.window)), "verified")
