"""Preserve and check Svenska kraftnät's measured cross-zone physical power flows."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from euroenergy.zonal_inputs import STEP

SOURCE = "https://data.svk.se/api/3/action/datastore_search"
RESOURCE = "4aa94b88-9f42-4f0a-a6a8-8e47aadc782a"
AREAS = ["SE1", "SE2", "SE3", "SE4"]


def _batches(timeline):
    for i in range(0, len(timeline), 48):
        part = timeline[i:i + 48]
        filters = {"start_time_utc": part.strftime("%Y-%m-%dT%H:%M:%S").tolist(),
                   "from_bidding_zone": AREAS, "to_bidding_zone": AREAS}
        yield part, {"resource_id": RESOURCE, "filters": json.dumps(filters, separators=(",", ":")), "limit": 500}


def acquire_svk_meters(start, end, output):
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    if (any(t.tzinfo is None or t.utcoffset().total_seconds() or t != t.floor("15min") for t in (start, end))
            or end <= start):
        raise ValueError("Choose a nonempty half-open quarter-hour UTC window")
    timeline = pd.date_range(start, end, freq=STEP, inclusive="left")
    root = Path(output)
    root.mkdir(exist_ok=False, parents=True)
    receipt = {
        "schema_version": 1, "source": SOURCE, "publisher": "Svenska kraftnät", "license": "CC-BY-4.0",
        "catalog": "https://data.svk.se/dataset/net_cross_border_physical_flows",
        "usage": "validation_only", "unit": "MW", "native_minutes": 15, "revision_history_verified": False,
        "start_utc": start.isoformat(), "end_exclusive_utc": end.isoformat(), "files": {},
    }
    with requests.Session() as session:
        for period, params in _batches(timeline):
            name = period[0].strftime("%Y%m%dT%H%MZ.json")
            item = {"request": params}
            receipt["files"][name] = item
            try:
                response = session.get(SOURCE, params=params, timeout=(6, 30))
                item["status"] = response.status_code
                if response.status_code != 200:
                    item["issue"] = f"HTTP {response.status_code}"
                else:
                    raw = response.content
                    item["sha256"] = hashlib.sha256(raw).hexdigest()
                    (root / name).write_bytes(raw)
            except requests.RequestException as error:
                item["issue"] = type(error).__name__
            item["retrieved_utc"] = datetime.now(timezone.utc).isoformat()
            (root / "source-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def _records(raw, period):
    payload = json.loads(raw)
    result = payload["result"]
    records = result["records"]
    if (not payload["success"] or result["resource_id"] != RESOURCE or len(records) != result["total"]
            or not records):
        raise ValueError("Missing or truncated Swedish meter archive")
    frame = pd.DataFrame(records)
    utc = pd.to_datetime(frame.start_time_utc, utc=True)
    local = utc.dt.tz_convert("Europe/Stockholm").dt.tz_localize(None)
    a, b = frame.from_bidding_zone, frame.to_bidding_zone
    if (not utc.isin(period).all() or not pd.to_datetime(frame.start_time_sweden).equals(local)
            or not a.isin(AREAS).all() or not b.isin(AREAS).all() or a.eq(b).any()
            or not frame.power_unit.eq("MW").all() or not np.isfinite(frame.power).all() or frame.power.lt(0).any()):
        raise ValueError("Invalid Swedish time, area, power or unit")
    border = a.where(a < b, b) + "--" + b.where(a < b, a)
    return pd.DataFrame({"utc_start": utc, "border": border, "mw": frame.power.where(a < b, -frame.power)})


def read_svk_meters(folder, timeline):
    root = Path(folder)
    receipt = json.loads((root / "source-receipt.json").read_bytes())
    if (receipt["source"] != SOURCE or receipt["schema_version"] != 1 or receipt["usage"] != "validation_only"
            or receipt["unit"] != "MW" or receipt["native_minutes"] != 15 or timeline.empty
            or not timeline.equals(pd.date_range(receipt["start_utc"], receipt["end_exclusive_utc"],
                                                 freq=STEP, inclusive="left"))):
        raise ValueError("Mismatched Swedish validation receipt")
    frames = []
    for period, params in _batches(timeline):
        name = period[0].strftime("%Y%m%dT%H%MZ.json")
        entry = receipt["files"][name]
        if (entry["request"] != params or entry["status"] != 200 or "issue" in entry
                or pd.Timestamp(entry["retrieved_utc"]).tzinfo is None):
            raise ValueError(f"Unverified Swedish meter request for {name}")
        raw = (root / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            raise ValueError(f"Swedish meter checksum mismatch for {name}")
        frames.append(_records(raw, period))
    wide = pd.concat(frames).pivot(index="utc_start", columns="border", values="mw")
    return wide.reindex(timeline)


def meter_series(folder, origin, destination, timeline):
    wide = read_svk_meters(folder, timeline)
    name = "--".join(sorted((origin, destination)))
    if name not in wide or not wide[name].notna().any():
        raise ValueError(f"No metered quarters on {name}. Omitted values cannot be treated as zero")
    return wide[name] if origin < destination else -wide[name]
