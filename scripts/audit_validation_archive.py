"""Audit registered ENTSO-E receipt cycles without exporting values or inferring publication."""

import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree

import pandas as pd

from euroenergy.independent_panel import _block
from euroenergy.prospective_prices import _stamp
from euroenergy.sources import _sha256
from euroenergy.validation_archive import ARCHIVE, PLAN_HASH, day_bounds, folder, now, plan, schedule, write
from scripts.verify_foundation import require


def directory(path, expected):
    require(not path.is_symlink() and path.is_dir() and {f.name for f in path.iterdir()} == set(expected)
            and all(not child.is_symlink() for child in path.iterdir()), "Missing or unexpected archive files")


def value(node, name, optional=False):
    items = node.findall("{*}"+name)
    if optional and not items:
        return None
    require(len(items) == 1 and items[0].text, f"Missing or ambiguous XML field {name}")
    return items[0].text


def decode(raw, key, p, received):
    delivery, area, kind = key.split("_")
    z, product = p["zones"][area], p["products"][kind]
    first, end = day_bounds(date.fromisoformat(delivery), z["clock"])
    doc = ElementTree.fromstring(raw)
    require(value(doc, "type") == kind, "Unexpected product")
    created = _stamp(value(doc, "createdDateTime"))
    require(created <= received, "Document created after receipt")
    revision = value(doc, "revisionNumber")
    require(revision.isdigit() and int(revision) >= 1, "Invalid document revision")
    series = doc.findall("{*}TimeSeries")
    selected = []
    if kind == "A65":
        require(value(doc, "process.processType") == "A01", "Expected day-ahead forecast")
        required = {"businessType": "A04", "outBiddingZone_Domain.mRID": z["eic"],
                    "quantity_Measure_Unit.name": "MAW"}
        selected = series
        field = "quantity"
    else:
        required = {"auction.type": "A01", "businessType": "A62", "in_Domain.mRID": z["eic"],
                    "out_Domain.mRID": z["eic"], "currency_Unit.name": "EUR",
                    "price_Measure_Unit.name": "MWH"}
        for row in series:
            contract = value(row, "contract_MarketAgreement.type")
            seq = value(row, "classificationSequence_AttributeInstanceComponent.position", optional=True)
            if contract == "A01" and seq == z["price_sequence"]:
                selected.append(row)
        field = "price.amount"
    require(len(selected) == 1, "Absent or ambiguous day-ahead series")
    row = selected[0]
    require(all(value(row, k) == v for k, v in required.items()), "Wrong area, unit or business type")
    curve = value(row, "curveType")
    periods = row.findall("{*}Period")
    resolutions = {value(period, "resolution") for period in periods}
    allowed = {f"PT{n}M": n for n in product["native_minutes"]}
    require(len(resolutions) == 1 and resolutions <= set(allowed), "Mixed or unsupported native resolution")
    minutes = allowed[resolutions.pop()]
    expected = pd.date_range(first, end, inclusive="left", freq=f"{minutes}min")
    values = pd.concat([_block(period, curve, field, minutes=minutes)
                        for period in periods], verify_integrity=True).sort_index()
    require(values.index.equals(expected), "Incomplete or out-of-range delivery day")
    return dict(document_id=value(doc, "mRID"), document_revision=revision, created_utc=created.isoformat(),
                delivery_start_utc=first.isoformat(), delivery_end_exclusive_utc=end.isoformat(),
                unit=product["unit"], native_minutes=minutes, intervals=len(expected),
                excluded_series=len(series)-1, curve_type=curve,
                curve_sha256=hashlib.sha256(values.to_numpy(dtype="<f8").tobytes()).hexdigest(),
                operator_publication_utc=None, operator_revision_utc=None, forecast_issue_utc=None,
                published_history_verified=False, eligible_for_prediction=False)


