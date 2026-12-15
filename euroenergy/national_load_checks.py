"""Cross-check gaps in archived national demand against actual ENTSO-E loads, without substitution."""

import argparse
import json
import os
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy import entsoe_evidence as api
from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.entsoe_schedule import API_URL, STEP
from euroenergy.independent_panel import _block
from euroenergy.national_checks import common_intervals
from euroenergy.national_periods import clock, periods
from euroenergy.sources import _sha256, market_folder
from euroenergy.zonal_inputs import _capture_zonal_documents


ROOT = Path("raw/entsoe/national-load-checks-2026")
# EirGrid's control area is a distinct lookup. Never add it as a new bidding zone.
EIRGRID = "10YIE-1001A00010"
NEW = {"march": ("GR", "MD", "RS", "SK"), "july": ("BA", "MD"), "august": ("EE",),
       "october": ("ES", "IE", "IE(SEM)", "ME")}
EXISTING = {"october": ("raw/entsoe/october-national-load-2026/capture-01", ("BG", "DK1", "DK2")),
            "november": ("raw/nordic-independent/november/dk-entsoe", ("DK1", "DK2"))}


def query(window, area):
    times = clock(window)
    start, stop = times[0], times[-1]+STEP
    if area == "IE":
        code = EIRGRID
    else:
        code = BIDDING_ZONE_EIC[area]
        check_zone_delivery_window(code, start, stop)
    return {"documentType": "A65", "processType": "A16", "outBiddingZone_Domain": code,
            "periodStart": start.strftime("%Y%m%d%H%M"), "periodEnd": stop.strftime("%Y%m%d%H%M")}


def header():
    return {"schema_version": 1, "source": API_URL, "usage": "validation_only",
            "source_publication_history_verified": False, "terms": "https://www.entsoe.eu/data/transparency-platform/",
            "product": "A65/A16", "unit": "MW", "study": "national_load_gaps_2026"}


def requests():
    return {f"{window}-A65-{area}": query(window, area) for window, areas in NEW.items() for area in areas}


def acquire(output):
    key = os.environ.get("ENTSOE_API_KEY")
    if not key:
        raise ValueError("Set ENTSOE_API_KEY for the load checks")
    output.mkdir(parents=True, exist_ok=False)
    report = _capture_zonal_documents(requests().items(), output, {**header(), "files": {}}, key)
    for name, row in report["files"].items():
        print(name, row.get("http_status"), row.get("issue"), row.get("native_resolutions"))


RECEIPTS = {
    "new": "a1239e78cc4fbd834f9ecf2be81878438fa564028c10f5bffa61f21d49085b98",
    "october": "65af987bec1552fe70acbbd4794bcaa875c444032020ee4eefde2982782417ac",
    "november": "5c91ded7adcc4b976061189c8956b0a01146ce7133d4c9a8afe8964358b604de",
}


def actual(raw, code, full, minutes):
    """Expand within each published interval. An absent period remains absent."""
    root = ElementTree.fromstring(raw)
    if root.findtext("{*}type") != "A65" or root.findtext("{*}process.processType") != "A16":
        raise ValueError("Expected A65 actual demand")
    parts = []
    for series in root.findall("{*}TimeSeries"):
        if (series.findtext("{*}businessType") != "A04"
                or series.findtext("{*}outBiddingZone_Domain.mRID") != code
                or series.findtext("{*}inBiddingZone_Domain.mRID") is not None
                or series.findtext("{*}quantity_Measure_Unit.name") != "MAW"):
            raise ValueError("Invalid A65 area, type or unit")
        parts.extend(_block(p, series.findtext("{*}curveType"), "quantity", minutes=minutes)
                     for p in series.findall("{*}Period"))
    native = pd.concat(parts, verify_integrity=True).sort_index()
    cadence = minutes // 15
    if not native.index.isin(full[::cadence]).all() or len(full) % cadence:
        raise ValueError("Out-of-window native load block")
    return pd.Series(np.repeat(native.reindex(full[::cadence]).to_numpy(), cadence), index=full)


