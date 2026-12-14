"""Capture reserved ENTSO-E archives and inspect identifiers and delivery periods only."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from xml.etree import ElementTree

import pandas as pd
import requests

from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.entsoe_schedule import API_URL, STEP
from euroenergy.italian_market import SACOI, TRANSIT, ZONES
from euroenergy.validation_plan import PLAN_SHA256, read_plan


def _domains(plan, kind):
    if kind == "prices":
        for zone in plan["observed_zones"]:
            yield zone, zone, zone, {"documentType": "A44"}
    elif kind == "italian-capacity":
        for a, b in plan["internal_spreads"]:
            if a not in ZONES or b not in ZONES:
                continue
            # The SACOI corridor consists of two directed legs in each direction.
            paths = [(a, TRANSIT), (TRANSIT, b)] if {a, b} == SACOI else [(a, b)]
            for left, right in paths:
                for origin, target in ((left, right), (right, left)):
                    yield f"{origin}-to-{target}", origin, target, {
                        "documentType": "A31", "auction.Type": "A01", "contract_MarketAgreement.Type": "A01",
                    }
    else:
        raise ValueError("Unexpected archive type")


def _requests(plan, kind="prices"):
    for zone, origin, target, params in _domains(plan, kind):
        source, destination = BIDDING_ZONE_EIC[origin], BIDDING_ZONE_EIC[target]
        for name, window in plan["windows"].items():
            if window["role"] != "independent":
                continue
            start, end = pd.Timestamp(window["calibration_start"]), pd.Timestamp(window["end_exclusive"])
            for code in (source, destination):
                check_zone_delivery_window(code, start, end)
            yield name, zone, {
                **params, "in_Domain": destination, "out_Domain": source,
                "periodStart": start.strftime("%Y%m%d%H%M"), "periodEnd": end.strftime("%Y%m%d%H%M"),
            }


def _periods(raw, zone, query):
    """The API can return full local delivery days outside the requested UTC window."""
    root = ElementTree.fromstring(raw)
    if root.findtext("{*}type") != query["documentType"] or not root.findall("{*}TimeSeries"):
        raise ValueError("No series for the requested ENTSO-E product")
    created = pd.Timestamp(root.findtext("{*}createdDateTime"))
    if (created.tzinfo is None or not root.findtext("{*}mRID", "").strip()
            or not root.findtext("{*}revisionNumber", "").strip()):
        raise ValueError("Missing document identity, creation clock or revision")
    day_ahead = {
        "in_Domain.mRID": query["in_Domain"], "out_Domain.mRID": query["out_Domain"],
        "auction.type": "A01", "contract_MarketAgreement.type": "A01",
    }
    if query["documentType"] == "A44":
        day_ahead.update({"currency_Unit.name": "EUR", "price_Measure_Unit.name": "MWH", "businessType": "A62"})
    elif query["documentType"] == "A31":
        day_ahead.update({"quantity_Measure_Unit.name": "MAW", "businessType": "A31"})
    else:
        raise ValueError("Unknown ENTSO-E product")
    start, end = [pd.to_datetime(query[k], format="%Y%m%d%H%M", utc=True) for k in ("periodStart", "periodEnd")]
    sequence = "1" if zone in ("DE-LU", "AT") else None
    periods = []
    for series in root.findall("{*}TimeSeries"):
        if series.findtext("{*}classificationSequence_AttributeInstanceComponent.position") != sequence:
            continue
        if (any(series.findtext(f"{{*}}{k}") != v for k, v in day_ahead.items())
                or series.findtext("{*}curveType") not in {"A01", "A03"}):
            raise ValueError("Unexpected contract, zone, currency, unit or curve")
        for period in series.findall("{*}Period"):
            a, b = [pd.Timestamp(period.findtext(f"{{*}}timeInterval/{{*}}{k}")) for k in ("start", "end")]
            if (period.findtext("{*}resolution") != "PT15M" or a.tzinfo is None or b.tzinfo is None
                    or a != a.floor(STEP) or b != b.floor(STEP) or a >= b):
                raise ValueError("Invalid native delivery period")
            if a < end and b > start:
                periods.append((max(a, start), min(b, end)))
    cursor = start
    for a, b in sorted(periods):
        if a != cursor:
            raise ValueError("Gap or overlapping delivery periods")
        cursor = b
    if cursor != end:
        raise ValueError("Missing intended sequence or incomplete delivery periods")
    return {
        "sequence": sequence or "unnumbered", "resolution": "PT15M", "delivery_periods": len(periods),
        "period_quarters": int((end-start)/STEP), "created_utc": root.findtext("{*}createdDateTime"),
        "document_id": root.findtext("{*}mRID"), "revision": root.findtext("{*}revisionNumber"),
    }


def _capture(directory, name, zone, query, token, *, plan_sha256=PLAN_SHA256):
    path = directory / f"{name}-{zone}.xml"
    receipt = path.with_suffix(".json")
    if receipt.exists():
        record = json.loads(receipt.read_bytes())
        if (record["request"] != query or record["source"] != API_URL or record["zone"] != zone
                or record["plan_sha256"] != plan_sha256 or record["window"] != name):
            raise ValueError("Receipt differs from the frozen request")
        if "sha256" in record:
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != record["sha256"]:
                raise ValueError("Raw archive changed after capture")
            if "issue" not in record and _periods(raw, zone, query) != record["metadata"]:
                raise ValueError("Archive metadata changed after capture")
        elif path.exists() or "issue" not in record:
            raise ValueError("Incomplete source receipt")
        return record
    if path.exists():
        raise ValueError("Unreceipted source archive")
    if not token:
        raise ValueError("ENTSOE_API_KEY is needed to retrieve missing documents")
    record = {"source": API_URL, "request": query, "zone": zone, "window": name, "plan_sha256": plan_sha256}
    try:
        response = requests.get(API_URL, params={**query, "securityToken": token},
                                timeout=(8, 35), allow_redirects=False)
        record["http_status"] = response.status_code
        raw = response.content
        if token.encode() in raw:
            record["issue"] = "Source echoed credentials. Response withheld."
        elif response.status_code != 200:
            record["issue"] = f"HTTP {response.status_code}"
        else:
            try:
                record["metadata"] = _periods(raw, zone, query)
            except (ValueError, ElementTree.ParseError):
                record["issue"] = "Unverified metadata, contract, sequence or delivery periods"
            record["sha256"] = hashlib.sha256(raw).hexdigest()
            with path.open("xb") as file:
                file.write(raw)
    except requests.RequestException as error:
        # Exception messages may contain the authenticated URL.
        record["issue"] = type(error).__name__
    record["retrieved_utc"] = datetime.now(timezone.utc).isoformat()
    with receipt.open("x", encoding="utf-8") as file:
        file.write(json.dumps(record, indent=2, allow_nan=False) + "\n")
    return record


def acquire(plan_path, directory, kind="prices"):
    plan = read_plan(plan_path)
    directory = Path(directory)
    directory.mkdir(exist_ok=True, parents=True)
    token = os.environ.get("ENTSOE_API_KEY")

    def get(request):
        return _capture(directory, *request, token)

    with ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(get, _requests(plan, kind)))
    return {
        "schema_version": 1, "plan_sha256": PLAN_SHA256, "source": API_URL,
        "role": "retrospective_validation_only", "original_publication_verified": False,
        "kind": kind, "scope": "Delivery periods only. Point values and point coverage unexamined.",
        "requests": len(records), "verified_periods_by_document": sum("metadata" in row for row in records),
        "documents": records,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--kind", choices=("prices", "italian-capacity"), default="prices")
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = acquire(args.plan, args.directory, args.kind)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "documents"}))
    if result["requests"] != result["verified_periods_by_document"]:
        parser.exit(1, "Some requests remain unresolved. See the receipt.\n")
