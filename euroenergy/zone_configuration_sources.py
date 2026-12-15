"""Capture dated production and generation resources for the 18 split-market bidding zones."""

import argparse
import json
import os
from pathlib import Path
from time import sleep

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.entsoe_schedule import API_URL
from euroenergy.swiss_configuration_sources import DATES, retrieve


ROOT = Path("data/raw/entsoe/priority-configuration-2026")
ZONES = ("NO1", "NO2", "NO3", "NO4", "NO5", "SE1", "SE2", "SE3", "SE4", "DK1", "DK2",
         "IT-North", "IT-Centre-North", "IT-Centre-South", "IT-South", "IT-Calabria", "IT-Sicily", "IT-Sardinia")


def queries():
    for zone in ZONES:
        for day in DATES:
            params = {"documentType": "A95", "businessType": "B11", "biddingZone_Domain": BIDDING_ZONE_EIC[zone],
                      "implementation_DateAndOrTime": day}
            yield zone, day, f"{zone}-A95-{day}.xml", params


def acquire(output, retry_from=None):
    key = os.environ.get("ENTSOE_API_KEY")
    if not key:
        raise ValueError("Set ENTSOE_API_KEY for the ENTSO-E configuration register")
    planned = list(queries())
    if retry_from is not None:
        files = json.loads((retry_from/"receipt.json").read_bytes())["files"]
        if set(files) != {item[2] for item in planned}:
            raise ValueError("Check that all requests were attempted before retrying")
        planned = [item for item in planned if "issue" in files[item[2]]]
        if not planned:
            raise ValueError("No outstanding request failures")
    output.mkdir(exist_ok=False, parents=True)
    records = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_mapping", "files": {}}
    for zone, day, name, params in planned:
        row = retrieve(output, name, API_URL, params, key)
        records["files"][name] = row
        print(zone, day, row.get("status"), row.get("series"), row.get("issue"), flush=True)
        (output/"receipt.json").write_text(json.dumps(records, indent=2)+"\n", encoding="utf-8")
        if row.get("status") in {401, 403, 429}:
            raise ValueError("Access or rate limit. See partial receipt.")
        sleep(0.5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--retry-from", type=Path)
    acquire(**vars(parser.parse_args()))
