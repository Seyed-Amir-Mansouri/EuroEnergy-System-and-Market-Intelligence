"""Audit missing October Energy-Charts load against actual ENTSO-E bidding-zone loads."""

import argparse
import json
import os
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.entsoe_schedule import API_URL
from euroenergy.history import _interpolate_load, _series_frame
from euroenergy.independent_panel import _block
from euroenergy.nordic_plan import NORDIC_SHA256, read_nordic_plan
from euroenergy.settlement_replay import _danish_frame
from euroenergy.sources import _sha256, market_folder
from euroenergy.zonal_inputs import _capture_zonal_documents


ARCHIVE = Path("raw/entsoe/october-national-load-2026/capture-01")
ZONES = {"BG": ("BG",), "DK": ("DK1", "DK2")}
RECEIPTS = {
    "capture-01": "65af987bec1552fe70acbbd4794bcaa875c444032020ee4eefde2982782417ac",
    "focused-01": "08d72efcb9a1652810bc8926411965846e4e7fb0fa2d80f0ea002d263ea92f80",
}


def _requests(*, focused=False):
    span = read_nordic_plan()["windows"]["october"]
    first, end = pd.Timestamp(span["calibration_start"]), pd.Timestamp(span["end_exclusive"])
    if focused:
        first, end = pd.Timestamp("2026-10-24T00:00Z"), pd.Timestamp("2026-10-26T00:00Z")
    result = {}
    for zones in ZONES.values():
        for zone in zones:
            code = BIDDING_ZONE_EIC[zone]
            check_zone_delivery_window(code, first, end)
            result[f"A65-{zone}"] = {
                "documentType": "A65", "processType": "A16", "outBiddingZone_Domain": code,
                "periodStart": first.strftime("%Y%m%d%H%M"), "periodEnd": end.strftime("%Y%m%d%H%M"),
            }
    return result


def acquire(folder, *, focused=False):
    token = os.environ.get("ENTSOE_API_KEY")
    if not token:
        raise ValueError("Set ENTSOE_API_KEY for the load requests")
    queries = _requests(focused=focused)
    folder.mkdir(exist_ok=False, parents=True)
    report = {"schema_version": 1, "plan_sha256": NORDIC_SHA256, "source": API_URL,
              "usage": "historical_reconstruction", "source_publication_history_verified": False,
              "terms": "https://www.entsoe.eu/data/transparency-platform/", "files": {}}
    return _capture_zonal_documents(queries.items(), folder, report, token)


def _hourly(raw, zone, hours):
    source = ElementTree.fromstring(raw)
    if source.findtext("{*}type") != "A65" or source.findtext("{*}process.processType") != "A16":
        raise ValueError("Expected A65 actual load")
    parts = []
    for series in source.findall("{*}TimeSeries"):
        if (series.findtext("{*}businessType") != "A04"
                or series.findtext("{*}outBiddingZone_Domain.mRID") != BIDDING_ZONE_EIC[zone]
                or series.findtext("{*}inBiddingZone_Domain.mRID") is not None
                or series.findtext("{*}quantity_Measure_Unit.name") != "MAW"):
            raise ValueError("Unexpected ENTSO-E load identity or unit")
        for period in series.findall("{*}Period"):
            parts.append(_block(period, series.findtext("{*}curveType"), "quantity", minutes=60))
    values = pd.concat(parts, verify_integrity=True).sort_index()
    if not values.index.isin(hours).all():
        raise ValueError("Unrequested load clock")
    # Reindex leaves missing hours absent. Never extend the last A03 value across periods.
    return values.reindex(hours)


