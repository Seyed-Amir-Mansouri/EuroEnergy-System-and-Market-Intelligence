"""Preserve French unit generation and resource registers for the March network check."""

import argparse
import json
import os
from pathlib import Path

import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.entsoe_schedule import API_URL
from euroenergy.swiss_configuration_sources import retrieve
from euroenergy.swiss_unit_sources import TERMS
from euroenergy.zonal_inputs import _capture_zonal_documents


ROOT = Path("data/raw/entsoe/fr-march-unit-check")
DATES = ("2026-03-23", "2026-03-30")
DAYS = pd.date_range("2026-03-23", "2026-03-31", tz="Europe/Paris")


def queries():
    for start, stop in zip(DAYS[:-1], DAYS[1:], strict=True):
        yield "A73-FR-"+start.strftime("%Y%m%d"), {
            "documentType": "A73", "processType": "A16", "psrType": "B14", "in_Domain": BIDDING_ZONE_EIC["FR"],
            "periodStart": start.tz_convert("UTC").strftime("%Y%m%d%H%M"),
            "periodEnd": stop.tz_convert("UTC").strftime("%Y%m%d%H%M"),
        }


def registers():
    for day in DATES:
        yield "A95-FR-"+day+".xml", {"documentType": "A95", "businessType": "B11",
                                    "biddingZone_Domain": BIDDING_ZONE_EIC["FR"],
                                    "implementation_DateAndOrTime": day}


def acquire(output):
    key = os.environ.get("ENTSOE_API_KEY")
    if not key:
        raise ValueError("Set ENTSOE_API_KEY for the French resource check")
    output.mkdir(exist_ok=False, parents=True)
    records = {"schema_version": 1, "source": API_URL, "terms": TERMS,
               "usage": "validation_only", "forecast_eligible": False, "files": {}, "registers": {}}
    for name, params in registers():
        row = retrieve(output, name, API_URL, params, key)
        records["registers"][name] = row
        print(name, row.get("status"), row.get("series"), row.get("issue"), flush=True)
        (output/"source-receipt.json").write_text(json.dumps(records, indent=2)+"\n", encoding="utf-8")
        if row.get("status") in {401, 403, 429}:
            raise ValueError("Access or rate limit. See partial receipt.")
    _capture_zonal_documents(list(queries()), output, records, key)
    for name, row in records["files"].items():
        print(name, row.get("http_status"), row.get("issue"), row.get("native_resolutions"), row.get("reasons"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    acquire(**vars(parser.parse_args()))
