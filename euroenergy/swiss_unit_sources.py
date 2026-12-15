"""Preserve Swiss unit generation documents and operator evidence for March 2026."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path

import pandas as pd
import requests

from euroenergy.entsoe_schedule import API_URL, EIC
from euroenergy.zonal_inputs import _capture_zonal_documents


ROOT = Path("data/raw/entsoe/swiss-units-202603")
KKG = "https://www.kkg.ch/de/uns/medienmitteilungen/"
PAGES = {
    "restart.html": KKG + "kkg-stromproduktion-aufgenommen-755.html",
    "march.html": KKG + "betriebsverlauf-maerz-756.html",
    "rating.html": "https://api3.geo.admin.ch/rest/services/api/MapServer/ch.bfe.kernkraftwerke/2/extendedHtmlPopup?lang=en",
}
DAYS = pd.date_range("2026-03-01", "2026-04-01", tz="Europe/Zurich")
TERMS = "https://www.entsoe.eu/data/transparency-platform/"


def queries():
    for start, end in zip(DAYS[:-1], DAYS[1:], strict=True):
        yield "A73-CH-" + start.strftime("%Y%m%d"), {
            "documentType": "A73", "processType": "A16", "in_Domain": EIC["CH"], "psrType": "B14",
            "periodStart": start.tz_convert("UTC").strftime("%Y%m%d%H%M"),
            "periodEnd": end.tz_convert("UTC").strftime("%Y%m%d%H%M"),
        }


def acquire(output, *, sample=False):
    key = os.environ.get("ENTSOE_API_KEY")
    if not key:
        raise ValueError("Set ENTSOE_API_KEY for Swiss unit generation")
    output.mkdir(exist_ok=False, parents=True)
    records = {"schema_version": 1, "source": API_URL, "terms": TERMS,
               "usage": "validation_only", "forecast_eligible": False, "files": {}, "operator": {}}
    for name, url in PAGES.items():
        row = {"url": url, "requested_utc": datetime.now(timezone.utc).isoformat(), "terms": "review_provider_terms"}
        try:
            response = requests.get(url, timeout=(10, 40), allow_redirects=False)
            row.update(status=response.status_code, received_utc=datetime.now(timezone.utc).isoformat())
            if response.status_code == 200:
                (output / name).write_bytes(response.content)
                row["sha256"] = hashlib.sha256(response.content).hexdigest()
            else:
                row["issue"] = f"HTTP {response.status_code}"
        except requests.RequestException as error:
            row["issue"] = type(error).__name__
        records["operator"][name] = row
        print(name, row.get("status"), row.get("issue"), flush=True)
        (output / "source-receipt.json").write_text(json.dumps(records, indent=2)+"\n", encoding="utf-8")
    daily = list(queries())
    _capture_zonal_documents(daily[22:23] if sample else daily, output, records, key)
    for name, row in records["files"].items():
        print(name, row.get("http_status"), row.get("issue"), row.get("native_resolutions"), row.get("reasons"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sample", action="store_true")
    acquire(**vars(parser.parse_args()))
