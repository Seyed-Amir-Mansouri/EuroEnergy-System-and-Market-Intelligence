"""Independently request the exact missing A31 intervals and preserve acknowledgements."""

import argparse
import json
import os
from pathlib import Path
from xml.etree import ElementTree

import pandas as pd

from euroenergy import routing_borders as border
from euroenergy.entsoe_schedule import STEP
from euroenergy.routing_plan import ARCHIVE
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import _capture_zonal_documents


def requests():
    window = "september"
    _, header, tasks = border.configuration(window, "limits")
    original = border.inventory()[window]["limits"]
    queries, parents = {}, {}
    for key, row in original["documents"].items():
        for i, (start, end) in enumerate(row["missing_utc"]):
            if key not in {"A31-BG-to-GR", "A31-GR-to-BG"}:
                raise ValueError("Unplanned gap")
            name = f"{key}-gap-{i+1}"
            parents[name] = key
            queries[name] = {**tasks[key], "periodStart": pd.Timestamp(start).strftime("%Y%m%d%H%M"),
                             "periodEnd": pd.Timestamp(end).strftime("%Y%m%d%H%M")}
    return {**header, "original_receipt_sha256": original["receipt_sha256"],
            "usage": "coverage_check_only"}, queries, parents


def run(root, output, acquire=False, attempt=1):
    header, queries, parents = requests()
    folder = root / ARCHIVE / "september" / f"gaps-{attempt:02}"
    if acquire:
        token = os.environ.get("ENTSOE_API_KEY")
        if not token:
            raise ValueError("Set ENTSOE_API_KEY for focused rechecks")
        folder.mkdir(parents=True, exist_ok=False)
        _capture_zonal_documents(queries.items(), folder, {**header, "files": {}}, token)
    path = folder / "source-receipt.json"
    manifest = json.loads(path.read_bytes())
    if ({k: v for k, v in manifest.items() if k != "files"} != header or set(manifest["files"]) != set(queries)):
        raise ValueError("Unexpected focused request scope")
    records = {}
    report = {**header, "forecast_eligible": False, "attempt": attempt, "receipt_sha256": _sha256(path),
              "requested_direction_hours": 0, "returned_direction_hours": 0, "rechecks": records}
    for key, q in queries.items():
        entry = manifest["files"][key]
        if entry["request"] != q:
            raise ValueError("Different query from the original A31 gap")
        first, end = [pd.to_datetime(q[k], format="%Y%m%d%H%M", utc=True) for k in ("periodStart", "periodEnd")]
        clock = pd.date_range(first, end, freq=STEP, inclusive="left")
        report["requested_direction_hours"] += len(clock)//4
        details = {"missing_utc": [[first.isoformat(), end.isoformat()]], "native_intervals": 0}
        if "issue" not in entry:
            # The stored filename includes the gap suffix. A31 geography is checked against the query.
            _, details = border.series(folder, key, q, entry, clock)
        elif "sha256" in entry:
            xml = folder / (key+".xml")
            if _sha256(xml) != entry["sha256"]:
                raise ValueError("Focused response changed")
            document = ElementTree.fromstring(xml.read_bytes())
            if document.findall("{*}TimeSeries"):
                raise ValueError("Unexpected series in a failed response")
            details["reasons"] = [{"code": r.findtext("{*}code"), "text": r.findtext("{*}text")}
                                  for r in document.findall("{*}Reason")]
        records[key] = {**entry, **details, "areas": parents[key][4:].split("-to-"), "original": parents[key]}
        report["returned_direction_hours"] += details["native_intervals"]
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")
    print(report["requested_direction_hours"], "direction hours requested", report["returned_direction_hours"], "returned")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--attempt", type=int, default=1)
    parser.add_argument("--acquire", action="store_true")
    run(**vars(parser.parse_args()))
