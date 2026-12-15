"""Reproduce the two Bulgarian implicit-offer pairs and explicit daily nominations for March replay."""

import argparse
import json
import os
from pathlib import Path

import pandas as pd

from euroenergy import entsoe_evidence as api
from euroenergy import balkan_exchanges as borders
from euroenergy import balkan_nominations as rights
from euroenergy.nordic_archive import CLOCK
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import _capture_zonal_documents


def queries():
    return {**{k: q for k, q in borders.requests().items() if k.startswith("A31") and "BG" in k},
            **{k: q for k, q in rights.queries().items() if k.startswith("A26") and "RO" in k}}


def header():
    return {**borders.header(), "usage": "historical_reconstruction", "study": "march_bg_capacity",
            "products": {"A31": "implicit_day_ahead", "A26": "explicit_daily_nominations_A01"}}


def acquire(output):
    token = os.environ.get("ENTSOE_API_KEY")
    if not token:
        raise ValueError("Set ENTSOE_API_KEY for day-ahead capacity checks")
    output.mkdir(exist_ok=False, parents=True)
    records = _capture_zonal_documents(queries().items(), output, {**header(), "files": {}}, token)
    for name, row in records["files"].items():
        print(name, row.get("http_status"), row.get("issue"), row.get("native_resolutions"))


RECEIPT = "6eccfd7418ebe3923d529620bc153d607de9a923e030cf8769a204d3ee1643d9"
LINKS = (("BG", "GR"), ("BG", "RO"))


def read(data):
    """Use only the six separate historical reconstruction documents, with no schedule inputs."""
    folder = data / borders.ROOT / "replay-01"
    path = folder / "source-receipt.json"
    manifest = json.loads(path.read_bytes())
    if (_sha256(path) != RECEIPT or any(manifest[k] != v for k, v in header().items())
            or set(manifest["files"]) != set(queries())):
        raise ValueError("Different implicit capacity or nomination receipt")
    records, values = {}, {}
    for key, q in queries().items():
        entry = manifest["files"][key]
        raw = api._checked_xml(folder, key, q, entry)
        if (entry["native_resolutions"] != ["PT60M"] or not entry["document_id"] or not entry["revision"]
                or max(api._utc(entry["created_utc"]), api._utc(entry["requested_utc"]),
                       CLOCK[-1]+api.STEP) > api._utc(entry["retrieved_utc"])):
            raise ValueError("Unexpected contract clock")
        if q["documentType"] == "A31":
            profile = borders.capacity(raw, q, 60)
        else:
            profile = rights.nominations(raw, q, 60)["A01"]
        series = profile.reindex(CLOCK[::4])
        if series.isna().any() or series.lt(0.).any():
            raise ValueError("Incomplete or negative day-ahead capacity or nomination")
        values[key] = series
        records[key] = {**entry, "contract": "A01", "intervals": len(series),
                        "normalized_mw_sha256": api._values_digest(series)}
    return values, {**header(), "receipt_sha256": RECEIPT, "documents": records}


def bounds(values, *, clock=CLOCK):
    """Net day-ahead exchange equals net explicit daily nominations plus the implicit trade."""
    result = {}
    for a, b in LINKS:
        offset = 0.
        if (a, b) == ("BG", "RO"):
            offset = values["A26-BG-to-RO"] - values["A26-RO-to-BG"]
        lower = offset-values[f"A31-{b}-to-{a}"]
        upper = offset+values[f"A31-{a}-to-{b}"]
        if (not lower.index.equals(clock[::4]) or not upper.index.equals(clock[::4])
                or lower.isna().any() or upper.isna().any() or (lower > upper).any()):
            raise ValueError("Inconsistent directional capacities")
        result[a+"--"+b] = pd.DataFrame({"lower": lower, "upper": upper}).reindex(clock, method="ffill", limit=3)
    return result


def verify(values, limits, nominations):
    for a, b in LINKS:
        if (not values[f"A31-{a}-to-{b}"].equals(limits[a, b].upper)
                or not values[f"A31-{b}-to-{a}"].equals(-limits[a, b].lower)):
            raise ValueError("A31 repeat did not reproduce the original")
    for leg in ("A26-BG-to-RO", "A26-RO-to-BG"):
        if not values[leg].equals(nominations[leg, "A01"]):
            raise ValueError("A26 daily nominations changed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acquire", type=Path, required=True)
    acquire(parser.parse_args().acquire)
