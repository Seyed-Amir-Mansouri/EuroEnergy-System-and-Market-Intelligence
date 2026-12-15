"""Meter observations for the two frozen Nordic windows. No market estimates are inputs."""

import argparse
import json
import os
from pathlib import Path
from xml.etree import ElementTree

import pandas as pd

from euroenergy.entsoe_schedule import API_URL, STEP, _exchange_periods
from euroenergy.nordic_archive import study_clock
from euroenergy.nordic_plan import NORDIC_SHA256, read_nordic_plan
from euroenergy.settlement_replay import great_belt_observations
from euroenergy.sources import _sha256
from euroenergy.svk_meter import read_svk_meters
from euroenergy.zonal_inputs import _capture_zonal_documents, _validation_queries


def requests_for(window):
    plan = read_nordic_plan()
    if window not in plan["windows"]:
        raise ValueError("Require one of the two frozen Nordic windows")
    clock = study_clock(window)
    queries = {}
    for link in plan["validation"]["meter_quarters_utc"]:
        for name, query in _validation_queries(link.split("--"), clock[0], clock[-1] + STEP):
            if query["documentType"] == "A11":
                queries[name] = query
    return queries


def _header(window):
    span = read_nordic_plan()["windows"][window]
    return {
        "schema_version": 1, "source": API_URL, "usage": "validation_only",
        "source_publication_history_verified": False, "terms": "https://www.entsoe.eu/data/transparency-platform/",
        "start_utc": span["start"], "end_exclusive_utc": span["end_exclusive"],
        "plan_sha256": NORDIC_SHA256, "window": window, "unit": "MW",
    }


def acquire(folder, window):
    token = os.environ.get("ENTSOE_API_KEY")
    if not token:
        raise ValueError("Set ENTSOE_API_KEY to request metered flows")
    queries = requests_for(window)
    folder.mkdir(exist_ok=False, parents=True)
    return _capture_zonal_documents(queries.items(), folder, {**_header(window), "files": {}}, token)


def _direction(folder, key, entry, query, clock):
    if (entry.get("request") != query or "issue" in entry or entry["http_status"] != 200
            or entry["native_resolutions"] != ["PT15M"]):
        raise ValueError(f"Unverified A11 response for {key}")
    path = folder / f"{key}.xml"
    raw = path.read_bytes()
    source = ElementTree.fromstring(raw)
    created = pd.Timestamp(source.findtext("{*}createdDateTime"))
    retrieved = pd.Timestamp(entry["retrieved_utc"])
    if (entry["sha256"] != _sha256(path) or not entry["document_id"] or not entry["revision"]
            or source.findtext("{*}mRID") != entry["document_id"]
            or source.findtext("{*}revisionNumber") != entry["revision"]
            or source.findtext("{*}createdDateTime") != entry["created_utc"]
            or created.tzinfo is None or retrieved.tzinfo is None or created > retrieved):
        raise ValueError(f"Changed meter identity, time or source for {key}")
    origin, target = key.removeprefix("A11-").split("-to-")
    parts = []
    for first, last, step, values in _exchange_periods(raw, origin, target, "A11"):
        if step != STEP or first < clock[0] or last > clock[-1] + STEP:
            raise ValueError(f"Unexpected A11 clock for {key}")
        parts.append(pd.Series(values, index=pd.date_range(first, last, freq=step, inclusive="left")))
    result = pd.concat(parts, verify_integrity=True).sort_index().reindex(clock)
    if result.dropna().empty or result.lt(0).any():
        raise ValueError(f"Missing or negative directional readings for {key}")
    return result


def measurements(root, window, *, with_directions=False):
    base = root / "raw/nordic-independent" / window
    folder = base / "a11"
    queries = requests_for(window)
    path = folder / "source-receipt.json"
    receipt = json.loads(path.read_bytes())
    if (any(receipt[k] != v for k, v in _header(window).items())
            or set(receipt["files"]) != set(queries)):
        raise ValueError("Invalid A11 source, time or receipt")
    clock = study_clock(window)
    directions = {k: _direction(folder, k, receipt["files"][k], q, clock) for k, q in queries.items()}
    meters = {}
    links = read_nordic_plan()["validation"]["meter_quarters_utc"]
    for link in links:
        a, b = link.split("--")
        meters[link] = directions[f"A11-{a}-to-{b}"] - directions[f"A11-{b}-to-{a}"]
    svk = read_svk_meters(base / "se-meters", clock)
    hourly, dk = great_belt_observations(base / "energinet", clock)
    if set(svk) != set(links[-3:]):
        raise ValueError("Unexpected Swedish cut definitions")
    evidence = {
        "a11_receipt_sha256": _sha256(path),
        "svk_receipt_sha256": _sha256(base / "se-meters/source-receipt.json"),
        "energinet_sha256": dk, "great_belt_native_hours_per_end": len(hourly),
        "svk_cross_check": {}, "observations": {},
    }
    for link in svk:
        delta = (meters[link]-svk[link]).abs().dropna()
        evidence["svk_cross_check"][link] = {
            "common_quarters": len(delta), "max_delta_mw": float(delta.max()) if len(delta) else None,
            "a11_missing_utc": [t.isoformat() for t in clock[meters[link].isna()]],
        }
        meters[link] = svk[link]
    for link, series in meters.items():
        evidence["observations"][link] = {
            "source": "Svenska kraftnät" if link in svk else "ENTSO-E A11",
            "observed": int(series.count()), "missing_utc": [t.isoformat() for t in clock[series.isna()]],
        }
    result = pd.DataFrame(meters), hourly, evidence
    return (*result, directions) if with_directions else result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--acquire", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    windows = read_nordic_plan()["windows"]
    if args.acquire:
        for name in windows:
            report = acquire(args.root / "raw/nordic-independent" / name / "a11", name)
            print(name, {k: v["issue"] for k, v in report["files"].items() if "issue" in v}, flush=True)
    result = {"schema_version": 1, "plan_sha256": NORDIC_SHA256, "usage": "validation_only", "windows": {}}
    for name in windows:
        panel, hours, data = measurements(args.root, name)
        result["windows"][name] = {**windows[name], **data}
        print(name, panel.count().sum(), "quarterly meter values", hours.count().sum(), "hourly")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(result, indent=2, allow_nan=False, ensure_ascii=False) + "\n")
