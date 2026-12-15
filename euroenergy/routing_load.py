"""Recheck exact holes in Norwegian A65 measurements without altering the input archive."""

import argparse
import json
import os
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy import entsoe_evidence as api
from euroenergy.entsoe_schedule import API_URL, STEP
from euroenergy.routing_plan import GEOGRAPHY, PLAN_DIGEST, read_routing_plan
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import _actual_blocks, _actuals, _capture_zonal_documents
from euroenergy.zonal_retry import inspect


def gaps(raw, zone, clock):
    root = ElementTree.fromstring(raw)
    series = root.findall("{*}TimeSeries")
    if len(series) != 1:
        raise ValueError("Require one measured load series")
    points = _actual_blocks(series[0], clock)
    if not _actuals(raw, zone, "A65", points.index).load.equals(points):
        raise ValueError("Unexpected actual load identity or values")
    return points.reindex(clock)


def requests(root):
    span = read_routing_plan()["windows"]["september"]
    registry = root / "local" / GEOGRAPHY / "september/NO.json"
    folder = root / "raw/nordic-independent/september/no"
    manifest, receipt, retry = inspect(registry, folder)
    if retry or (manifest["start_utc"], manifest["end_exclusive_utc"]) != (span["calibration_start"], span["end_exclusive"]):
        raise ValueError("Incorrect Norwegian study dates or missing documents")
    clock = pd.date_range(span["calibration_start"], span["end_exclusive"], freq=STEP, inclusive="left")
    queries, coverage = {}, {}
    for key, row in manifest["files"].items():
        if not key.startswith("A65-"):
            continue
        zone = key[4:]
        load = gaps((folder / (key+".xml")).read_bytes(), zone, clock)
        missing = api._spans(clock[load.isna()])
        for start, end in missing:
            a, b = [pd.Timestamp(t).strftime("%Y%m%d%H%M") for t in (start, end)]
            queries[f"{key}-{a}"] = {**row["request"], "periodStart": a, "periodEnd": b}
        coverage[zone] = {**row, "missing_utc": missing, "observed_quarters": int(load.count()),
                          "calibration_missing": int(load.iloc[:672].isna().sum()),
                          "scored_missing": int(load.iloc[672:].isna().sum()),
                          "normalized_mw_sha256": api._values_digest(load.dropna())}
    return queries, {"schema_version": 1, "plan_sha256": PLAN_DIGEST, "source": API_URL, "terms": manifest["terms"],
                     "original_receipt_sha256": receipt, "usage": "coverage_check_only", "forecast_eligible": False,
                     "window": span, "product": "A65", "native_minutes": 15, "unit": "MW",
                     "source_publication_history_verified": False, "coverage": coverage}


def run(root, output, acquire=False):
    queries, header = requests(root)
    folder = root / "raw/nordic-independent/september/no-gaps-01"
    if acquire:
        token = os.environ.get("ENTSOE_API_KEY")
        if not token:
            raise ValueError("Set ENTSOE_API_KEY for focused load queries")
        folder.mkdir(exist_ok=False, parents=True)
        _capture_zonal_documents(queries.items(), folder, {**header, "files": {}}, token)
    path = folder / "source-receipt.json"
    receipt = json.loads(path.read_bytes())
    if ({k: v for k, v in receipt.items() if k != "files"} != header or set(receipt["files"]) != set(queries)):
        raise ValueError("Unmatched September load checks")
    records, count = {}, 0
    for name, query in queries.items():
        row = receipt["files"][name]
        file = folder / (name+".xml")
        if (row["request"] != query or ("sha256" in row and _sha256(file) != row["sha256"])
                or api._utc(row["requested_utc"]) > api._utc(row["retrieved_utc"])
                or row.get("created_utc") and api._utc(row["created_utc"]) > api._utc(row["retrieved_utc"])):
            raise ValueError("Changed A65 recheck")
        first, end = [pd.to_datetime(query[k], format="%Y%m%d%H%M", utc=True) for k in ("periodStart", "periodEnd")]
        details = {"start_utc": first.isoformat(), "end_exclusive_utc": end.isoformat(), "returned_quarters": 0}
        if "issue" not in row:
            raw = api._checked_xml(folder, name, query, row)
            times = pd.date_range(first, end, freq=STEP, inclusive="left")
            series = _actuals(raw, name.split("-")[1], "A65", times).load
            if not np.isfinite(series).all():
                raise ValueError("Nonfinite rechecked load")
            count += len(series)
            details.update(returned_quarters=len(series), normalized_mw_sha256=api._values_digest(series))
        elif "sha256" in row:
            document = ElementTree.fromstring(file.read_bytes())
            if (document.findall("{*}TimeSeries") or row["http_status"] != 200
                    or [r.findtext("{*}code") for r in document.findall("{*}Reason")] != row["reasons"]):
                raise ValueError("Unexpected series in a failed response")
            details["reasons"] = [{"code": r.findtext("{*}code"), "text": r.findtext("{*}text")}
                                  for r in document.findall("{*}Reason")]
        records[name] = {**row, **details}
    report = {**header, "receipt_sha256": _sha256(path), "rechecks": records, "recovered_quarters": count}
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")
    print(len(queries), "load rechecks", count, "quarters returned")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--acquire", action="store_true")
    run(**vars(parser.parse_args()))
