"""Prespecified French allocation windows and separate RTE input, evaluation and A11 archives."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path

import pandas as pd
import requests

from euroenergy.entsoe_schedule import API_URL, EIC
from euroenergy.french_archive import CATALOG, SERIES
from euroenergy.sources import _session, _sha256
from euroenergy.zonal_inputs import _capture_zonal_documents


PLAN = Path("data/france-independent-2026.json")
FINGERPRINT = "c1e202889906760182000e50843ad210cddde070b27da251d089805baf126f06"
ROOT = Path("outputs/data-foundation")
NATIONAL = "eco2mix-national-cons-def"
BORDERS = ("BE", "CH", "DE-LU", "ES", "GB", "IT-NORD")
PRODUCTS = {"calibration": SERIES, "evaluation": SERIES, "national": NATIONAL}


def windows(path=PLAN):
    text = path.read_text(encoding="utf-8")
    if hashlib.sha256(text.encode()).hexdigest() != FINGERPRINT:
        raise ValueError("French plan differs from the frozen design")
    return json.loads(text)["windows"]


def period(window, product):
    spec = windows()[window]
    if product == "calibration":
        return pd.Timestamp(spec["calibration_start"]), pd.Timestamp(spec["start"])
    if product not in ("evaluation", "national", "meter"):
        raise ValueError("Unknown observation type")
    if (product == "national" and spec["role"] != "fresh") or (product == "meter" and spec["role"] != "transfer"):
        raise ValueError("Product outside prespecified French scope")
    return pd.Timestamp(spec["start"]), pd.Timestamp(spec["end_exclusive"])


def requests_for(window):
    for purpose in PRODUCTS:
        if purpose == "national" and windows()[window]["role"] != "fresh":
            continue
        start, end = period(window, purpose)
        query = {"where": f"date_heure >= date'{start:%Y-%m-%dT%H:%M:%SZ}' and date_heure < date'{end:%Y-%m-%dT%H:%M:%SZ}'",
                 "order_by": "date_heure asc" + ("" if purpose == "national" else ", code_insee_region asc"),
                 "timezone": "UTC"}
        yield purpose, CATALOG + PRODUCTS[purpose] + "/exports/csv", query


def _meter_queries(window):
    start, end = period(window, "meter")
    for area in BORDERS:
        for a, b in (("FR", area), (area, "FR")):
            yield f"A11-{a}-to-{b}", {
                "documentType": "A11", "out_Domain": EIC[a], "in_Domain": EIC[b],
                "periodStart": start.strftime("%Y%m%d%H%M"), "periodEnd": end.strftime("%Y%m%d%H%M"),
            }


def capture_meters(output, retry=None):
    key = os.environ.get("ENTSOE_API_KEY")
    if not key:
        raise ValueError("Set ENTSOE_API_KEY for A11 acquisition")
    output.mkdir(parents=True, exist_ok=False)
    for window, item in windows().items():
        if item["role"] == "transfer":
            queries = list(_meter_queries(window))
            if retry is not None:
                # Retry both directions together. Never pair a fresh series with an old one.
                prior = json.loads((retry / window / "source-receipt.json").read_bytes())
                if prior["plan_sha256"] != FINGERPRINT or set(prior["files"]) != set(dict(queries)):
                    raise ValueError("Incomplete initial meter receipt")
                failed = {k for k, row in prior["files"].items() if "issue" in row}
                queries = [q for i in range(0, len(queries), 2)
                           if failed.intersection(dict(queries[i:i+2])) for q in queries[i:i+2]]
                if not queries:
                    continue
            folder = output / window
            folder.mkdir()
            receipt = {"schema_version": 1, "source": API_URL, "usage": "validation_only",
                       "terms": "https://www.entsoe.eu/data/transparency-platform/", "plan_sha256": FINGERPRINT,
                       "source_publication_history_verified": False, "files": {}}
            _capture_zonal_documents(queries, folder, receipt, key)
            print(window, {k: v.get("issue", v.get("native_resolutions")) for k, v in receipt["files"].items()})


def capture(output):
    output.mkdir(parents=True, exist_ok=False)
    receipt = {"schema_version": 1, "forecast_eligible": False, "plan_sha256": FINGERPRINT, "files": {}}
    queries = [(series + ".json", CATALOG + series, {}) for series in (SERIES, NATIONAL)]
    queries.extend((w + "-" + p + ".csv", url, query) for w in windows() for p, url, query in requests_for(w))
    with _session() as session:
        for name, url, query in queries:
            entry = {"url": url, "params": query}
            try:
                response = session.get(url, params=query, timeout=(10, 90), allow_redirects=False)
                dest = output / name
                dest.write_bytes(response.content)
                entry.update(status=response.status_code, sha256=_sha256(dest), bytes=len(response.content),
                             etag=response.headers.get("ETag"), last_modified=response.headers.get("Last-Modified"))
            except requests.RequestException as exc:
                entry["issue"] = type(exc).__name__
            entry["retrieved_utc"] = datetime.now(timezone.utc).isoformat()
            receipt["files"][name] = entry
            (output / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
            print(name, entry.get("issue", entry.get("status")), entry.get("bytes"), flush=True)


def issue_queries():
    return {
        "august-row": {"where": "date_heure = date'2026-08-23T16:00:00Z' and code_insee_region = '11'",
                       "limit": 1, "timezone": "UTC"},
        "november-range": {"where": "date_heure >= date'2026-11-02T00:00:00Z' and date_heure < date'2026-11-16T00:00:00Z'",
                           "limit": 1, "timezone": "UTC"},
        "latest": {"order_by": "date_heure desc", "select": "date_heure", "limit": 1, "timezone": "UTC"},
    }


def capture_checks(output):
    output.mkdir(parents=True, exist_ok=False)
    url = CATALOG + SERIES + "/records"
    docs = {}
    with _session() as session:
        for key, query in issue_queries().items():
            resp = session.get(url, params=query, timeout=(10, 90), allow_redirects=False)
            path = output / (key + ".json")
            path.write_bytes(resp.content)
            docs[key] = {"url": url, "params": query, "status": resp.status_code, "sha256": _sha256(path),
                         "retrieved_utc": datetime.now(timezone.utc).isoformat()}
            (output / "receipt.json").write_text(json.dumps(docs, indent=2) + "\n", encoding="utf-8")
            print(key, resp.status_code, resp.text[:264], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--meters", action="store_true")
    parser.add_argument("--check-gaps", action="store_true", help="Capture the August and November source checks")
    parser.add_argument("--retry", type=Path, help="Retry both directions of failed pairs from this meter archive")
    args = parser.parse_args()
    if args.check_gaps:
        capture_checks(args.output)
    elif args.meters:
        capture_meters(args.output, args.retry)
    elif args.retry:
        parser.error("--retry requires --meters")
    else:
        capture(args.output)
