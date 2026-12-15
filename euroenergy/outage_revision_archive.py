"""Preserve targeted A80 histories separately from monthly outage archives and price data."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from time import sleep

import requests

from euroenergy.entsoe_schedule import API_URL, EIC


# These identifiers were selected from the six archives for Dec 2025 through May 2026.
# DE-LU covers the five applied histories with gaps or obsolete latest versions and
# the remaining four identifiers displaced by the May archive. FR covers eight gaps.
REQUESTS = {
    ("DE-LU", 2026): (
        "3nn3smckdhU97MYQ5NsfKA", "5IHZUJ5Kkcw_0P-LgWJunQ", "A-20Og38jxMO2PbC02vwpQ",
        "S1NbNWPaL9PDoUVHwqOicg", "sR3ZZ-AFzHR557YeZhGN-A", "WKaMfYsHoOiCjD6hjDnF8w",
        "d2NEi4YGwSLo7zlhiDY65g", "mDNvIMRa6qUC_hb8Qt7cBQ", "rS6pCn-wbiT_6nMg4GcuFQ",
    ),
    ("DE-LU", 2025): ("S1NbNWPaL9PDoUVHwqOicg",),
    ("FR", 2025): ("AUvsgeaOH4mLE5EywInlZw", "gO1p-Zebazg7Dj9l3UJRhw", "hjL1FEwh6xJOsTM8mgwvdQ",
                   "kSO9JD5bhvP5YKX00aPngQ", "l4jXVW9nfYF4RT1MdsXlVQ", "odPB6btw9Gnfc54rK_2WOQ"),
    ("FR", 2019): ("Ry5Sic3B7qqfGzZplJbVOg", "aBW7XE01jAulDWF499lcJQ"),
}


EARLIER = {("DE-LU", year): ("sR3ZZ-AFzHR557YeZhGN-A",) for year in (2024, 2025)}
HISTORICAL = {
    ("FR", 2018): REQUESTS["FR", 2019],
    ("FR", 2017): ("aBW7XE01jAulDWF499lcJQ",),
    ("FR", 2026): REQUESTS["FR", 2019],
}
REMAINING = {("FR", year): ("Ry5Sic3B7qqfGzZplJbVOg",) for year in (2016, 2017, 2020)}
BATCHES = {"batch-01": REQUESTS, "batch-02": EARLIER, "batch-03": HISTORICAL, "batch-04": REMAINING}


def planned(requests_by_area):
    queries = {}
    for (area, year), codes in requests_by_area.items():
        for code in codes:
            key = f"{area}-{year}-{code}"
            if area not in {"DE-LU", "FR"} or not re.fullmatch(r"[a-zA-Z0-9_-]{22}", code) or key in queries:
                raise ValueError("Invalid A80 notice request")
            queries[key] = {"documentType": "A80", "mRID": code, "BiddingZone_Domain": EIC[area],
                            "periodStart": f"{year}01010000", "periodEnd": f"{year+1}01010000"}
    return queries


def _capture(folder, key, query, token):
    row = {"source": API_URL, "request": query, "forecast_eligible": False}
    try:
        response = requests.get(API_URL, params={**query, "securityToken": token},
                                timeout=(10, 55), allow_redirects=False)
        row["http_status"] = response.status_code
        raw = response.content
        if token.encode() in raw:
            row["issue"] = "Source echoed credentials. Response withheld."
        else:
            row["sha256"] = sha256(raw).hexdigest()
            with (folder / (key + ".raw")).open("xb") as file:
                file.write(raw)
            if response.status_code != 200 or not raw.startswith(b"PK"):
                row["issue"] = "No A80 archive returned"
    except requests.RequestException as exc:
        row["issue"] = type(exc).__name__
    row["retrieved_utc"] = datetime.now(timezone.utc).isoformat()
    with (folder / (key + ".json")).open("x", encoding="utf-8") as file:
        json.dump(row, file, indent=2)
        file.write("\n")
    print(key, row.get("http_status"), row.get("issue", "saved"), flush=True)
    sleep(1)


def capture(output, queries):
    token = os.environ.get("ENTSOE_API_KEY")
    if not token:
        raise ValueError("Set ENTSOE_API_KEY for A80 acquisition")
    output.mkdir(parents=True, exist_ok=False)
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(_capture, output, key, query, token) for key, query in queries.items()]
        for task in tasks:
            task.result()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--batch", choices=BATCHES, default="batch-01")
    args = parser.parse_args()
    capture(args.output, planned(BATCHES[args.batch]))
