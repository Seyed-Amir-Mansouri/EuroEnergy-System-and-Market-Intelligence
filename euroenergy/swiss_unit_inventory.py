"""Audit March A73 nuclear units against their production resources and operator evidence."""

import argparse
from html import unescape
import json
from pathlib import Path
import re
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy import national_inventory
from euroenergy.entsoe_evidence import _checked_xml, _utc
from euroenergy.history import GOSGEN_MARCH_NET_MWH, GOSGEN_NET_MW, GOSGEN_NOTICE, GOSGEN_RESTART
from euroenergy.nordic_evidence import BENCHMARKS
from euroenergy.routing_inventory import verified, verified_parent
from euroenergy.source_contract import digest, source, summarize
from euroenergy.sources import _sha256
from euroenergy.swiss_unit_sources import API_URL, DAYS, EIC, PAGES, ROOT, TERMS, queries


PARENT = "c2a8ae3f7d3065db690abdfaae224d7c92827de8e5a9f6141260c956bc2c1fb5"
RECEIPT = "c033db8ae4d3b6998980e8fdc80af422ae272df24f4d730dc51cc67305622cc7"
RETRY = "a44da49278db9dff04dc56e577ae70cd014c8af50eb68697277896cf1e6ccd1e"
FAILED = "c5d906b58ba311f584db522946c58adfade93249bca20f12da6eeacf00a6d87d"
GOSGEN = "12W-0000000945-0"
UNITS = {
    "12W-0000000431-4": ("12W-0000000017-E", "Beznau 1"),
    "12W-0000000433-Z": ("12W-0000000017-E", "Beznau 2"),
    "12W-0000000438-K": ("12W-0000000052-D", "Leibstadt"),
    GOSGEN: ("12W-0000000056-1", "Kernkraftwerk Gösgen"),
}
UTC_DAYS = DAYS.tz_convert("UTC")
HOURS = pd.date_range(UTC_DAYS[0], UTC_DAYS[-1], freq="h", inclusive="left")


def validate(row, start, stop):
    """Keep A73 unit generation distinct from availability and from the parent resource."""
    unit = row["series_id"]
    if (row["dataset"] != "A73/A16/B14" or row["areas"] != ["CH"] or row["eic"] != [EIC["CH"]]
            or row["usage"] != "validation_only" or row["terms"] != TERMS or row["native_minutes"] != 60
            or row["availability_basis"] != "retrospective_capture" or row["receipt_sha256"] != RECEIPT
            or unit not in UNITS or UNITS[unit] != (row["registered_resource"], row["unit_name"])
            or start not in UTC_DAYS[:-1] or stop != UTC_DAYS[UTC_DAYS.get_loc(start)+1]
            or row["hours"] != (stop-start)/pd.Timedelta(hours=1) or not row["document_id"]
            or not row["document_revision"] or row["curve"] != "A03" or row["reported_basis"] != "unspecified"
            or not re.fullmatch("[0-9a-f]{64}", row["values_sha256"])
            or not stop <= _utc(row["created_utc"]) <= _utc(row["available_at_utc"])):
        raise ValueError("Invalid A73 unit identity, timestamps or eligibility")


def _field(node, key):
    values = node.findall("{*}"+key)
    if len(values) != 1 or not values[0].text:
        raise ValueError(f"Missing or duplicate {key}")
    return values[0].text


def _span(node, key, start, stop):
    return (_utc(_field(node, key+"/{*}start")), _utc(_field(node, key+"/{*}end"))) == (start, stop)


def hourly(raw, start, stop):
    """Expand variable blocks within a single local day. Require the first position on each curve."""
    root = ElementTree.fromstring(raw)
    if (_field(root, "type") != "A73" or _field(root, "process.processType") != "A16"
            or not _span(root, "time_Period.timeInterval", start, stop)):
        raise ValueError("Wrong generation document or date")
    clock = pd.date_range(start, stop, freq="h", inclusive="left")
    table = {}
    for series in root.findall("{*}TimeSeries"):
        code = _field(series, "MktPSRType/{*}PowerSystemResources/{*}mRID")
        identity = (_field(series, "registeredResource.mRID"),
                    _field(series, "MktPSRType/{*}PowerSystemResources/{*}name"))
        if (code in table or UNITS.get(code) != identity or _field(series, "businessType") != "A01"
                or _field(series, "objectAggregation") != "A06" or _field(series, "curveType") != "A03"
                or _field(series, "inBiddingZone_Domain.mRID") != EIC["CH"]
                or series.find("{*}outBiddingZone_Domain.mRID") is not None
                or _field(series, "MktPSRType/{*}psrType") != "B14"
                or _field(series, "quantity_Measure_Unit.name") != "MAW"):
            raise ValueError("Unexpected Swiss unit or generation basis")
        periods = series.findall("{*}Period")
        if (len(periods) != 1 or _field(periods[0], "resolution") != "PT60M"
                or not _span(periods[0], "timeInterval", start, stop)):
            raise ValueError("Inconsistent 60-minute period")
        points = periods[0].findall("{*}Point")
        position = np.array([int(_field(p, "position")) for p in points])
        values = np.array([float(_field(p, "quantity")) for p in points])
        if (not len(points) or position[0] != 1 or position[-1] > len(clock) or (np.diff(position) <= 0).any()
                or not np.isfinite(values).all() or (values < 0.).any()):
            raise ValueError("Invalid A03 block positions or MW")
        table[code] = np.repeat(values, np.diff(np.r_[position, len(clock)+1]))
    if set(table) != set(UNITS):
        raise ValueError("Incomplete Swiss unit panel")
    return pd.DataFrame(table, index=clock, columns=list(UNITS))


