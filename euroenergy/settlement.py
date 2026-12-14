"""Acquire and verify eSett public Nordic settlement volumes by market balance area."""

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.zonal_inputs import STEP, read_registry


API = "https://api.opendata.esett.com/"
PRODUCTS = {"EXP15": "Consumption", "EXP16": "Volumes"}
COMPONENTS = {
    "EXP15": ["metered", "profiled", "flex"],
    "EXP16": ["hydro", "nuclear", "solar", "thermal", "wind", "windOffshore", "energyStorage", "other"],
}


def _query(spec):
    if spec["country"] not in ("SE", "DK", "NO"):
        raise ValueError("Select a Nordic multi-zone registry for eSett")
    start, end = (pd.Timestamp(spec[k]) for k in ("valid_from_utc", "valid_to_utc"))
    for product, label in PRODUCTS.items():
        yield product + "-areas", product + "/MBAOptions", {}
        for zone in spec["zones"]:
            code = BIDDING_ZONE_EIC[zone]
            if spec["country"] == "NO":
                # eSett uses underscores for the first four Norwegian MBA identifiers.
                code = code.replace("-", "_")
            yield f"{product}-{zone}", product + "/" + label, {
                "start": start.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "end": end.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "mba": code,
            }


def acquire_settlement(registry, output):
    spec, digest = read_registry(registry)
    queries = list(_query(spec))
    root = Path(output)
    root.mkdir(exist_ok=False, parents=True)
    receipt = {
        "schema_version": 1, "source": API, "registry_sha256": digest,
        "usage": "historical_settlement", "terms": "https://opendata.esett.com/",
        "unit": "MWh", "native_minutes": 15, "revision_history_verified": False,
        "start_utc": spec["valid_from_utc"], "end_exclusive_utc": spec["valid_to_utc"], "files": {},
    }
    with requests.Session() as session:
        for name, endpoint, query in queries:
            item = {"endpoint": endpoint, "parameters": query}
            receipt["files"][name] = item
            try:
                response = session.get(API + endpoint, params=query, timeout=(8, 30), allow_redirects=False)
                item.update(http_status=response.status_code, last_modified=response.headers.get("Last-Modified"))
                if response.status_code != 200:
                    item["issue"] = f"HTTP {response.status_code}"
                else:
                    payload = response.json()
                    if not isinstance(payload, list) or not payload:
                        raise ValueError("Empty or invalid data")
                    raw = response.content
                    item.update(sha256=hashlib.sha256(raw).hexdigest(), rows=len(payload))
                    (root / f"{name}.json").write_bytes(raw)
            except (requests.RequestException, ValueError) as error:
                item["issue"] = type(error).__name__
            item["retrieved_utc"] = datetime.now(timezone.utc).isoformat()
            (root / "source-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def _parse_volumes(records, zone, product, timeline, timezone_name, *, residual_audit=None):
    fields = COMPONENTS[product]
    expected = {"mba", "timestampUTC", "timestamp", "total", *fields}
    if not records or any(set(row) != expected or row["mba"] != zone for row in records):
        raise ValueError(f"{product} record schema or market balance area differs for {zone}")
    # Preserve the distinction between an explicit null and a nonfinite number.
    data = pd.DataFrame(records, dtype=object)
    if not data.timestampUTC.str.endswith("Z").all():
        raise ValueError("eSett delivery times require explicit UTC")
    data.index = pd.to_datetime(data.pop("timestampUTC"), utc=True)
    data = data.sort_index()
    if not data.index.equals(timeline):
        raise ValueError(f"{zone} needs one {product} record for each UTC quarter")
    local = data.index.tz_convert(timezone_name).tz_localize(None)
    if not pd.DatetimeIndex(pd.to_datetime(data.timestamp)).equals(local):
        raise ValueError(f"Local and UTC delivery stamps disagree for {zone}")
    numbers = data[fields + ["total"]].astype(float)
    absent = [key for key in fields if numbers[key].isna().all()]
    active = numbers.drop(columns=absent)
    if product == "EXP16" and residual_audit is not None:
        # A partial null is usable only where nonnegative production components
        # already sum exactly to the reported total in the original decimal unit.
        for field in active.columns.drop("total"):
            missing = active[field].isna()
            if not missing.any():
                continue
            others = active.columns.drop([field, "total"])
            for timestamp in active.index[missing]:
                row = data.loc[timestamp]
                if (row[field] is not None or not np.isfinite(active.at[timestamp, "total"])
                        or not np.isfinite(active.loc[timestamp, others]).all()
                        or sum(Decimal(str(row[k])) for k in others) != Decimal(str(row.total))):
                    raise ValueError(f"Unresolved production component for {zone} at {timestamp}")
            active.loc[missing, field] = 0.0
            residual_audit[field] = {
                "basis": "Inferred zero residual from exact reported MWh total and other components",
                "quarters": int(missing.sum()), "first_utc": active.index[missing][0].isoformat(),
                "last_utc": active.index[missing][-1].isoformat(),
            }
    if len(active.columns) < 2 or not np.isfinite(active.to_numpy()).all():
        raise ValueError(f"Missing or nonfinite settlement values for {zone}")
    parts = active.drop(columns="total")
    if (parts.sum(axis=1) - active.total).abs().max() > 0.00001:
        raise ValueError(f"Components do not reconcile to the {zone} settlement total")
    # eSett consumption is a withdrawal. Convert signed MWh per 15 minutes to positive MW.
    if product == "EXP15":
        if active.total.gt(0).any():
            raise ValueError(f"Unexpected positive settlement withdrawal for {zone}")
        power = (-4 * active.total).to_frame("load")
    else:
        if parts.lt(0).any().any():
            raise ValueError(f"Negative production volume for {zone}")
        power = 4 * parts
    return power, absent


def read_settlement(registry, archive, timeline):
    spec, digest = read_registry(registry)
    root = Path(archive)
    raw_receipt = (root / "source-receipt.json").read_bytes()
    receipt = json.loads(raw_receipt)
    start, end = spec["valid_from_utc"], spec["valid_to_utc"]
    full = pd.date_range(start, end, freq=STEP, inclusive="left")
    if timeline.empty or not timeline.equals(full[:len(timeline)]):
        raise ValueError("Study lies outside the settlement archive")
    if (receipt["source"] != API or receipt["registry_sha256"] != digest or receipt["schema_version"] != 1
            or receipt["usage"] != "historical_settlement" or receipt["revision_history_verified"] is not False
            or receipt["unit"] != "MWh" or receipt["native_minutes"] != 15
            or receipt["start_utc"] != start or receipt["end_exclusive_utc"] != end):
        raise ValueError("Invalid settlement receipt or study window")
    frames, absent, identities, inferred = {}, {}, {}, {}
    for name, endpoint, query in _query(spec):
        entry = receipt["files"][name]
        if (entry["endpoint"] != endpoint or entry["parameters"] != query or "issue" in entry
                or entry["http_status"] != 200 or pd.Timestamp(entry["retrieved_utc"]).tzinfo is None):
            raise ValueError(f"Invalid eSett request receipt for {name}")
        raw = (root / f"{name}.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            raise ValueError(f"Settlement checksum mismatch for {name}")
        records = json.loads(raw, parse_float=Decimal)
        if len(records) != entry["rows"]:
            raise ValueError(f"Unexpected settlement row count for {name}")
        product, zone = name.split("-")
        if zone == "areas":
            options = [a for item in records if item["countryCode"] == spec["country"] for a in item["mbas"]]
            identities[product] = {area["name"]: area["code"] for area in options}
            if len(identities[product]) != len(options):
                raise ValueError("Duplicate settlement area identity")
            continue
        if identities[product].get(zone) != query["mba"]:
            raise ValueError(f"Settlement identifier mismatch for {zone}")
        audit = {}
        data, absent[name] = _parse_volumes(records, zone, product, full, spec["delivery_timezone"],
                                            residual_audit=audit)
        if audit:
            inferred[name] = audit
        frames.setdefault(zone, []).append(data.loc[timeline])
    actuals = {zone: pd.concat(blocks, axis=1, verify_integrity=True) for zone, blocks in frames.items()}
    return actuals, {
        "registry": spec, "registry_sha256": digest,
        "source_receipt_sha256": hashlib.sha256(raw_receipt).hexdigest(),
        "usage": receipt["usage"], "source_files": len(receipt["files"]),
        "settlement_area_codes": identities, "unreported_components": absent,
        **({"inferred_production": inferred} if inferred else {}),
        "unit_conversion": "MWh per quarter multiplied by four, consumption sign reversed",
    }
