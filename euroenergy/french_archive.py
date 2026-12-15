"""Acquire and verify INSEE boundary resources and the March 2026 RTE regional panel."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from euroenergy.rte_lines import CATALOG
from euroenergy.sources import _session, _sha256


DEFAULT = Path("data/raw/pilot-unit-registry/rte/regional-2026-03")
CATALOGUE = "https://www.data.gouv.fr/api/1/datasets/contours-administratifs/"
ADMIN = "https://contours-administratifs.s3.rbx.io.cloud.ovh.net/2026/geojson/"
SHAPES = {
    "regions-5m": "2ccd33af-dc2c-416e-8755-073c740f87ec",
    "communes-5m": "78a4cc52-8f34-4cf4-9a98-e9a207a7d9cf",
    "communes-100m": "9509ed86-668a-4131-b6e9-142bdc3eb0ec",
}
SERIES = "eco2mix-regional-cons-def"
RTE = CATALOG + SERIES
QUERY = {"where": "date_heure >= date'2026-03-16T00:00:00Z' and date_heure < date'2026-03-30T00:00:00Z'",
         "order_by": "date_heure asc, code_insee_region asc", "timezone": "UTC"}
SOURCES = {"rte.json": (RTE, {}), "regional.csv": (RTE + "/exports/csv", QUERY),
           "boundaries.json": (CATALOGUE, {})} | {
    f"{key}.geojson.gz": (ADMIN + key + ".geojson.gz", {}) for key in SHAPES
}


def capture(output):
    output.mkdir(parents=True, exist_ok=False)
    report = {"schema_version": 1, "forecast_eligible": False, "records": {}}
    with _session() as session:
        for name, (url, params) in SOURCES.items():
            dest = output / name
            print("Fetching", name, flush=True)
            resp = session.get(url, params=params, timeout=100, allow_redirects=False)
            dest.write_bytes(resp.content)
            report["records"][name] = {
                "url": url, "params": params, "retrieved_utc": datetime.now(timezone.utc).isoformat(),
                "status": resp.status_code, "last_modified": resp.headers.get("Last-Modified"),
                "etag": resp.headers.get("ETag"), "sha256": _sha256(dest), "bytes": dest.stat().st_size,
            }
            (output / "receipt.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            print(resp.status_code, dest.stat().st_size, flush=True)


def verify(folder):
    receipt = json.loads((folder / "receipt.json").read_bytes())
    entries = receipt["records"]
    if (receipt["schema_version"] != 1 or receipt["forecast_eligible"] is not False
            or set(entries) != set(SOURCES)):
        raise ValueError("Incomplete French geographical or demand inventory")
    for name, (url, params) in SOURCES.items():
        path, entry = folder / name, entries[name]
        if (entry["status"] != 200 or entry["url"] != url or entry["params"] != params
                or entry["bytes"] != path.stat().st_size or entry["sha256"] != _sha256(path)
                or datetime.fromisoformat(entry["retrieved_utc"]).tzinfo is None):
            raise ValueError(f"Unverified archive member {name}")
    catalog = json.loads((folder / "boundaries.json").read_bytes())
    if catalog["id"] != "683424e996857155175d4f68" or catalog["license"] != "odc-odbl":
        raise ValueError("Unexpected administrative geography source or licence")
    for key, uid in SHAPES.items():
        rows = [r for r in catalog["resources"] if r["id"] == uid]
        name = f"{key}.geojson.gz"
        if len(rows) != 1 or rows[0]["url"] != SOURCES[name][0] or rows[0]["filesize"] != entries[name]["bytes"]:
            raise ValueError(f"Different administrative resource for {key}")
    doc = json.loads((folder / "rte.json").read_bytes())
    info = doc["metas"]["default"]
    fields = {f["name"]: f for f in doc["fields"]}
    if (doc["dataset_id"] != SERIES or info["publisher"] != "RTE"
            or info["license"] != "Licence Ouverte v2.0 (Etalab)" or "demi-heure" not in info["description"]
            or "importateur si positif" not in fields["ech_physiques"]["description"]
            or any("(MW)" not in fields[f]["label"] for f in (
                "consommation", "thermique", "nucleaire", "hydraulique", "solaire", "eolien",
                "pompage", "bioenergies", "ech_physiques"))):
        raise ValueError("Unexpected regional data licence, cadence, units or exchange direction")
    return entries


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=DEFAULT)
    parser.add_argument("--acquire", action="store_true")
    args = parser.parse_args()
    if args.acquire:
        capture(args.folder)
    print("Verified", len(verify(args.folder)), "French archive files")