def read_cycle(root, day, slot, p):
    start, stop, queries = schedule(p, day, slot)
    path = folder(root, start)
    directory(path, [*queries, "schedule.json", "close.json"])
    manifest = json.loads((path/"schedule.json").read_bytes())
    closed = json.loads((path/"close.json").read_bytes())
    require(closed["schedule_sha256"] == _sha256(path/"schedule.json")
            and manifest["plan_sha256"] == PLAN_HASH and manifest["requests"] == queries
            and set(closed["receipts"]) == set(queries), "Different capture scope")
    opened, finished = _stamp(manifest["started_utc"]), _stamp(closed["finished_utc"])
    require(start <= opened <= finished < stop and finished <= now(), "Late or invalid cycle")
    rows = {}
    previous = opened
    for key, params in queries.items():
        dest = path/key
        directory(dest, ["receipt.json", "entsoe.xml"])
        require(_sha256(dest/"receipt.json") == closed["receipts"][key], "Changed receipt")
        entry = json.loads((dest/"receipt.json").read_bytes())
        require(entry.get("status") == 200 and "issue" not in entry and entry["source"] == p["endpoint"]
                and entry["parameters"] == params and entry["file"] == "entsoe.xml", "Wrong request or response")
        raw = (dest/"entsoe.xml").read_bytes()
        require(entry["sha256"] == hashlib.sha256(raw).hexdigest() and entry["bytes"] == len(raw),
                "Changed response")
        requested, received = (_stamp(entry[k]) for k in ("requested_at_utc", "received_at_utc"))
        require(previous <= requested <= received <= finished, "Unordered or late receipt")
        previous = received
        details = decode(raw, key, p, received)
        rows[key] = dict(**details, request_utc=requested.isoformat(), receipt_utc=received.isoformat(),
                         available_from_local_capture_utc=received.isoformat(), response_sha256=entry["sha256"],
                         receipt_sha256=closed["receipts"][key], http_status=entry["status"])
    return dict(opened_utc=opened.isoformat(), completed_utc=finished.isoformat(),
                close_sha256=_sha256(path/"close.json"), rows=rows)


def changes(before, after, gap):
    require((_stamp(after["opened_utc"])-_stamp(before["completed_utc"])).total_seconds() >= gap,
            "Repeated or insufficiently separated cycles")
    require(set(before["rows"]) == set(after["rows"]), "Different cycle coverage")
    result = {}
    for key, row in before["rows"].items():
        other = after["rows"][key]
        require(row["receipt_sha256"] != other["receipt_sha256"] and
                all(row[k] == other[k] for k in ("delivery_start_utc", "delivery_end_exclusive_utc",
                                                "intervals", "native_minutes", "unit")), "Reused or unequal receipts")
        changed = row["curve_sha256"] != other["curve_sha256"]
        if row["document_id"] == other["document_id"]:
            require(int(row["document_revision"]) <= int(other["document_revision"]), "Reversed revision")
            require(not changed or row["document_revision"] != other["document_revision"],
                    "Conflicting values under one document version")
        result[key] = changed
    return result


def audit(root):
    p = plan()
    trial = p["commissioning"]
    day = date.fromisoformat(trial["date_utc"])
    cycles = {s: read_cycle(root, day, s, p) for s in trial["slots_utc"]}
    require(len(cycles) == trial["required_complete_cycles"] == 2, "Two real cycles required")
    changed = changes(*cycles.values(), trial["minimum_gap_seconds"])
    return dict(schema_version=1, plan_sha256=PLAN_HASH, source=p["source"], usage=p["usage"],
                cycles=cycles, observed_curve_change=changed, unique_native_intervals={
                    kind: sum(v["intervals"] for k, v in next(iter(cycles.values()))["rows"].items()
                              if k.endswith("_"+kind)) for kind in p["products"]},
                auction_closure_verified=False, forecast_eligible=False, fresh_evaluation=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.archive)
    write(args.output, result)
    print("Two observed cycles", result["unique_native_intervals"])