def _receipt(folder, expected):
    path = folder / "source-receipt.json"
    records = json.loads(path.read_bytes())
    if (_sha256(path) != expected or records["source"] != API_URL or records["terms"] != TERMS
            or records["usage"] != "validation_only" or records["forecast_eligible"] is not False):
        raise ValueError("Different Swiss unit receipt")
    return records


def _operator(folder, files):
    markers = {"rating.html": ("Kernkraftwerk Gösgen", "Net electric output 1010 MWe"),
               "restart.html": ("23. März 2026 16:10", "23. März 2026, 13 Uhr"),
               "march.html": ("14. April 2026 14:20", "Nettoerzeugung 173'520 MWh")}
    for name, url in PAGES.items():
        page = folder / name
        row = files[name]
        text = " ".join(unescape(re.sub("<[^>]+>", " ", page.read_text(encoding="utf-8"))).split())
        if (row["url"] != url or row["status"] != 200 or _sha256(page) != row["sha256"]
                or not all(token in text for token in markers[name])):
            raise ValueError("Different operator or SFOE evidence")
    if (GOSGEN_RESTART != pd.Timestamp("2026-03-23T12Z") or GOSGEN_NOTICE != pd.Timestamp("2026-03-23T15:10Z")
            or GOSGEN_NET_MW != 1010. or GOSGEN_MARCH_NET_MWH != 173520.):
        raise ValueError("Recovery assumptions no longer match archived evidence")


def collect(root=ROOT):
    folder = root / "capture-01"
    capture = _receipt(folder, RECEIPT)
    _operator(folder, capture["operator"])
    files = capture["files"]
    if set(files) != set(dict(queries())) or len({v["document_id"] for v in files.values()}) != len(files):
        raise ValueError("Missing or repeated daily documents")
    pieces, rows = [], []
    for (name, query), start, stop in zip(queries(), UTC_DAYS[:-1], UTC_DAYS[1:], strict=True):
        entry = files[name]
        if _utc(entry["requested_utc"]) > _utc(entry["retrieved_utc"]):
            raise ValueError("Implausible receipt times")
        values = hourly(_checked_xml(folder, name, query, entry), start, stop)
        pieces.append(values)
        for unit, (registered, label) in UNITS.items():
            rows.append(source(
                "actual_generation_by_unit", "A73/A16/B14", "validation_only", ["CH"], entry["sha256"], TERMS,
                receipt_sha256=RECEIPT, series_id=unit, registered_resource=registered, unit_name=label,
                native_minutes=60, curve="A03", hours=len(values), reported_basis="unspecified", eic=[EIC["CH"]],
                availability_basis="retrospective_capture", available_at_utc=entry["retrieved_utc"],
                document_id=entry["document_id"], document_revision=entry["revision"], created_utc=entry["created_utc"],
                delivery_start_utc=start.isoformat(), delivery_end_exclusive_utc=stop.isoformat(),
                values_sha256=digest(values[unit].tolist())))
    frame = pd.concat(pieces)
    if not frame.index.equals(HOURS) or len(frame) != 743:
        raise ValueError("Swiss civil March must cover 743 hours")
    name, query = list(queries())[22]
    failed = _receipt(root/"sample-01", FAILED)["files"][name]
    sample = root / "sample-02"
    entry = _receipt(sample, RETRY)["files"][name]
    repeated = hourly(_checked_xml(sample, name, query, entry), UTC_DAYS[22], UTC_DAYS[23])
    if (failed["request"] != query or failed["http_status"] != 599 or not repeated.equals(pieces[22])):
        raise ValueError("Inconsistent March 23 retry or generation")
    measured = frame[GOSGEN]
    total = float(measured.sum())
    excess = measured[measured > GOSGEN_NET_MW]
    extension = {
        "scope": "Swiss March 2026 nuclear output, validation only. The reported basis is unspecified.",
        "receipt_sha256": RECEIPT, "retry_sha256": RETRY, "failed_sample_sha256": FAILED,
        "retry": {"request": query, "first_status": 599, "repeat_status": 200, "matched_unit_hours": repeated.size},
        "documents": len(files), "unit_hours": frame.size, "additional": summarize(rows),
        "sources": capture["operator"], "generation_mwh": frame.sum().to_dict(),
        "units": {k: {"resource": v[0], "name": v[1], "injection_bus": None} for k, v in UNITS.items()},
        "gosgen": {"restart_utc": GOSGEN_RESTART.isoformat(), "notice_utc": GOSGEN_NOTICE.isoformat(),
                   "monthly_report_utc": "2026-04-14T12:20:00+00:00", "net_rating_mw": GOSGEN_NET_MW,
                   "reported_net_mwh": GOSGEN_MARCH_NET_MWH, "a73_minus_reported_net_mwh": total-GOSGEN_MARCH_NET_MWH,
                   "a73_pre_restart_mwh": float(measured[measured.index < GOSGEN_RESTART].sum()),
                   "a73_peak_mw": float(measured.max()), "above_net_rating_hours": len(excess)},
    }
    return frame, rows, extension


def build(root, original, output):
    benchmark = verified(BENCHMARKS / "source-inventory-commodities-2026.json", PARENT)
    previous, base = verified_parent(original, benchmark, "commodities")
    _, rows, extension = collect(root)
    return national_inventory.append_inventory(original, output, previous, base, rows, extension, "swiss_units")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--original", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    result = build(**vars(parser.parse_args()))
    print(result["records"], result["records_sha256"])