def documents(data):
    all_series, info, failed = {}, {}, {}
    batches = {"new": (ROOT / "capture-01", [(w, a) for w, areas in NEW.items() for a in areas])}
    batches.update({w: (folder, [(w, a) for a in areas]) for w, (folder, areas) in EXISTING.items()})
    for key, (location, targets) in batches.items():
        folder = data / location
        path = folder / "source-receipt.json"
        if _sha256(path) != RECEIPTS[key]:
            raise ValueError(f"{key} load receipt changed")
        meta = json.loads(path.read_bytes())
        if (meta["source"] != API_URL or key == "new" and
                (set(meta["files"]) != set(requests()) or any(meta[k] != v for k, v in header().items()))):
            raise ValueError("Unexpected source or demand queries")
        for window, area in targets:
            name = f"A65-{area}"
            if key == "new":
                name = window + "-" + name
            entry, q = meta["files"][name], query(window, area)
            if "issue" in entry:
                path = folder / (name+".xml")
                reason = ElementTree.fromstring(path.read_bytes()).find("{*}Reason")
                if (area != "IE(SEM)" or entry["request"] != q or _sha256(path) != entry["sha256"]
                        or reason.findtext("{*}code") != "999"):
                    raise ValueError("Unexpected response for a required A65 area")
                failed[name] = {**entry, "reason_text": reason.findtext("{*}text")}
                continue
            raw = api._checked_xml(folder, name, q, entry)
            if (not api._utc(entry["created_utc"]) <= api._utc(entry["retrieved_utc"])
                    or "requested_utc" not in entry and key != "november"
                    or "requested_utc" in entry and api._utc(entry["requested_utc"]) > api._utc(entry["retrieved_utc"])
                    or len(entry["native_resolutions"]) != 1):
                raise ValueError("Inconsistent A65 document time or cadence")
            full = clock(window)
            minutes = {"PT15M": 15, "PT30M": 30, "PT60M": 60}[entry["native_resolutions"][0]]
            values = actual(raw, q["outBiddingZone_Domain"], full, minutes)
            all_series[window, area] = values, minutes
            info[f"{window}/{area}"] = {
                **entry, "receipt_sha256": RECEIPTS[key], "usage": "validation_only",
                "geography": "EirGrid control area" if area == "IE" else "bidding zone",
                "native_minutes": minutes, "native_intervals": int(values.count())*15//minutes,
                "missing_utc": api._spans(full[values.isna()]), "quarter_values_sha256": api._values_digest(values.dropna())}
    return all_series, info, failed


EIR_RECEIPT = "fddf7fb375fb387ad3be60a996346758f2e849a5a8cfefdff5130ca41183316b"


def acquire_eirgrid(folder):
    """Keep annual workbook revisions in separate directories. Do not refresh a pinned archive."""
    from datetime import datetime, timezone
    from io import BytesIO
    from zipfile import ZipFile

    import hashlib
    import requests as http

    folder.mkdir(exist_ok=False, parents=True)
    source = "https://www.eirgrid.ie/grid/system-and-renewable-data-reports"
    url = "https://cms.eirgrid.ie/sites/default/files/publications/System-Data-Qtr-Hourly-2026-V11.xlsx"
    start = datetime.now(timezone.utc).isoformat()
    response = http.get(url, timeout=(8, 90))
    received = datetime.now(timezone.utc).isoformat()
    response.raise_for_status()
    body = response.content
    with ZipFile(BytesIO(body)) as archive:
        if archive.testzip() is not None or "xl/workbook.xml" not in archive.namelist():
            raise ValueError("Invalid EirGrid workbook")
    receipt = {"schema_version": 1, "source": source, "url": url, "requested_utc": start, "retrieved_utc": received,
               "http_status": response.status_code, "resolved_url": response.url,
               "last_modified": response.headers.get("Last-Modified"), "bytes": len(body),
               "sha256": hashlib.sha256(body).hexdigest(), "terms": "review_provider_terms", "usage": "validation_only"}
    (folder / "system.xlsx").write_bytes(body)
    (folder / "source-receipt.json").write_text(json.dumps(receipt, indent=2)+"\n", encoding="utf-8")
    print(receipt["sha256"])


