"""Bind JAO domain and clearing records to their actual delivery and projection support."""

from functools import lru_cache
import hashlib
import json
import re

import pandas as pd

from euroenergy import nordic_archive as jao
from euroenergy.entsoe_evidence import STEP, _utc
from euroenergy.nordic_domain import BORDERS, COORDS, REAL
from euroenergy.nordic_plan import NORDIC_SHA256
from euroenergy.source_contract import digest, source
from euroenergy.sources import _sha256


FIELDS = {"domain": "jao_remaining_margin", "monitor": "jao_border_projection",
          "positions": "jao_cleared_position", "outcome": "jao_cleared_flow"}


@lru_cache(maxsize=3)
def _expected(window):
    return {(kind, query["parameters"]["FromUtc"]): (key, query)
            for kind in jao.PRODUCTS for key, query in jao.batches(kind, window=window)}


def _scope(window, kind, key, query):
    p = query["parameters"]
    return dict(provider=query["source"], selection=json.loads(p["filter"]), series_id=key, window=window,
                plan_sha256=None if window == "march" else NORDIC_SHA256,
                coordinate_system=list(COORDS), coefficient_unit="dimensionless",
                delivery_start_utc=p["FromUtc"], delivery_end_exclusive_utc=p["ToUtc"],
                native_minutes=15, native_intervals=jao.PRODUCTS[kind][2]*4,
                source_definition=query["source_definition"], availability_basis="retrospective_capture",
                available_at_utc=None)


def _missing(intervals, start, stop):
    """Intersect the two-direction gaps in published coefficients with one native batch."""
    result = []
    for gap in intervals:
        left, right = max(start, _utc(gap["start"])), min(stop, _utc(gap["end_exclusive"]))
        if left < right:
            result.append({"border": gap["border"], "start": left.isoformat(), "end_exclusive": right.isoformat()})
    return result


def validate(row, start, stop):
    kind = row["product"]
    window = row["window"]
    label = kind, row["delivery_start_utc"]
    if window not in ("march", "august", "october") or label not in _expected(window):
        raise ValueError("Unexpected Nordic JAO product or period")
    name, query = _expected(window)[label]
    metadata = _scope(window, kind, name, query)
    modified, retrieved = _utc(row["last_modified_utc"]), _utc(row["retrieved_utc"])
    if (row["field"] != FIELDS[kind] or row["areas"] != list(REAL) or row["dataset"] != "JAO/" + kind
            or row["usage"] != query["usage"] or row["terms"] != query["licence"]
            or any(row[k] != v for k, v in metadata.items()) or modified > retrieved or retrieved < stop
            or not re.fullmatch("[0-9a-f]{64}", row["receipt_sha256"])):
        raise ValueError("Invalid JAO identity, purpose, coordinates, units or timing")
    n, rows = row["native_intervals"], row["published_rows"]
    monitor = kind in {"monitor", "outcome"}
    if (type(rows) is not int or not n <= rows <= query["parameters"]["take"]
            or monitor and rows != n*2*len(BORDERS) or kind == "positions" and rows != n*len(COORDS)):
        raise ValueError("Incomplete JAO batch")
    missing, last = 0, {}
    for gap in row["unavailable_projections"]:
        a, b = _utc(gap["start"]), _utc(gap["end_exclusive"])
        border = gap["border"]
        if (not monitor or border not in BORDERS or a != a.floor(STEP) or b != b.floor(STEP)
                or not last.get(border, start) <= a < b <= stop):
            raise ValueError("Invalid or overlapping JAO gap")
        missing += 2*((b-a)//STEP)
        last[border] = b
    if row["usable_rows"] != rows - missing:
        raise ValueError("Unavailable JAO projections cannot be counted as flows")


def records(folder, window, kind, checked, gaps, reference):
    """Use only the hashes independently checked by load_domain and check_published."""
    result, receipts = [], []
    for name, query in jao.batches(kind, window=window):
        path = folder / kind / (name + ".json")
        receipt = json.loads(path.read_bytes())
        start, stop = (query["parameters"][k] for k in ("FromUtc", "ToUtc"))
        if (receipt["sha256"] != checked[start] or any(receipt[k] != v for k, v in query.items())
                or receipt["http_status"] != 200 or "issue" in receipt):
            raise ValueError("JAO receipt differs from the verified market or validation document")
        receipts.append({"from": start, "to": stop, "sha256": checked[start], "receipt_sha256": _sha256(path),
                         "rows": receipt["rows"], "last_modified": receipt["last_modified_utc"],
                         "retrieved_utc": receipt["retrieved_utc"]})
        missing = _missing(gaps, _utc(start), _utc(stop)) if kind in {"monitor", "outcome"} else []
        count = sum(2*((_utc(g["end_exclusive"])-_utc(g["start"]))//STEP) for g in missing)
        result.append(source(
            FIELDS[kind], "JAO/" + kind, query["usage"], REAL, checked[start], query["licence"],
            **_scope(window, kind, name, query), product=kind, receipt_sha256=receipts[-1]["receipt_sha256"],
            retrieved_utc=receipt["retrieved_utc"], last_modified_utc=receipt["last_modified_utc"],
            published_rows=receipt["rows"], usable_rows=receipt["rows"] - count, unavailable_projections=missing,
        ))
    if (len(checked) != len(result) or len(result) != reference["batches"]
            or sum(r["native_intervals"] for r in result) != 672):
        raise ValueError("Different JAO batch count or delivery support")
    if window == "march":
        matched = digest(checked) == reference["sorted_batch_hashes_sha256"]
    else:
        raw = json.dumps(receipts, sort_keys=True).encode()
        matched = hashlib.sha256(raw).hexdigest() == reference["ordered_receipts_sha256"]
    if not matched:
        raise ValueError("Different JAO archive from the original study")
    return result
