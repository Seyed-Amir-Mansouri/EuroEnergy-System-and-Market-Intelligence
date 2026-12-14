"""Cross-check Terna's repeated autumn hour against UTC delivery stamps from ENTSO-E."""

import argparse
import hashlib
import json
import os
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.entsoe_schedule import API_URL
from euroenergy.nordic_plan import NORDIC_SHA256, read_nordic_plan
from euroenergy.sources import PRICE_ZONES
from euroenergy.terna import _workbook
from euroenergy.zonal_inputs import _actual_blocks, _actuals, _capture_zonal_documents, _queries


ARCHIVE = Path("raw/entsoe/italy-clock-20261025/capture-01")


def _requests(forecast=False):
    window = read_nordic_plan()["windows"]["october"]
    spec = {"valid_from_utc": window["calibration_start"], "valid_to_utc": window["end_exclusive"],
            "zones": PRICE_ZONES["IT"], "borders": []}
    return {key: {**q, "processType": "A01" if forecast else "A16"}
            for key, q in _queries(spec) if q["documentType"] == "A65"}


def _header():
    return {
        "schema_version": 1, "source": API_URL, "plan_sha256": NORDIC_SHA256,
        "usage": "Terna TotalLoad historical time disambiguation only",
        "source_publication_history_verified": False, "terms": "https://www.entsoe.eu/data/transparency-platform/",
    }


def acquire(folder, *, forecast=False):
    key = os.environ.get("ENTSOE_API_KEY")
    if not key:
        raise ValueError("Set ENTSOE_API_KEY for the seven Italian load requests")
    folder.mkdir(exist_ok=False, parents=True)
    return _capture_zonal_documents(_requests(forecast).items(), folder, {**_header(), "files": {}}, key)


def loads(folder, *, forecast=False):
    receipt = (folder / "source-receipt.json").read_bytes()
    record = json.loads(receipt)
    requests = _requests(forecast)
    if any(record.get(k) != v for k, v in _header().items()) or set(record["files"]) != set(requests):
        raise ValueError("Incorrect Italian clock archive")
    window = read_nordic_plan()["windows"]["october"]
    clock = pd.date_range(window["calibration_start"], window["end_exclusive"], freq="15min", inclusive="left")
    area_load = {}
    for key, query in requests.items():
        doc = record["files"][key]
        if (doc["request"] != query or doc.get("http_status") != 200 or "issue" in doc
                or doc.get("native_resolutions") != ["PT15M"]):
            raise ValueError(f"Unverified Italian A65 receipt for {key}")
        raw = (folder / f"{key}.xml").read_bytes()
        source = ElementTree.fromstring(raw)
        created = pd.Timestamp(source.findtext("{*}createdDateTime"))
        retrieved = pd.Timestamp(doc["retrieved_utc"])
        if (hashlib.sha256(raw).hexdigest() != doc["sha256"]
                or created.tzinfo is None or retrieved.tzinfo is None or created > retrieved
                or doc["created_utc"] != source.findtext("{*}createdDateTime")
                or not doc["document_id"] or doc["document_id"] != source.findtext("{*}mRID")
                or not doc["revision"] or doc["revision"] != source.findtext("{*}revisionNumber")):
            raise ValueError(f"Incorrect Italian A65 source for {key}")
        zone = key.removeprefix("A65-")
        if forecast:
            if source.findtext("{*}type") != "A65" or source.findtext("{*}process.processType") != "A01":
                raise ValueError("Expected A65 day-ahead forecast")
            blocks = []
            for series in source.findall("{*}TimeSeries"):
                if (series.findtext("{*}outBiddingZone_Domain.mRID") != BIDDING_ZONE_EIC[zone]
                        or series.findtext("{*}inBiddingZone_Domain.mRID") is not None
                        or series.findtext("{*}businessType") != "A04"):
                    raise ValueError("Unexpected Italian load forecast geography")
                blocks.append(_actual_blocks(series, clock))
            values = pd.concat(blocks, verify_integrity=True).reindex(clock)
            if not np.isfinite(values).all():
                raise ValueError("Incomplete Italian load forecast")
        else:
            values = _actuals(raw, zone, "A65", clock)["load"]
        area_load[zone.removeprefix("IT-")] = values
    return pd.DataFrame(area_load, index=clock), hashlib.sha256(receipt).hexdigest()


