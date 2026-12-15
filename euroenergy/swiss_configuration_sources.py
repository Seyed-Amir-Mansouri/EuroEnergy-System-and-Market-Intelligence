"""Capture the Swiss production register and independent Swiss Federal Office of Energy locations."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from xml.etree import ElementTree

import requests

from euroenergy.entsoe_schedule import API_URL, EIC
from euroenergy.swiss_unit_sources import TERMS


ROOT = Path("data/raw/entsoe/swiss-configuration-2026")
DATES = ("2026-01-01", "2026-03-23", "2026-03-30")
GEO = "https://data.geo.admin.ch/api/stac/v0.9/collections/ch.bfe.kernkraftwerke"
SFOE = "https://api3.geo.admin.ch/rest/services/api/MapServer/ch.bfe.kernkraftwerke"
CONNECTIONS = {
    "beznau.pdf": "https://ensi.admin.ch/de/wp-content/uploads/sites/2/2012/01/stresstest-kkb_geschw.pdf",
    "beznau-review.pdf": "https://ensi.admin.ch/de/wp-content/uploads/sites/2/2021/11/Sicherheitstechnische_Stellungnahme_web.pdf",
    "gosgen.html": "https://www.kkg.ch/de/technik/unsere-anlage/dampfkraftanlage/turbosatz.html",
    "leibstadt.pdf": "https://www.kkl.ch/fileadmin/seiteninhalt/Dateien/01_Unternehmen/E_Publikationen/technische_beschreibung_kkl.pdf",
}
LEIBSTADT_REVIEW = "https://ensi.admin.ch/de/wp-content/uploads/sites/2/2011/08/ensi_gutachten_ekkbpdf.pdf"


def requests_for(day):
    return {"documentType": "A95", "businessType": "B11", "biddingZone_Domain": EIC["CH"],
            "implementation_DateAndOrTime": day}


def targets():
    yield "collection.json", GEO, {}
    yield "items.json", GEO+"/items", {}
    for value in (1, 2, 3, 4):
        yield f"site-{value}.json", SFOE+"/"+str(value), {"sr": "4326", "geometryFormat": "geojson", "lang": "en"}
    for day in DATES:
        yield f"A95-{day}.xml", API_URL, requests_for(day)


def retrieve(root, name, url, params, key):
    api = url == API_URL
    query = {**params, "securityToken": key} if api else params
    row = {"source": url, "request": params, "requested_utc": datetime.now(timezone.utc).isoformat(),
           "terms": TERMS if api else "review_provider_terms"}
    try:
        response = requests.get(url, params=query, timeout=(12, 60), allow_redirects=False)
        row.update(status=response.status_code, received_utc=datetime.now(timezone.utc).isoformat())
        raw = response.content
        if key.encode() in raw:
            row["issue"] = "Source echoed credentials. Response withheld."
        elif response.status_code != 200:
            row["issue"] = f"HTTP {response.status_code}"
        else:
            if api:
                tree = ElementTree.fromstring(raw)
                row.update(document=tree.findtext("{*}mRID"), created_utc=tree.findtext("{*}createdDateTime"),
                           series=len(tree.findall("{*}TimeSeries")))
                if not row["series"] or tree.findtext("{*}type") != "A95":
                    row["issue"] = "Missing configuration data"
                    row["reasons"] = [s.findtext("{*}code") for s in tree.findall("{*}Reason")]
            with (root/name).open("xb") as f:
                f.write(raw)
            row.update(sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
    except (requests.RequestException, ElementTree.ParseError) as error:
        row["issue"] = type(error).__name__
    return row


def acquire(output, *, connections=False, review=False, retry_leibstadt=False):
    key = os.environ.get("ENTSOE_API_KEY")
    if not key:
        raise ValueError("Set ENTSOE_API_KEY for the dated production unit register")
    output.mkdir(exist_ok=False, parents=True)
    if retry_leibstadt:
        name = "leibstadt.pdf"
        row = retrieve(output, name, CONNECTIONS[name], {}, key)
        (output/"receipt.json").write_text(json.dumps(row, indent=2)+"\n", encoding="utf-8")
        print(name, row.get("status"), row.get("issue"))
        return
    records = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_mapping", "files": {}}
    plan = ((name, url, {}) for name, url in CONNECTIONS.items()) if connections else targets()
    if review:
        plan = [("network-review.pdf", LEIBSTADT_REVIEW, {})]
    for name, url, params in plan:
        row = retrieve(output, name, url, params, key)
        records["files"][name] = row
        print(name, row.get("status"), row.get("bytes"), row.get("series"), row.get("issue"), flush=True)
        (output/"receipt.json").write_text(json.dumps(records, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--connections", action="store_true")
    group.add_argument("--review", action="store_true")
    group.add_argument("--retry-leibstadt", action="store_true")
    acquire(**vars(parser.parse_args()))
