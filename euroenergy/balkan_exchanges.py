"""Directional offered capacities, day-ahead schedules and metered flows around Bulgaria and Greece."""

import argparse
import json
import os
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy import entsoe_evidence as api
from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.entsoe_schedule import API_URL, STEP, _exchange_periods
from euroenergy.greek_load_sources import LINK, exchange
from euroenergy.independent_panel import _block
from euroenergy.nordic_archive import CLOCK
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import _capture_zonal_documents, _validation_queries


ROOT = Path("raw/entsoe/bg-gr-march-2026")
FREE = (LINK, ("BG", "RO"), ("GR", "IT-South"))
FIXED = (("BG", "RS"), ("BG", "MK"), ("GR", "MK"))
EXTERNAL = (("BG", "TR"), ("GR", "TR"), ("GR", "AL"))
PAIRS = FREE + FIXED + EXTERNAL


def requests():
    start, stop = CLOCK[0], CLOCK[-1]+STEP
    tasks = {}
    for pair in PAIRS:
        for zone in pair:
            check_zone_delivery_window(BIDDING_ZONE_EIC[zone], start, stop)
        for key, q in _validation_queries(pair, start, stop):
            if pair != LINK:
                tasks[key] = q
            if key.startswith("A09") and pair in FREE:
                tasks["A31"+key[3:]] = {**q, "documentType": "A31", "auction.Type": "A01"}
    return tasks


def header():
    return {"schema_version": 1, "source": API_URL, "terms": "https://www.entsoe.eu/data/transparency-platform/",
            "usage": {"A31": "historical_reconstruction", "A09": "validation_only", "A11": "validation_only"},
            "source_publication_history_verified": False, "unit": "MW",
            "start_utc": CLOCK[0].isoformat(), "end_exclusive_utc": (CLOCK[-1]+STEP).isoformat()}


def acquire(output):
    token = os.environ.get("ENTSOE_API_KEY")
    if not token:
        raise ValueError("Set ENTSOE_API_KEY for the Southeast European border comparison")
    output.mkdir(exist_ok=False, parents=True)
    records = _capture_zonal_documents(requests().items(), output, {**header(), "files": {}}, token)
    for name, row in records["files"].items():
        print(name, row.get("http_status"), row.get("issue"), row.get("native_resolutions"))


RECEIPT = "ac21bc9ee4688391d1b25f48f71c54f6c458e09d565e29eeacfa75e8f503581a"


def capacity(raw, q, minutes):
    """Parse implicit daily offers. The API can include full local days on either side of the UTC week."""
    doc = ElementTree.fromstring(raw)
    if doc.findtext("{*}type") != "A31":
        raise ValueError("Wrong offer product")
    expected = {"auction.type": "A01", "businessType": "A31", "contract_MarketAgreement.type": "A01",
                "quantity_Measure_Unit.name": "MAW", "out_Domain.mRID": q["out_Domain"],
                "in_Domain.mRID": q["in_Domain"]}
    blocks = []
    for series in doc.findall("{*}TimeSeries"):
        if (any(series.findtext("{*}"+k) != v for k, v in expected.items())
                or series.findtext("{*}classificationSequence_AttributeInstanceComponent.position") is not None):
            raise ValueError("Invalid A31 offered capacity identity")
        for period in series.findall("{*}Period"):
            blocks.append(_block(period, series.findtext("{*}curveType"), "quantity", minutes=minutes))
    return pd.concat(blocks, verify_integrity=True).sort_index()


def direction(raw, a, b, kind, minutes, *, clock=CLOCK):
    parts = []
    for start, end, cadence, values in _exchange_periods(raw, a, b, kind):
        if (cadence != pd.Timedelta(minutes=minutes) or start.floor(cadence) != start
                or start < clock[0] or end > clock[-1]+STEP):
            raise ValueError("Unexpected exchange clock")
        parts.append(pd.Series(values, index=pd.date_range(start, end, freq=cadence, inclusive="left")))
    return pd.concat(parts, verify_integrity=True).sort_index()


def observations(data):
    folder = data / ROOT / "capture-01"
    path = folder / "source-receipt.json"
    manifest = json.loads(path.read_bytes())
    if (_sha256(path) != RECEIPT or any(manifest[k] != v for k, v in header().items())
            or set(manifest["files"]) != set(requests())):
        raise ValueError("Changed Bulgarian and Greek exchange archive")
    rows, failed, observations = {}, {}, {}
    for name, q in requests().items():
        entry = manifest["files"][name]
        kind, sides = name.split("-", 1)
        a, b = sides.split("-to-")
        if "issue" in entry:
            path = folder / (name+".xml")
            reason = ElementTree.fromstring(path.read_bytes()).find("{*}Reason")
            if (kind != "A31" or set((a, b)) != {"GR", "IT-South"} or entry["request"] != q
                    or entry["http_status"] != 200 or _sha256(path) != entry["sha256"]
                    or reason is None or reason.findtext("{*}code") != "999"):
                raise ValueError("Unexpected failure for the offered-capacity archive")
            failed[name] = {**entry, "reason_text": reason.findtext("{*}text")}
            continue
        raw = api._checked_xml(folder, name, q, entry)
        if (not entry["document_id"] or not entry["revision"] or len(entry["native_resolutions"]) != 1
                or max(api._utc(entry["created_utc"]), api._utc(entry["requested_utc"]),
                       CLOCK[-1]+STEP) > api._utc(entry["retrieved_utc"])):
            raise ValueError("Invalid source clocks or document evidence")
        minutes = {"PT15M": 15, "PT60M": 60}[entry["native_resolutions"][0]]
        values = capacity(raw, q, minutes) if kind == "A31" else direction(raw, a, b, kind, minutes)
        t = CLOCK[::minutes//15]
        measured = values.reindex(t)
        if (not values.index.isin(t).all() and kind != "A31" or values.lt(0.).any()
                or values.isna().any() or measured.dropna().empty):
            raise ValueError(f"Unverified gross directional measurements for {name}")
        rows[name] = {**entry, "native_intervals": int(measured.count()), "native_minutes": minutes,
                      "outside_native_intervals": int(len(values)-measured.count()),
                      "normalized_mw_sha256": api._values_digest(measured.dropna()),
                      "missing_utc": api._spans(CLOCK[np.repeat(measured.isna().to_numpy(), minutes//15)])}
        observations[kind, a, b] = measured
    net, reused = exchange(data)
    for a, b in PAIRS[1:]:
        for kind in ("A09", "A11"):
            forward, reverse = observations[kind, a, b], observations[kind, b, a]
            if not forward.index.equals(reverse.index):
                raise ValueError("Unmatched reciprocal reporting intervals")
            net[kind, a, b] = forward-reverse
    for kind in ("A09", "A11"):
        net[kind, *LINK] = net.pop(kind)
    limits = {}
    for a, b in FREE:
        if ("A31", a, b) not in observations and ("A31", b, a) not in observations:
            continue
        negative, positive = observations["A31", b, a], observations["A31", a, b]
        if (negative.isna().any() or positive.isna().any() or not negative.index.equals(positive.index)
                or not negative.index.equals(CLOCK[::4])):
            raise ValueError("Incomplete offered capacities")
        limits[a, b] = pd.DataFrame({"lower": -negative, "upper": positive})
    return net, limits, {**header(), "receipt_sha256": RECEIPT, "documents": rows,
                         "unavailable": failed, "reused": reused}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acquire", type=Path, required=True)
    acquire(parser.parse_args().acquire)
