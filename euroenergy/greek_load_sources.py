"""March 2026 Greek load and separate Bulgarian and Greek exchange observations."""

import argparse
import json
import os
from pathlib import Path

import pandas as pd

from euroenergy import entsoe_evidence as api
from euroenergy.entsoe_schedule import API_URL, STEP, _exchange_periods
from euroenergy.national_load_checks import actual, query
from euroenergy.nordic_archive import CLOCK
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import _capture_zonal_documents, _validation_queries


ROOT = Path("raw/entsoe/greek-load-march-2026")
LINK = ("BG", "GR")


def requests():
    load = query("march", "GR")
    load["periodStart"] = CLOCK[0].strftime("%Y%m%d%H%M")
    return {"A65-GR": load, **dict(_validation_queries(LINK, CLOCK[0], CLOCK[-1]+STEP))}


def header():
    return {"schema_version": 1, "source": API_URL, "terms": "https://www.entsoe.eu/data/transparency-platform/",
            "usage": {"A65": "historical_reconstruction", "A09": "validation_only", "A11": "validation_only"},
            "source_publication_history_verified": False, "unit": "MW",
            "start_utc": CLOCK[0].isoformat(), "end_exclusive_utc": (CLOCK[-1]+STEP).isoformat()}


def acquire(output):
    token = os.environ.get("ENTSOE_API_KEY")
    if not token:
        raise ValueError("Set ENTSOE_API_KEY for the Greek load and exchange comparison")
    output.mkdir(exist_ok=False, parents=True)
    records = _capture_zonal_documents(requests().items(), output, {**header(), "files": {}}, token)
    for name, row in records["files"].items():
        print(name, row.get("http_status"), row.get("issue"), row.get("native_resolutions"))


RECEIPT = "49373dacd92149ed770ece479a809f8e3b7548ebf7cff920e41eaddc822840d7"


def _open(data):
    folder = data / ROOT / "capture-01"
    path = folder / "source-receipt.json"
    manifest = json.loads(path.read_bytes())
    if (_sha256(path) != RECEIPT or any(manifest[k] != v for k, v in header().items())
            or set(manifest["files"]) != set(requests())):
        raise ValueError("Different Greek demand or trade capture")
    for entry in manifest["files"].values():
        retrieved = api._utc(entry["retrieved_utc"])
        if (max(api._utc(entry["created_utc"]), api._utc(entry["requested_utc"]), CLOCK[-1]+STEP) > retrieved
                or not entry["document_id"] or not entry["revision"]):
            raise ValueError("Inconsistent March source identity or timing")
    return folder, manifest["files"]


def load(data):
    """Use only the separately captured March development week for market clearing."""
    from euroenergy.national_load_checks import RECEIPTS, ROOT as CHECK_ROOT
    from euroenergy.national_periods import clock

    name, q = "A65-GR", requests()["A65-GR"]
    folder, files = _open(data)
    entry = files[name]
    raw = api._checked_xml(folder, name, q, entry)
    code = q["outBiddingZone_Domain"]
    values = actual(raw, code, CLOCK, 15)
    gap = CLOCK[values.isna()]
    if gap.tolist() != [pd.Timestamp("2026-03-29T01:00Z")]:
        raise ValueError("Unexpected missing native Greek demand")
    previous = data / CHECK_ROOT / "capture-01"
    receipt = previous / "source-receipt.json"
    if _sha256(receipt) != RECEIPTS["new"]:
        raise ValueError("Different prior Greek comparison")
    check = "march-A65-GR"
    xml = api._checked_xml(previous, check, query("march", "GR"), json.loads(receipt.read_bytes())["files"][check])
    if not values.equals(actual(xml, code, clock("march"), 15).loc[CLOCK]):
        raise ValueError("Weekly and fortnightly Greek captures disagree")
    return values, {**entry, "receipt_sha256": RECEIPT, "repeat_sha256": RECEIPTS["new"],
                    "matching_native_values": int(values.count()), "missing_utc": api._spans(gap),
                    "normalized_values_sha256": api._values_digest(values.dropna())}


def exchange(data):
    """Validate gross directional reports, then net at native frequency with BG export positive."""
    folder, files = _open(data)
    evidence, net = {}, {}
    for kind, step in (("A09", STEP), ("A11", 4*STEP)):
        times = CLOCK[::int(step/STEP)]
        legs = []
        for a, b in (LINK, LINK[::-1]):
            name = f"{kind}-{a}-to-{b}"
            entry = files[name]
            raw = api._checked_xml(folder, name, requests()[name], entry)
            blocks = []
            for start, end, cadence, values in _exchange_periods(raw, a, b, kind):
                if cadence != step or start < CLOCK[0] or end > CLOCK[-1]+STEP or start.floor(step) != start:
                    raise ValueError("Wrong border interval")
                blocks.append(pd.Series(values, index=pd.date_range(start, end, inclusive="left", freq=step)))
            series = pd.concat(blocks, verify_integrity=True).sort_index()
            if not series.index.equals(times) or series.isna().any() or series.lt(0.).any():
                raise ValueError(f"Missing or negative directional report for {name}")
            legs.append(series)
            evidence[name] = {**entry, "native_intervals": len(series), "receipt_sha256": RECEIPT,
                              "normalized_values_sha256": api._values_digest(series)}
        net[kind] = legs[0]-legs[1]
    return net, evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acquire", type=Path, required=True)
    acquire(parser.parse_args().acquire)
