"""Fetch the pinned public sources for the March Norwegian spatial sensitivity."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import requests

from euroenergy.norwegian_assets import (
    DOCUMENT_HASH, MODEL_HASH, OSM_ELEMENTS, PLANNING_ARCHIVES, STATION_API, STATION_DOCUMENT, STATION_FEATURES,
    WORKBOOK, _fingerprint, _registry,
)
from euroenergy.norwegian_demand import GEOGRAPHY, METER_HASH, PRODUCT
from euroenergy.sources import _sha256


PLANNING_ROOT = "https://2026-data.entsos-tyndp-scenarios.eu/input/model-input/national-trends/"
OSM = "https://api.openstreetmap.org/api/0.6/relation/7805329/3.json"
FIELDS = ("objectid,vannkraftverknr,vannkraftverknavn,vannkraftverktype,status,idriftsattaar,maksytelse_mw,"
          "bruttofallhoyde_m,energiekvivalent_kwh_m3,kommunenummer,vassdragsnr,nedstromvannkraftverknr")


def _save(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(content)


def _write_receipt(path, record):
    _save(path, (json.dumps(record, indent=2, allow_nan=False) + "\n").encode())


def _fetch(url, params=None):
    response = requests.get(url, params=params, timeout=(15, 120), allow_redirects=False)
    if response.status_code != 200:
        raise ValueError(f"{url} returned HTTP {response.status_code}")
    content = response.content
    return content, {
        "url": response.url, "effective_url": response.url, "status": 200,
        "retrieved_utc": datetime.now(timezone.utc).isoformat(),
        "last_modified": response.headers.get("Last-Modified"), "bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
    }


def _static(path, url, expected, kind="document"):
    receipt = (path.parent / "source-receipt.json" if kind in ("workbook", "elhub")
               else path.with_name(path.name + ".receipt.json"))
    if path.exists():
        if _sha256(path) != expected or (kind != "planning" and not receipt.is_file()):
            raise ValueError(f"Incomplete or changed archive at {path}")
        return
    if receipt.exists():
        raise ValueError(f"Existing receipt without {path.name}. Use a separate input directory.")
    content, record = _fetch(url)
    if record["sha256"] != expected:
        raise ValueError(f"The published {path.name} differs from the studied vintage")
    if kind == "workbook":
        record["http_status"] = record["status"]
    if kind == "elhub":
        record = {"catalog": "https://elhub.no/data-og-innsikt/datakatalog", "license": "CC BY 4.0",
                  "delivery_month": "2026-03", "retrieved_utc": record["retrieved_utc"],
                  "records": [{"dataset": PRODUCT, "file": path.name, "bytes": record["bytes"],
                               "sha256": expected, "attempts": [record]}]}
    _save(path, content)
    _write_receipt(receipt, record)


def _stations(folder):
    receipt = folder / "source-receipt.json"
    if receipt.exists():
        _registry(folder)
        return
    downloads = {}

    def query(name, **params):
        content, info = _fetch(STATION_API + "/query", {"f": "json", **params})
        downloads[name] = content
        return json.loads(content), dict(info, file=name, http_status=info["status"])

    params = dict(where="1=1", returnIdsOnly="true")
    first, enumeration = query("object-ids.json", **params)
    identifiers = sorted(first["objectIds"])
    features, batches = [], []
    for i in range(0, len(identifiers), 400):
        data, info = query(f"plants-{i//400+1:02}.json", objectIds=",".join(map(str, identifiers[i:i+400])),
                           outFields=FIELDS, returnGeometry="true", outSR=4326, orderByFields="objectid")
        if data["spatialReference"]["wkid"] != 4326:
            raise ValueError("The station service returned unexpected coordinates")
        features.extend(data["features"])
        batches.append(dict(info, records=len(data["features"])))
    last, recheck = query("object-ids-recheck.json", **params)
    if (identifiers != sorted(last["objectIds"]) or _fingerprint(features) != STATION_FEATURES
            or sorted(f["attributes"]["objectid"] for f in features) != identifiers):
        raise ValueError("NVE station snapshot differs from the archived 14 December 2026 records")
    for name, content in downloads.items():
        _save(folder / name, content)
    _write_receipt(receipt, {
        "publisher": "NVE", "layer": STATION_API, "records": len(identifiers), "crs": "EPSG:4326",
        "retrieved_utc": recheck["retrieved_utc"], "enumeration": enumeration,
        "enumeration_recheck": recheck, "batches": batches,
    })


def acquire(root):
    raw = Path(root) / "raw"
    model = raw / "nve/nordic-hydropower-model"
    geometry = model / "plant-geometry"
    for name, (url, digest) in GEOGRAPHY.items():
        _static(raw / "kartverket/march-2026" / name, url, digest)
    for name, digest in PLANNING_ARCHIVES.items():
        _static(raw / "tyndp-2026" / name, PLANNING_ROOT + name, digest, "planning")
    name = PRODUCT + "-all-en-2026-03-00.csv"
    _static(raw / "elhub/march-2026" / name, f"https://data.elhub.no/download/{PRODUCT}/2026/{name}",
            METER_HASH, "elhub")
    _static(model / "nettside_2025.zip", WORKBOOK, MODEL_HASH, "workbook")
    _static(geometry / "statnett-mauranger-station.pdf", STATION_DOCUMENT, DOCUMENT_HASH)
    osm = geometry / "osm-mauranger-grid-relation-7805329.json"
    if osm.exists():
        content = osm.read_bytes()
    else:
        content, record = _fetch(OSM)
    if _fingerprint(json.loads(content)["elements"]) != OSM_ELEMENTS:
        raise ValueError("OSM relation 7805329 differs from version 3")
    if not osm.exists():
        _save(osm, content)
        _write_receipt(osm.with_suffix(".json.receipt.json"), record)
    _stations(geometry)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default="data")
    try:
        acquire(parser.parse_args().root)
    except (OSError, KeyError, ValueError, requests.RequestException) as error:
        parser.exit(1, f"{error}\n")
