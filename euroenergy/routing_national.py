"""Audit national load coverage before interpolation and compare June gaps with native ENTSO-E records."""

import argparse
import json
import os
from pathlib import Path
from xml.etree import ElementTree

import pandas as pd

from euroenergy import entsoe_evidence as api
from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.entsoe_schedule import API_URL, STEP
from euroenergy.history import _interpolate_load, _series_frame
from euroenergy.independent_panel import _block
from euroenergy.national_checks import common_intervals
from euroenergy.national_load_checks import actual
from euroenergy.replay_archive import verify_replay_sources
from euroenergy.routing_plan import ARCHIVE, PLAN_DIGEST, read_routing_plan
from euroenergy.sources import _sha256, market_folder
from euroenergy.zonal_inputs import _capture_zonal_documents


def configuration():
    span = read_routing_plan()["windows"]["june"]
    first, end = [span[k] for k in ("calibration_start", "end_exclusive")]
    start, stop = pd.Timestamp(first), pd.Timestamp(end)
    requests = {}
    for area in ("BA", "MD", "DK1", "DK2"):
        code = BIDDING_ZONE_EIC[area]
        check_zone_delivery_window(code, start, stop)
        for kind in (("A65", "A75") if area == "MD" else ("A65",)):
            domain = "outBiddingZone_Domain" if kind == "A65" else "in_Domain"
            requests[kind+"-"+area] = {"documentType": kind, "processType": "A16", domain: code,
                                       "periodStart": start.strftime("%Y%m%d%H%M"),
                                       "periodEnd": stop.strftime("%Y%m%d%H%M")}
    return requests, {"schema_version": 1, "plan_sha256": PLAN_DIGEST, "source": API_URL,
                      "usage": "coverage_check_only", "terms": "https://www.entsoe.eu/data/transparency-platform/",
                      "source_publication_history_verified": False, "start_utc": first, "end_exclusive_utc": end,
                      "unit": "MW"}


def production(raw, code, hours):
    doc = ElementTree.fromstring(raw)
    if doc.findtext("{*}type") != "A75" or doc.findtext("{*}process.processType") != "A16":
        raise ValueError("Expected A75 actual generation")
    results = {}
    for series in doc.findall("{*}TimeSeries"):
        field = series.findtext("{*}MktPSRType/{*}psrType")
        if (not field or field in results or series.findtext("{*}businessType") != "A01"
                or series.findtext("{*}inBiddingZone_Domain.mRID") != code
                or series.findtext("{*}outBiddingZone_Domain.mRID") is not None
                or series.findtext("{*}quantity_Measure_Unit.name") != "MAW"):
            raise ValueError("Invalid technology, area or unit for the generation coverage check")
        values = pd.concat([_block(p, series.findtext("{*}curveType"), "quantity", minutes=60)
                            for p in series.findall("{*}Period")], verify_integrity=True).sort_index()
        if not values.index.isin(hours).all():
            raise ValueError("A75 timestamp outside the study window")
        results[field] = values.reindex(hours)
    if set(results) != {"B01", "B04", "B05", "B06", "B11", "B16", "B19"}:
        raise ValueError("Changed Moldovan generation coverage")
    return results


def official(root, clock, loads, acquire):
    queries, meta = configuration()
    folder = root / ARCHIVE / "june/national-01"
    if acquire:
        key = os.environ.get("ENTSOE_API_KEY")
        if not key:
            raise ValueError("Set ENTSOE_API_KEY for national checks")
        folder.mkdir(parents=True, exist_ok=False)
        _capture_zonal_documents(queries.items(), folder, {**meta, "files": {}}, key)
    path = folder / "source-receipt.json"
    manifest = json.loads(path.read_bytes())
    if ({k: v for k, v in manifest.items() if k != "files"} != meta or set(manifest["files"]) != set(queries)
            or clock[0] != api._utc(meta["start_utc"]) or clock[-1]+STEP != api._utc(meta["end_exclusive_utc"])):
        raise ValueError("Invalid June source scope or clock")
    report = {**meta, "receipt_sha256": _sha256(path), "documents": {}, "comparison": {}}
    actuals = {}
    for name, query in queries.items():
        row = manifest["files"][name]
        raw = api._checked_xml(folder, name, query, row)
        if (row["native_resolutions"] != ["PT60M"] or api._utc(row["created_utc"]) > api._utc(row["retrieved_utc"])
                or api._utc(row["requested_utc"]) > api._utc(row["retrieved_utc"])):
            raise ValueError("Wrong official cadence or timestamps")
        if query["documentType"] == "A65":
            series = actual(raw, query["outBiddingZone_Domain"], clock, 60)
            actuals[name[4:]] = series
            parts = {"load": series.iloc[::4]}
        else:
            parts = production(raw, query["in_Domain"], clock[::4])
        details = {}
        for label, hourly in parts.items():
            missing = clock[hourly.isna().to_numpy().repeat(4)]
            details[label] = {"hours": int(hourly.count()), "missing_utc": api._spans(missing),
                              "mw_sha256": api._values_digest(hourly.dropna())}
        report["documents"][name] = {**row, "coverage": details}
    national = {"BA": actuals["BA"], "MD": actuals["MD"], "DK": actuals["DK1"]+actuals["DK2"]}
    for country, values in national.items():
        reference = loads[country]
        diff = common_intervals(values, reference, 60)
        report["comparison"][country] = {"common_native_hours": len(diff), "mae_mw": float(diff.abs().mean()),
                                         "same_gaps": values.isna().equals(reference.isna()),
                                         "official_only_quarters": int((values.notna() & reference.isna()).sum())}
    return report


def coverage(root, span):
    first, end = span["calibration_start"], span["end_exclusive"]
    inventory = verify_replay_sources(root, first, end, separate_prices=True)
    folder = market_folder(root, first, end)
    clock = pd.date_range(first, end, freq=STEP, inclusive="left")
    report = {"window": span, "manifest_sha256": inventory["manifest_sha256"], "status": inventory["status_counts"],
              "unavailable": [row for row in inventory["sources"] if row["status"] == "unavailable"],
              "unit": "MW", "public_power_load_gaps": {}, "power_files_with_load": 0}
    loads = {}
    for file in sorted((folder / "public_power").glob("*.json")):
        record = json.loads(file.read_bytes())
        frame, cadence = _series_frame(record, {r["name"]: r["data"] for r in record["production_types"]}, clock)
        if "Load" not in frame:
            continue
        load = loads[file.stem] = frame.Load
        report["power_files_with_load"] += 1
        if not load.isna().any():
            continue
        filled = _interpolate_load(load)
        report["public_power_load_gaps"][file.stem] = {
            "sha256": _sha256(file), "native_minutes": cadence, "missing_utc": api._spans(clock[load.isna()]),
            "missing_calibration_quarters": int(load.iloc[:672].isna().sum()),
            "missing_replay_quarters": int(load.iloc[672:].isna().sum()),
            "interpolable_quarters": int((load.isna() & filled.notna()).sum()),
            "remaining_missing_utc": api._spans(clock[filled.isna()])}
    return clock, loads, report


def run(root, output, acquire=False):
    results = {}
    for name, span in read_routing_plan()["windows"].items():
        clock, loads, report = coverage(root, span)
        if name == "june":
            report["entsoe"] = official(root, clock, loads, acquire)
        results[name] = report
        print(name, list(report["public_power_load_gaps"]), report["status"], flush=True)
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump({"schema_version": 1, "plan_sha256": PLAN_DIGEST, "forecast_eligible": False,
                   "usage": "coverage_check_only", "windows": results}, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--acquire", action="store_true")
    run(**vars(parser.parse_args()))
