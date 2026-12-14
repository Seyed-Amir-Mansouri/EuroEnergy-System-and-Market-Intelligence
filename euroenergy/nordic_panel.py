"""Capture the frozen August and October ENTSO-E delivery archives and check each quarter."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path

import pandas as pd

from euroenergy.entsoe_schedule import API_URL, STEP
from euroenergy.independent_panel import IndependentPanel, RIGHTS, _document, _select_window
from euroenergy.independent_prices import _capture, _requests
from euroenergy.nordic_plan import NORDIC_SHA256, read_nordic_plan
from euroenergy.sources import _sha256


ARCHIVE = Path("raw/entsoe/nordic-independent-2026")
INVENTORY = Path("docs/benchmarks/nordic-independent-entsoe-2026.json")
INVENTORY_SHA = "08c4b48979e92b16cb35dcb68dc4d9bc5ce4d8487c2b4b9eab3767e99963844b"
PRODUCTS = {"prices": ("A44", "EUR/MWh"), "italian-capacity": ("A31", "MW")}


def inventory(path=INVENTORY):
    raw = Path(path).read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != INVENTORY_SHA:
        raise ValueError("Unexpected Nordic archive inventory")
    report = json.loads(raw)
    if (report["plan_sha256"] != NORDIC_SHA256 or report["original_publication_verified"]
            or report["requests"] != report["verified"] or report["source"] != API_URL):
        raise ValueError("Incomplete Nordic archive inventory")
    return report["windows"]


def load_nordic_panel(root, timeline, start, *, inventory_path=INVENTORY):
    plan = read_nordic_plan()
    name = _select_window(plan, timeline, start)
    window = inventory(inventory_path)[name]
    matrices, documents = {}, {}
    for kind in PRODUCTS:
        entries = window[kind]["documents"]
        columns, documents[kind] = {}, {}
        for period, key, query in _requests(plan, kind):
            if period != name:
                continue
            expected = entries[key]
            last = expected["attempts"][-1]
            folder = Path(root) / ARCHIVE / last["capture"]
            values, metadata = _document(folder, name, key, query, last["sha256"], timeline,
                                         plan_sha256=NORDIC_SHA256)
            if (metadata != expected["metadata"] or expected["request"] != query
                    or metadata["receipt_sha256"] != last["receipt_sha256"] or len(values) != expected["quarters"]):
                raise ValueError(f"{name} {key} archived Nordic evidence changed")
            documents[kind][key] = metadata
            columns[key if kind == "prices" else tuple(key.split("-to-"))] = values
        if set(documents[kind]) != set(entries) or len(columns) != len(entries):
            raise ValueError(f"Unexpected Nordic {kind} coverage")
        matrices[kind] = pd.DataFrame(columns, index=timeline)
    return IndependentPanel(name, start, matrices["prices"], matrices["italian-capacity"], documents,
                            inventory_sha256=INVENTORY_SHA, plan_sha256=NORDIC_SHA256)


def _retrieve(root, request, token, attempts):
    name, key, query = request
    history = []
    for attempt in range(1, attempts + 1):
        folder = root / ARCHIVE / f"capture-{attempt:02}"
        if token:
            folder.mkdir(parents=True, exist_ok=True)
        receipt = folder / f"{name}-{key}.json"
        existing = receipt.exists()
        record = _capture(folder, name, key, query, token, plan_sha256=NORDIC_SHA256)
        entry = {"capture": folder.name, "receipt_sha256": _sha256(receipt)}
        for field in ("http_status", "issue", "retrieved_utc", "sha256"):
            if field in record:
                entry[field] = record[field]
        history.append(entry)
        if "issue" not in record or "sha256" in record:
            break
        if record.get("http_status", 500) < 500 and record["http_status"] not in (408, 429):
            break
        # A new command with a higher limit can retry an earlier failure. Never
        # issue multiple live requests for the same document within one run.
        if not existing:
            break
    return history


def audit(root, *, acquire=False, attempts=1):
    plan = read_nordic_plan()
    token = os.environ.get("ENTSOE_API_KEY") if acquire else None
    if acquire and not token:
        raise ValueError("Set ENTSOE_API_KEY to acquire missing documents")
    if attempts < 1:
        raise ValueError("Require at least one capture")
    report = {
        "schema_version": 1, "plan_sha256": NORDIC_SHA256, "source": API_URL, "reuse": RIGHTS,
        "role": "retrospective_reconstruction", "original_publication_verified": False,
        "native_minutes": 15, "requests": 0, "verified": 0, "windows": {},
    }
    for name, window in plan["windows"].items():
        report["windows"][name] = dict(window)
    for kind, (code, unit) in PRODUCTS.items():
        requests = list(_requests(plan, kind))
        with ThreadPoolExecutor(max_workers=4) as pool:
            histories = list(pool.map(lambda req: _retrieve(root, req, token, attempts), requests))
        for (window, key, query), history in zip(requests, histories, strict=True):
            group = report["windows"][window]
            timeline = pd.date_range(group["calibration_start"], group["end_exclusive"], freq=STEP, inclusive="left")
            series = group.setdefault(kind, {"product": code, "unit": unit, "documents": {}})
            entry = {"request": query, "attempts": history}
            series["documents"][key] = entry
            report["requests"] += 1
            last = history[-1]
            if "issue" in last:
                entry["issue"] = last["issue"]
                continue
            try:
                values, meta = _document(root / ARCHIVE / last["capture"], window, key, query,
                                         last["sha256"], timeline, plan_sha256=NORDIC_SHA256)
            except ValueError as error:
                entry["issue"] = str(error)
                continue
            entry.update(metadata=meta, quarters=len(values))
            report["verified"] += 1
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--acquire", action="store_true", help="Request only missing captures")
    parser.add_argument("--attempts", type=int, default=1, help="Include separate receipts for transient failures")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.root, acquire=args.acquire, attempts=args.attempts)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print({k: result[k] for k in ("requests", "verified")})
    if result["requests"] != result["verified"]:
        parser.exit(1, "Incomplete archives. See individual requests in the report.\n")