def ireland(rows, full):
    """Use the per-row offset and check it against Dublin local time through the clock change."""
    values = {}
    for local, offset, mw in rows:
        local = pd.Timestamp(local)
        if (pd.isna(local) or local.tzinfo is not None or offset not in (0, 1)
                or local.floor("15min") != local):
            raise ValueError("Invalid EirGrid local clock")
        t = local.tz_localize("UTC") - pd.Timedelta(hours=offset)
        if (t.tz_convert("Europe/Dublin").tz_localize(None) != local or t in values
                or mw is None or not np.isfinite(mw) or mw < 0):
            raise ValueError("Duplicate or incompatible EirGrid clock or demand")
        values[t] = float(mw)
    result = pd.Series(values, dtype=float)
    if not result.index.equals(full):
        raise ValueError("EirGrid demand has missing or misordered quarters")
    return result


def workbook(data):
    from openpyxl import load_workbook

    folder = data / "raw/eirgrid/system-load-2026/v11"
    path = folder / "source-receipt.json"
    receipt = json.loads(path.read_bytes())
    if _sha256(path) != EIR_RECEIPT or receipt["sha256"] != _sha256(folder / "system.xlsx"):
        raise ValueError("Different EirGrid archive")
    full = clock("october")
    book = load_workbook(folder / "system.xlsx", read_only=True, data_only=True)
    try:
        sheet = book["System Data"]
        columns = next(sheet.values)
        if (columns[0], columns[1], columns[13]) != ("DateTime", "GMT Offset", "IE Demand"):
            raise ValueError("Need the Republic of Ireland demand column and GMT offset")
        # A continuous UTC year beginning 1 January. Check every selected timestamp below.
        start = 2 + (full[0]-pd.Timestamp("2026-01-01T00:00Z"))//STEP
        rows = sheet.iter_rows(min_row=start, max_row=start+len(full)-1, max_col=14, values_only=True)
        values = ireland(((r[0], r[1], r[13]) for r in rows), full)
    finally:
        book.close()
    return values, {**receipt, "receipt_sha256": EIR_RECEIPT, "column": "IE Demand", "native_minutes": 15,
                    "normalized_values_sha256": api._values_digest(values), "native_intervals": len(values)}


def national(data, window, area, benchmark):
    from euroenergy.history import _series_frame

    span = periods()[window]
    folder = market_folder(data, span["calibration_start"], span["end_exclusive"])
    manifest = folder / "sources.json"
    file = folder / "public_power" / (area + ".json")
    if _sha256(manifest) != benchmark["manifest_sha256"]:
        raise ValueError("National manifest differs from the preceding inventory")
    entry, = [v for v in json.loads(manifest.read_bytes())
              if v["path"].replace("\\", "/").endswith("/public_power/"+file.name)]
    if entry["sha256"] != _sha256(file):
        raise ValueError("National observations changed")
    raw = json.loads(file.read_bytes())
    load, = [v["data"] for v in raw["production_types"] if v["name"] == "Load"]
    frame, minutes = _series_frame(raw, {"Load": load}, clock(window))
    gaps = benchmark["national"]["load_gaps_before_substitution"][area]
    if api._spans(frame.index[frame.Load.isna()]) != gaps["missing_utc"]:
        raise ValueError("Different national demand gaps")
    return frame.Load, minutes, entry["sha256"]