def _ranked(series):
    """Compare unordered pairs within each local label, never assume row order."""
    data = series.rename_axis("local").reset_index(name="mw").sort_values(["local", "mw"])
    data["rank"] = data.groupby("local").cumcount()
    return data.set_index(["local", "rank"]).mw


def compare(frame, utc, column):
    if utc.index.tz is None or not utc.index.is_unique or not np.isfinite(utc.values).all():
        raise ValueError("Incomplete or ambiguous comparison clock")
    local = utc.index.tz_convert("Europe/Rome").tz_localize(None)
    dates = pd.to_datetime(frame.Date)
    result = {}
    for zone in utc:
        selected = frame["Bidding Zone"].eq(zone) & dates.isin(local)
        terna = _ranked(pd.Series(frame.loc[selected, column].to_numpy(), index=dates[selected]))
        alternate = _ranked(pd.Series(utc[zone].to_numpy(), index=local))
        if not terna.index.equals(alternate.index) or not np.isfinite(terna).all():
            raise ValueError("Terna clock or row multiplicity differs from UTC evidence")
        delta = (terna - alternate).abs()
        repeated = delta[delta.index.get_level_values("local").isin(local[local.duplicated(keep=False)])]
        result[zone] = {
            "quarters": len(delta), "repeated_quarters": len(repeated),
            "maximum_unordered_difference_mw": float(delta.max()),
            "maximum_repeated_hour_difference_mw": float(repeated.max()),
            "within_half_mw_all_repeated_quarters": bool(repeated.le(0.5).all()),
        }
    return result


def audit(root):
    frame, terna = _workbook(root / "raw/terna", "TotalLoad", 10)
    report = {
        "schema_version": 1, "plan_sha256": NORDIC_SHA256, "source": terna,
        "window": read_nordic_plan()["windows"]["october"],
        "scope": "Clock evidence only. No replacement or interpolation of Italian demand.",
        "timezone": "Europe/Rome", "local_date": "2026-10-25", "utc_offsets_in_workbook": False,
        "offset_source": "https://developer.terna.it/docs/apis_catalog/load/Total_Load",
        "offset_source_issue": "OAuth 2.0 required. No Terna credentials configured for this study.",
        "cross_checks": {},
    }
    for forecast, column in ((False, "Total Load [MW]"), (True, "Forecast Total Load [MW]")):
        folder = root / ARCHIVE
        if forecast:
            folder = folder.with_name("forecast-01")
        utc, receipt = loads(folder, forecast=forecast)
        if utc.shape != (1344, 7) or pd.to_datetime(frame.Date).dt.tz is not None:
            raise ValueError("Unexpected Italian source structure")
        result = compare(frame, utc, column)
        if any(r["repeated_quarters"] != 8 for r in result.values()):
            raise ValueError("Expected two occurrences of each autumn quarter")
        report["cross_checks"][column] = {
            "source": API_URL, "product": "A65", "process": "A01" if forecast else "A16",
            "receipt_sha256": receipt, "zones": result,
        }
    local = utc.index.tz_convert("Europe/Rome").tz_localize(None)
    report["unresolved_utc"] = [t.isoformat() for t in utc.index[local.duplicated(keep=False)]]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--acquire", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.acquire:
        for forecast in (False, True):
            folder = args.root / ARCHIVE
            if forecast:
                folder = folder.with_name("forecast-01")
            archive = acquire(folder, forecast=forecast)
            print({k: v["issue"] for k, v in archive["files"].items() if "issue" in v})
    result = audit(args.root)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(len(result["unresolved_utc"]), "unresolved UTC quarters")