def _load_capture(path, hours, *, focused):
    digest = _sha256(path / "source-receipt.json")
    if digest != RECEIPTS[path.name]:
        raise ValueError("Different October load receipt")
    report = json.loads((path / "source-receipt.json").read_bytes())
    queries = _requests(focused=focused)
    if (report["source"] != API_URL or report["plan_sha256"] != NORDIC_SHA256
            or set(report["files"]) != set(queries)):
        raise ValueError("Wrong load acquisition")
    result = {}
    for key, query in queries.items():
        meta = report["files"][key]
        xml = path / f"{key}.xml"
        if (meta["http_status"] != 200 or meta["request"] != query or "issue" in meta
                or meta["native_resolutions"] != ["PT60M"] or meta["sha256"] != _sha256(xml)
                or pd.Timestamp(meta["retrieved_utc"]) < pd.Timestamp(meta["created_utc"])):
            raise ValueError(f"Unverified October source {key}")
        zone = key.removeprefix("A65-")
        result[zone] = _hourly(xml.read_bytes(), zone, hours)
    return pd.DataFrame(result)


def audit(root):
    span = read_nordic_plan()["windows"]["october"]
    timeline = pd.date_range(span["calibration_start"], span["end_exclusive"], freq="15min", inclusive="left")
    path = root / ARCHIVE
    hours = timeline[::4]
    original = _load_capture(path, hours, focused=False)
    repeated = _load_capture(path.with_name("focused-01"), hours[-48:], focused=True)
    if not original.loc[repeated.index].equals(repeated):
        raise ValueError("Different values or coverage in the shorter A65 query")
    archive = market_folder(root, span["calibration_start"], span["end_exclusive"])
    report = {
        "source": API_URL, "product": "A65/A16", "unit": "MW", "native_minutes": 60,
        "receipts": RECEIPTS, "repeat_start": repeated.index[0].isoformat(),
        "repeat_end_exclusive": span["end_exclusive"], "same_values_and_gaps": True,
        "missing_hours_utc": {z: [t.isoformat() for t in hours[original[z].isna()]] for z in original},
        "countries": {},
    }
    for country, zones in ZONES.items():
        file = archive / "public_power" / f"{country}.json"
        item = json.loads(file.read_bytes())
        load, minutes = _series_frame(item, {r["name"]: r["data"] for r in item["production_types"]
                                             if r["name"] == "Load"}, timeline)
        summed = original[list(zones)].sum(axis=1, min_count=len(zones))
        aligned = summed.reindex(timeline.floor("h")).set_axis(timeline)
        delta = (aligned - load.Load).abs()
        if not aligned.isna().equals(load.Load.isna()) or delta.max() > 0.050001:
            raise ValueError("Unreconciled Energy-Charts coverage or load values")
        unresolved = _interpolate_load(load.Load).loc[span["start"]:].isna()
        report["countries"][country] = {
            "energy_charts_sha256": _sha256(file), "energy_charts_native_minutes": minutes,
            "overlap_quarters": int(delta.count()), "maximum_difference_mw": float(delta.max()),
            "unresolved_quarters_utc": [t.isoformat() for t in unresolved.index[unresolved]],
        }
        if country == "DK":
            data, hashes = _danish_frame(root / "raw/nordic-independent/october/energinet", ["calibration", "week"])
            gross = data.pivot(index="utc", columns="PriceArea", values="GrossConsumptionMWh")
            if not gross.index.equals(hours) or not np.isfinite(gross.values).all():
                raise ValueError("Incomplete alternative Danish gross consumption")
            difference = (gross.sum(axis=1) - load.Load.resample("h").mean()).abs()
            report["alternative"] = {
                "provider": "Energinet", "dataset": "ProductionConsumptionSettlement", "field": "GrossConsumptionMWh",
                "sha256": hashes, "overlap_hours": int(difference.count()), "mae_mw": float(difference.mean()),
                "used": False, "reason": "Gross settlement consumption differs from the original national load.",
            }
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--focused", action="store_true", help="Repeat the 24–25 October UTC request separately")
    args = parser.parse_args()
    folder = args.root / ARCHIVE
    record = acquire(folder.with_name("focused-01") if args.focused else folder, focused=args.focused)
    print({k: (v.get("issue"), v.get("native_resolutions")) for k, v in record["files"].items()})
