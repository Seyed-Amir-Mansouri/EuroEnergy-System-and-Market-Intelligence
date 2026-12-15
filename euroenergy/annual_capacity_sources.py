"""Capture the 2026 ENTSO-E annual net capacity tables separately from the A95 configuration history."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from time import sleep
from xml.etree import ElementTree

import requests

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.sources import _sha256
from euroenergy.swiss_configuration_sources import API_URL, TERMS
from euroenergy.zone_configuration import CONTROLS
from euroenergy.zone_configuration_sources import ZONES


ROOT = Path("data/raw/entsoe/priority-annual-capacity-2026")
PRODUCTS = ("A68", "A71")
COUNTRIES = ("IT", "NO", "SE", "DK")


def scope(mode):
    if mode == "controls":
        areas = {key: CONTROLS[key] for key in COUNTRIES}
    elif mode == "zones":
        areas = {z: BIDDING_ZONE_EIC[z] for z in ZONES}
    else:
        raise ValueError("Unsupported annual capacity geography")
    return {f"{area}-{doc}-2026.xml": dict(documentType=doc, processType="A33", in_Domain=code,
                                          periodStart="202512312300", periodEnd="202612312300")
            for area, code in areas.items() for doc in PRODUCTS}


def download(folder, name, params, key):
    result = dict(source=API_URL, request=params, terms=TERMS, requested_utc=datetime.now(timezone.utc).isoformat())
    try:
        response = requests.get(API_URL, params={**params, "securityToken": key}, timeout=(12, 90), allow_redirects=False)
        result.update(status=response.status_code, received_utc=datetime.now(timezone.utc).isoformat())
        raw = response.content
        if key.encode() in raw:
            result["issue"] = "Source echoed credentials. Response withheld."
        elif response.status_code != 200:
            result["issue"] = f"HTTP {response.status_code}"
        else:
            with (folder/name).open("xb") as file:
                file.write(raw)
            result.update(sha256=_sha256(folder/name), bytes=len(raw))
            document = ElementTree.fromstring(raw)
            result.update(document=document.findtext("{*}mRID"), created_utc=document.findtext("{*}createdDateTime"),
                          series=len(document.findall("{*}TimeSeries")))
            if not result["series"] or document.findtext("{*}type") != params["documentType"]:
                result["issue"] = "No matching annual capacity document"
                result["reasons"] = [s.findtext("{*}code") for s in document.findall("{*}Reason")]
    except (requests.RequestException, ElementTree.ParseError) as error:
        result.update(issue=type(error).__name__, failed_utc=datetime.now(timezone.utc).isoformat())
    return result


def acquire(output, mode, retry=None):
    key = os.environ.get("ENTSOE_API_KEY")
    if not key:
        raise ValueError("Set ENTSOE_API_KEY for annual capacity acquisition")
    tasks = scope(mode)
    prior = None
    if retry is not None:
        previous = json.loads((retry/"receipt.json").read_bytes())
        prior = _sha256(retry/"receipt.json")
        if (previous["scope"] != mode or not set(previous["files"]).issubset(tasks)
                or any(r["request"] != tasks[f] for f, r in previous["files"].items())):
            raise ValueError("Unexpected parent capture")
        tasks = {name: params for name, params in tasks.items()
                 if name in previous["files"] and retryable(previous["files"][name])}
        if not tasks:
            raise ValueError("No outstanding request to retry")
    receipt = dict(schema_version=1, scope=mode, purpose="historical_mapping", forecast_eligible=False,
                   dispatch_eligible=False, previous_receipt_sha256=prior, files={})
    output.mkdir(exist_ok=False, parents=True)
    names = list(tasks)
    with ThreadPoolExecutor(max_workers=2) as pool:
        for i in range(0, len(names), 2):
            pair = names[i:i+2]
            rows = list(pool.map(lambda name: download(output, name, tasks[name], key), pair))
            receipt["files"].update(zip(pair, rows, strict=True))
            (output/"receipt.json").write_text(json.dumps(receipt, indent=2)+"\n", encoding="utf-8", newline="\n")
            print(pair, [(r.get("status"), r.get("series"), r.get("issue")) for r in rows], flush=True)
            if any(row.get("status") in {401, 403, 429} for row in rows):
                raise ValueError("Access or rate limit. See partial receipt.")
            sleep(.5)


def retryable(row):
    return "issue" in row and (row.get("status", 0) >= 500 or row["issue"] in {
        "ConnectTimeout", "ReadTimeout", "Timeout", "ConnectionError"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("controls", "zones"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--retry", type=Path)
    acquire(**vars(parser.parse_args()))
