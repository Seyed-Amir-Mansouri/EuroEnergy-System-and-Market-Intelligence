"""Receipt-checked A65 and directional A75 Italian observations, March 2026."""

import hashlib
import json
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.entsoe_schedule import API_URL
from euroenergy.italian_generation_sources import REGISTRY, TERMS, queries
from euroenergy.italian_market import ZONES
from euroenergy.zonal_inputs import _actual_blocks, _actuals, read_registry
from euroenergy.zonal_replay import FUELS


CLOCK = pd.date_range("2026-03-16", "2026-03-30", freq="15min", inclusive="left", tz="UTC")
PRODUCTION = {k: FUELS[k] for k in ("B01", "B03", "B04", "B05", "B06", "B09", "B10", "B11", "B12",
                                    "B16", "B17", "B18", "B19", "B20")} | {"B25": "Battery"}
CHARGE = {"B10": "Hydro pumped storage consumption", "B25": "Battery Consumption"}


def _document(raw, row, request, clock):
    root = ElementTree.fromstring(raw)
    ids = [s.findtext("{*}mRID") for s in root.findall("{*}TimeSeries")]
    start, end = [pd.Timestamp(root.findtext("{*}time_Period.timeInterval/{*}"+key)) for key in ("start", "end")]
    times = [pd.Timestamp(row[key]) for key in ("requested_utc", "retrieved_utc", "created_utc")]
    if (row["request"] != request or row["http_status"] != 200 or "issue" in row
            or row["sha256"] != hashlib.sha256(raw).hexdigest() or row["native_resolutions"] != ["PT15M"]
            or not all(ids) or not ids or len(ids) != len(set(ids)) or not row["document_id"]
            or start != clock[0] or end != clock[-1]+pd.Timedelta(minutes=15)
            or any(pd.isna(t) or t.tzinfo is None or t.utcoffset().total_seconds() for t in times)
            or times[0] > times[1] or times[2] > times[1]
            or root.findtext("{*}type") != request["documentType"] or root.findtext("{*}process.processType") != "A16"
            or root.findtext("{*}createdDateTime") != row["created_utc"] or int(row["revision"]) < 1
            or root.findtext("{*}mRID") != row["document_id"] or root.findtext("{*}revisionNumber") != row["revision"]):
        raise ValueError("Inconsistent Italian observation receipt, document or clock")
    return root


def production(root, zone, clock, *, inspect_gaps=False, published_only=False):
    """Distinguish a missing series, a missing interval and an inactive storage leg."""
    eic = BIDDING_ZONE_EIC[zone]
    columns = {}
    for series in root.findall("{*}TimeSeries"):
        direction = tuple(series.findtext("{*}"+side+"BiddingZone_Domain.mRID") for side in ("in", "out"))
        psr = series.findtext("{*}MktPSRType/{*}psrType")
        if (series.findtext("{*}businessType") != "A01" or series.findtext("{*}objectAggregation") != "A08"
                or psr not in PRODUCTION):
            raise ValueError("Unexpected Italian production type or aggregation")
        if direction == (eic, None):
            key = psr
        elif direction == (None, eic) and psr in CHARGE:
            key = psr+"-load"
        elif inspect_gaps and direction == (None, eic):
            # Retain anomalous outgoing thermal readings for the audit only.
            key = psr+"-out"
        else:
            raise ValueError(f"Unexpected direction or domain in {zone}")
        if key in columns:
            raise ValueError(f"Repeated {zone} production series {key}")
        columns[key] = _actual_blocks(series, clock)
    reported = pd.DataFrame(columns, index=clock).sort_index(axis=1)
    if reported.empty:
        raise ValueError(f"Empty production archive for {zone}")
    if published_only:
        return reported, reported.notna()
    values = reported.copy()
    for psr in CHARGE:
        pair = [psr, psr+"-load"]
        if not set(pair).intersection(columns):
            continue
        if inspect_gaps and set(pair).issubset(columns):
            present = reported[pair].notna().sum(axis=1)
            if present.eq(2).all():
                continue
            if present.le(1).all():
                # Preserve both NaNs when neither direction is known. Such gaps block calibration.
                active = present.eq(1)
                values.loc[active, pair] = reported.loc[active, pair].fillna(0.)
                continue
        if not set(pair).issubset(columns) or not reported[pair].notna().sum(axis=1).eq(1).all():
            raise ValueError(f"Incomplete or overlapping {zone} {psr} storage directions")
        values[pair] = reported[pair].fillna(0.)
    return values, reported.notna()


def _capture(folder, jobs, fingerprint, *, permit_failures=False):
    receipt = (folder/"source-receipt.json").read_bytes()
    record = json.loads(receipt)
    if (record["schema_version"] != 1 or record["source"] != API_URL or record["terms"] != TERMS
            or record["registry_sha256"] != fingerprint or record["usage"] != "historical_reconstruction"
            or record["forecast_eligible"] is not False or set(record["files"]) != set(jobs)):
        raise ValueError("Incorrect Italian request inventory or usage")
    docs, failed = {}, {}
    for name, request in jobs.items():
        row = record["files"][name]
        if "issue" in row and permit_failures and row["request"] == request:
            failed[name] = row["issue"]
            continue
        raw = (folder/(name+".xml")).read_bytes()
        doc = _document(raw, row, request, CLOCK)
        kind, zone = name.split("-", 1)
        if kind == "A65":
            series = doc.findall("{*}TimeSeries")
            if len(series) != 1 or series[0].findtext("{*}objectAggregation") != "A01":
                raise ValueError("Unexpected Italian load aggregation")
            docs[name] = _actuals(raw, zone, kind, CLOCK)["load"]
        else:
            docs[name] = production(doc, zone, CLOCK)
    return docs, failed, hashlib.sha256(receipt).hexdigest()


def read(root):
    jobs, fingerprint = queries(include_load=True)
    spec, _ = read_registry(REGISTRY)
    if (spec["country"] != "IT" or set(spec["zones"]) != set(ZONES)
            or not CLOCK.equals(pd.date_range(spec["valid_from_utc"], spec["valid_to_utc"],
                                              freq="15min", inclusive="left"))):
        raise ValueError("Wrong Italian zones or calibration window")
    original, _, h1 = _capture(root/"capture-01", dict(queries()[0]), fingerprint)
    repeat, failed, h2 = _capture(root/"capture-02", dict(jobs), fingerprint, permit_failures=True)
    receipts = {"capture-01": h1, "capture-02": h2}
    if failed:
        retry, _, receipts["retry-01"] = _capture(root/"retry-01", {k: v for k, v in jobs if k in failed}, fingerprint)
        repeat.update(retry)
    for name, (values, mask) in original.items():
        if not values.equals(repeat[name][0]) or not mask.equals(repeat[name][1]):
            raise ValueError(f"Changed A75 values or direction masks in {name}")
    generation, native = [pd.concat({z: original["A75-"+z][i] for z in ZONES}, axis=1) for i in (0, 1)]
    load = pd.DataFrame({z: repeat["A65-"+z] for z in ZONES})
    if not np.isfinite(load).all().all() or load.le(0).any().any():
        raise ValueError("Incomplete load or nonpositive zonal demand")
    return generation, native, load, {"registry_sha256": fingerprint, "receipt_sha256": receipts,
                                     "recovered_requests": failed, "repeated_A75_documents": len(original)}
