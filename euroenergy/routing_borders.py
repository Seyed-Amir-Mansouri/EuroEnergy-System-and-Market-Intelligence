"""Separate native-hour market limits from independent A09 schedules and A11 meters."""

import argparse
import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import balkan_exchanges as borders
from euroenergy import entsoe_evidence as api
from euroenergy.balkan_nominations import nominations
from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.bulgarian_capacity import LINKS, bounds
from euroenergy.entsoe_schedule import API_URL, STEP
from euroenergy.routing_plan import ARCHIVE, PLAN_DIGEST, read_routing_plan
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import _capture_zonal_documents, _validation_queries


PRODUCTS = {"limits": "historical_reconstruction", "observations": "validation_only"}
INVENTORY = Path("docs/benchmarks/routing-independent-borders-2026.json")
INVENTORY_SHA = "a300824c65c95e98d5ba07090ddd98ca2c91d7ee2b7f8684b29502d2c3f5226c"


def inventory(path=INVENTORY):
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != INVENTORY_SHA:
        raise ValueError("Unverified independent border inventory")
    report = json.loads(raw)
    if report["plan_sha256"] != PLAN_DIGEST or report["forecast_eligible"] is not False:
        raise ValueError("Wrong border study")
    return report["windows"]


def configuration(window, product):
    plan = read_routing_plan()
    if window not in plan["windows"] or product not in PRODUCTS:
        raise ValueError("Unregistered study window or product")
    span = plan["windows"][window]
    clock = pd.date_range(span["start"], span["end_exclusive"], freq=STEP, inclusive="left")
    start, stop = clock[0], clock[-1]+STEP
    tasks = {}
    for pair in map(tuple, plan["validation"]["borders"]):
        for zone in pair:
            check_zone_delivery_window(BIDDING_ZONE_EIC[zone], start, stop)
        for key, q in _validation_queries(pair, start, stop):
            if product == "observations":
                if pair != ("GR", "AL") or key.startswith("A11"):
                    tasks[key] = q
            elif pair in LINKS and key.startswith("A09"):
                tasks["A31"+key[3:]] = {**q, "documentType": "A31", "auction.Type": "A01"}
                if pair == ("BG", "RO"):
                    explicit = {k: v for k, v in q.items() if k != "contract_MarketAgreement.Type"}
                    tasks["A26"+key[3:]] = {**explicit, "documentType": "A26", "businessType": "B08"}
    header = {"schema_version": 1, "plan_sha256": PLAN_DIGEST, "source": API_URL,
              "terms": borders.header()["terms"], "source_publication_history_verified": False,
              "usage": PRODUCTS[product], "unit": "MW", "window": window,
              "start_utc": start.isoformat(), "end_exclusive_utc": stop.isoformat()}
    return clock, header, tasks


def capture(root, window, product, attempt):
    token = os.environ.get("ENTSOE_API_KEY")
    if not token:
        raise ValueError("Set ENTSOE_API_KEY for routing evidence")
    _, header, tasks = configuration(window, product)
    folder = root / ARCHIVE / window / f"{product}-{attempt:02}"
    folder.mkdir(exist_ok=False, parents=True)
    records = _capture_zonal_documents(tasks.items(), folder, {**header, "files": {}}, token)
    failures = {k: row["issue"] for k, row in records["files"].items() if "issue" in row}
    print(window, product, len(tasks), failures, flush=True)