def compare(original, alternative, minutes):
    delta = common_intervals(original, alternative, minutes)
    if delta.empty:
        raise ValueError("No matching complete native intervals")
    candidate = original.isna() & alternative.notna()
    shared = original.isna() & alternative.isna()
    remaining = original.notna() & alternative.isna()
    return {
        "common_minutes": minutes, "common_intervals": len(delta),
        "mae_mw": round(float(delta.abs().mean()), 6),
        "max_abs_mw": round(float(delta.abs().max()), 6),
        "original_minus_alternative_mw": round(float(delta.mean()), 6),
        "shared_gap_quarters": int(shared.sum()), "shared_gaps_utc": api._spans(shared.index[shared]),
        "missing_from_alternative_only": int(remaining.sum()),
        "additional_calibration_quarters": int(candidate.iloc[:672].sum()),
        "additional_evaluation_quarters": int(candidate.iloc[672:].sum()),
        "additional_utc": api._spans(candidate.index[candidate]),
    }


def within_interval(coarse, fine, minutes):
    """Test fixed sampling conventions on the same complete intervals. Never select a replacement."""
    if minutes not in (30, 60):
        raise ValueError("Expected a half hour or hour")
    mean = common_intervals(coarse, fine, minutes)
    if mean.empty:
        raise ValueError("No complete overlap for sampling check")
    count = minutes // 15
    groups = coarse.to_numpy().reshape(-1, count)
    if not np.allclose(groups, groups[:, :1], rtol=0, atol=1e-8, equal_nan=True):
        raise ValueError("Coarse load changed within a native interval")
    samples = fine.to_numpy().reshape(-1, count)[coarse.index[::count].isin(mean.index)]
    delta = coarse.loc[mean.index].to_numpy()[:, None] - samples
    return {"common_intervals": len(mean), "coarse_minutes": minutes,
            "mean_mae_mw": round(float(mean.abs().mean()), 6),
            "quarter_mae_mw_in_order": np.abs(delta).mean(axis=0).round(6).tolist(),
            "max_abs_mw_in_order": np.abs(delta).max(axis=0).round(6).tolist()}


def audit(data):
    from euroenergy.nordic_evidence import BENCHMARKS

    baseline = json.loads((BENCHMARKS / "source-inventory-national-2026.json").read_bytes())
    series, metadata, failed = documents(data)
    ie, receipt = workbook(data)
    results = {}
    sampling = {}
    for window, previous in baseline["extension"]["windows"].items():
        for area in previous["national"]["load_gaps_before_substitution"]:
            reported, step, source = national(data, window, area, previous)
            codes = ("DK1", "DK2") if area == "DK" else (area,)
            pieces = [series[window, code] for code in codes]
            values = sum(v for v, m in pieces)
            native = max(m for v, m in pieces)
            results[f"{window}/{area}"] = {
                "national_source_sha256": source, "national_native_minutes": step,
                "load_documents": [f"{window}/{code}" for code in codes],
                "national_vs_A65": compare(reported, values, max(step, native))}
            if area == "IE":
                results[f"{window}/{area}"].update(
                    national_vs_eirgrid=compare(reported, ie, step),
                    A65_vs_eirgrid=compare(values, ie, native))
                sampling["A65_vs_eirgrid"] = within_interval(values, ie, native)
            if area == "GR":
                sampling["national_GR_vs_A65"] = within_interval(reported, values, step)
    return {"schema_version": 1, "national_inventory_sha256": baseline["records_sha256"],
            **header(), "forecast_eligible": False, "applied_substitutions": 0, "windows": periods(),
            "documents": metadata, "unavailable": failed, "eirgrid": receipt,
            "comparisons": results, "within_interval_checks": sampling}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--acquire", type=Path)
    mode.add_argument("--acquire-eirgrid", type=Path)
    mode.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.acquire:
        acquire(args.acquire)
    elif args.acquire_eirgrid:
        acquire_eirgrid(args.acquire_eirgrid)
    else:
        report = audit(args.data)
        args.output.parent.mkdir(exist_ok=True, parents=True)
        with args.output.open("x", encoding="utf-8", newline="\n") as out:
            json.dump(report, out, indent=2, allow_nan=False)
            out.write("\n")
        print(len(report["documents"]), "actual-load captures", len(report["comparisons"]), "national checks")
