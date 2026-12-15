"""Cross-check individual ENTSO-E A80 revisions against monthly generation notices."""

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.entsoe_schedule import API_URL
from euroenergy.outage_revision_archive import BATCHES, planned
from euroenergy.source_contract import digest


def _utc(text):
    time = pd.Timestamp(text)
    if pd.isna(time) or str(time.tz) != "UTC":
        raise ValueError("A80 timestamps must be explicit UTC")
    return time


def _interval(root, field):
    interval = root.find("{*}" + field)
    if interval is None:
        raise ValueError("Missing A80 time interval")
    start, stop = (_utc(interval.findtext("{*}" + key)) for key in ("start", "end"))
    if stop <= start:
        raise ValueError("Invalid A80 time interval")
    return start, stop


def _profile(series, interval):
    periods = series.findall("{*}Available_Period")
    if (len(periods) != 1 or series.findtext("{*}curveType") != "A03"
            or series.findtext("{*}quantity_Measure_Unit.name") != "MAW"
            or periods[0].findtext("{*}resolution") != "PT1M"
            or _interval(periods[0], "timeInterval") != interval):
        raise ValueError("Expected one contiguous A03 outage interval in MW with minute offsets")
    points = []
    for point in periods[0].findall("{*}Point"):
        position = int(point.findtext("{*}position"))
        mw = float(point.findtext("{*}quantity"))
        if position < 1 or not np.isfinite(mw) or mw < 0:
            raise ValueError("Invalid available capacity or offset")
        start = interval[0] + pd.Timedelta(minutes=position - 1)
        if start >= interval[1] or (points and points[-1][0] >= start):
            raise ValueError("Out-of-range or repeated A80 position")
        points.append((start, mw))
    if not points or points[0][0] != interval[0]:
        raise ValueError("Missing initial capacity")
    return points


def parse_document(raw, query, *, forced=False):
    """Keep A53 planned and A54 forced histories separate."""
    root = ET.fromstring(raw)
    series = root.findall("{*}TimeSeries")
    status = root.findtext("{*}docStatus/{*}value")
    if (root.tag.split("}")[-1] != "Unavailability_MarketDocument"
            or root.findtext("{*}type") != "A80" or root.findtext("{*}mRID") != query["mRID"]
            or len(series) != 1 or status not in (None, "A09")):
        raise ValueError("Different A80 document, status or series count")
    row = series[0]
    asset = row.findtext("{*}production_RegisteredResource.pSRType.powerSystemResources.mRID")
    revision = int(root.findtext("{*}revisionNumber"))
    start, stop = _interval(root, "unavailability_Time_Period.timeInterval")
    lower, upper = [pd.to_datetime(query[k], format="%Y%m%d%H%M", utc=True) for k in ("periodStart", "periodEnd")]
    if (not asset or len(asset) != 16 or revision < 1 or start >= upper or stop <= lower
            or row.findtext("{*}biddingZone_Domain.mRID") != query["BiddingZone_Domain"]
            or row.findtext("{*}businessType") != ("A54" if forced else "A53")):
        raise ValueError("Unexpected A80 geography, interval, asset or business type")
    return {"instance_code": query["mRID"], "version": revision, "asset_code": asset,
            **({"outage_type": "Forced"} if forced else {}),
            "created_utc": _utc(root.findtext("{*}createdDateTime")), "outage_start_utc": start,
            "outage_end_utc": stop, "status": "Cancelled" if status == "A09" else "Active",
            "points": _profile(row, (start, stop)), "xml_sha256": sha256(raw).hexdigest()}


def _response(path, query):
    receipt = json.loads(path.with_suffix(".json").read_bytes())
    raw = path.read_bytes()
    if (receipt["source"] != API_URL or receipt["request"] != query or receipt["http_status"] != 200
            or receipt["forecast_eligible"] is not False or sha256(raw).hexdigest() != receipt["sha256"]):
        raise ValueError("Changed A80 source, file, request or usage")
    retrieved = _utc(receipt["retrieved_utc"])
    if "issue" in receipt:
        root = ET.fromstring(raw)
        reason = root.findtext("{*}Reason/{*}text", "")
        if (receipt["issue"] != "No A80 archive returned" or root.tag.split("}")[-1] != "Acknowledgement_MarketDocument"
                or root.findtext("{*}Reason/{*}code") != "999" or not reason.startswith("No matching data found")
                or query["BiddingZone_Domain"] not in reason or query["periodStart"][:4] + "-01-01" not in reason):
            raise ValueError("Unexpected A80 failure")
        return [], dict(receipt, reason=reason)
    with ZipFile(BytesIO(raw)) as archive:
        members = archive.infolist()
        if (not 0 < len(members) < 200 or len(set(archive.namelist())) != len(members)
                or any(not item.filename.endswith(".xml") or item.file_size > 1_000_000 for item in members)):
            raise ValueError("Empty, duplicate, large or potentially truncated A80 history")
        docs = [parse_document(archive.read(item), query) for item in members]
    if len({r["version"] for r in docs}) != len(docs) or any(r["created_utc"] > retrieved for r in docs):
        raise ValueError("Duplicate or future A80 revision")
    return docs, receipt


def read_batches(root):
    histories, receipts, failed = {}, {}, {}
    total = 0
    for name, batch in BATCHES.items():
        queries = planned(batch)
        folder = Path(root) / name
        if {path.name for path in folder.iterdir()} != {k + ext for k in queries for ext in (".raw", ".json")}:
            raise ValueError("Missing or unexpected A80 archive")
        for key, query in queries.items():
            docs, receipt = _response(folder / (key + ".raw"), query)
            receipts[key] = receipt
            if not docs:
                failed[key] = receipt["reason"]
            for row in docs:
                total += 1
                pair = row["instance_code"], row["version"]
                if histories.setdefault(pair, row) != row:
                    raise ValueError("Different A80 copies of an outage revision")
    return histories, receipts, {"requests": len(receipts), "no_matching_data": failed,
                                 "receipts_sha256": digest(receipts), "documents": total,
                                 "distinct_versions": len(histories), "identical_repeats": total - len(histories),
                                 "documents_sha256": digest(sorted(r["xml_sha256"] for r in histories.values()))}


def check_profile(segments, document):
    """Verify every archived segment against the complete API profile, including month cuts."""
    count = 0
    for r in segments.itertuples(index=False):
        if (r.asset_code != document["asset_code"] or r.outage_type != document.get("outage_type", "Planned")
                or r.status != document["status"] or r.outage_start_utc != document["outage_start_utc"]
                or r.outage_end_utc != document["outage_end_utc"]
                or r.published_at_utc.floor("s") != document["created_utc"]
                or not r.outage_start_utc <= r.segment_start_utc < r.segment_end_utc <= r.outage_end_utc):
            raise ValueError("A80 and monthly file disagree on outage metadata")
        steps = document["points"]
        ends = [timestamp for timestamp, _ in steps[1:]] + [r.outage_end_utc]
        quantities = [mw for (start, mw), stop in zip(steps, ends)
                      if start < r.segment_end_utc and stop > r.segment_start_utc]
        if not quantities or any(abs(mw - r.available_capacity_mw) > 1e-6 for mw in quantities):
            raise ValueError("A80 profile differs from monthly available MW")
        count += 1
    return count