def series(folder, key, query, entry, clock):
    raw = api._checked_xml(folder, key, query, entry)
    if (not entry["document_id"] or not entry["revision"] or len(entry["native_resolutions"]) != 1
            or max(api._utc(entry["created_utc"]), api._utc(entry["requested_utc"]),
                   clock[-1]+STEP) > api._utc(entry["retrieved_utc"])):
        raise ValueError("Unexpected document timestamps or identifier")
    kind = query["documentType"]
    minutes = {"PT15M": 15, "PT60M": 60}.get(entry["native_resolutions"][0])
    if not minutes or (kind != "A09" and minutes != 60):
        raise ValueError("Unmatched native delivery interval")
    a, b = key[4:].split("-to-")
    if kind == "A31":
        values = borders.capacity(raw, query, minutes)
    elif kind == "A26":
        horizons = nominations(raw, query, minutes)
        if "A01" not in horizons:
            raise ValueError("No explicit daily nomination")
        values = horizons["A01"]
    else:
        values = borders.direction(raw, a, b, kind, minutes, clock=clock)
    if (not len(values) or not np.isfinite(values).all() or values.lt(0.).any()
            or not values.index.floor(f"{minutes}min").equals(values.index)):
        raise ValueError("Invalid native quantities or delivery clock")
    observed = values.reindex(clock[::minutes//15])
    if observed.dropna().empty:
        raise ValueError("No observations within the requested delivery week")
    holes = clock[np.repeat(observed.isna().to_numpy(), minutes//15)]
    return observed, {"areas": [a, b], "native_minutes": minutes, "native_intervals": int(observed.count()),
                      "outside_native_intervals": len(values)-int(observed.count()),
                      "normalized_mw_sha256": api._values_digest(observed.dropna()),
                      "missing_utc": api._spans(holes)}


def verify(root, window, product, attempt=1):
    clock, header, tasks = configuration(window, product)
    folder = root / ARCHIVE / window / f"{product}-{attempt:02}"
    path = folder / "source-receipt.json"
    manifest = json.loads(path.read_bytes())
    if ({k: v for k, v in manifest.items() if k != "files"} != header or set(manifest["files"]) != set(tasks)):
        raise ValueError("Changed routing source, role or scope")
    records, values, unavailable = {}, {}, {}
    for key, q in tasks.items():
        entry = manifest["files"][key]
        if entry["request"] != q:
            raise ValueError("Different query from the frozen delivery request")
        if "issue" in entry:
            if "sha256" in entry and entry["sha256"] != _sha256(folder / (key+".xml")):
                raise ValueError("Changed failed acquisition")
            unavailable[key] = {**entry, "missing_utc": api._spans(clock)}
            continue
        result, details = series(folder, key, q, entry, clock)
        values[key] = result
        records[key] = {**entry, **details}
    return values, {**header, "attempt": attempt, "receipt_sha256": _sha256(path), "documents": records,
                    "unavailable": unavailable,
                    "complete": not unavailable and all(not row["missing_utc"] for row in records.values())}


def limits(root, window, expected):
    values, report = verify(root, window, "limits", expected["attempt"])
    if report != expected or not report["complete"]:
        raise ValueError("Unverified implicit offers or daily nominations")
    clock, _, _ = configuration(window, "limits")
    return bounds(values, clock=clock)


def measurements(root, window, expected):
    values, report = verify(root, window, "observations", expected["attempt"])
    if report != expected or not report["complete"]:
        raise ValueError("Unverified comparison data")
    net = {}
    for a, b in read_routing_plan()["validation"]["borders"]:
        for kind in (("A11",) if b == "AL" else ("A09", "A11")):
            forward, reverse = values[f"{kind}-{a}-to-{b}"], values[f"{kind}-{b}-to-{a}"]
            if not forward.index.equals(reverse.index):
                raise ValueError("Different directional reporting clocks")
            net[kind, a, b] = forward-reverse
    return net


def audit(root, output, attempt=1, acquire=False):
    if attempt < 1:
        raise ValueError("Require a numbered capture")
    report = {"schema_version": 1, "plan_sha256": PLAN_DIGEST, "forecast_eligible": False, "windows": {}}
    for window in read_routing_plan()["windows"]:
        report["windows"][window] = {}
        for product in PRODUCTS:
            if acquire:
                capture(root, window, product, attempt)
            _, evidence = verify(root, window, product, attempt)
            report["windows"][window][product] = evidence
    output.parent.mkdir(exist_ok=True, parents=True)
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--attempt", type=int, default=1)
    parser.add_argument("--acquire", action="store_true")
    audit(**vars(parser.parse_args()))
