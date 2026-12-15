"""Preserve a dated alternative European grid and the operator descriptions for BG to GR."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import requests


ZENODO = "https://zenodo.org/records/18619025"
CHECKSUMS = {
    "buses.csv": "031c30f04dc24e99210b3f5ad8a01c94",
    "converters.csv": "fe13a4f336fdc273c808cdfc485b4753",
    "lines.csv": "04d1e7cb33835de9c7d8be4716c6a8bf",
    "links.csv": "2ddd515a30cfc19205e6681def579fbd",
    "transformers.csv": "b6730b52097d2691d49231bdd53c7bd4",
}
OPERATOR = {
    "project.html": "https://www.admie.gr/en/node/1312",
    "energized.html": "https://www.admie.gr/en/kentro-typoy/press-releases/new-greece-bulgaria-electrical-interconnection-has-been-completed",
}


def urls():
    return {**{k: f"{ZENODO}/files/{k}?download=1" for k in CHECKSUMS}, **OPERATOR}


def acquire(output):
    output.mkdir(exist_ok=False, parents=True)
    records = {}
    report = {"schema_version": 1, "network": "PyPSA-Eur OpenStreetMap version 0.7", "date_published": "2026-02-12",
              "doi": "10.5281/zenodo.18619025", "usage": "historical_topology_check", "files": records}
    for name, url in urls().items():
        row = {"url": url, "requested_utc": datetime.now(timezone.utc).isoformat(),
               "terms": "ODbL-1.0" if name in CHECKSUMS else "review_provider_terms"}
        try:
            r = requests.get(url, timeout=(12, 100))
            row.update(status=r.status_code, received_utc=datetime.now(timezone.utc).isoformat(),
                       last_modified=r.headers.get("Last-Modified"), resolved_url=r.url)
            r.raise_for_status()
            if name in CHECKSUMS and hashlib.md5(r.content, usedforsecurity=False).hexdigest() != CHECKSUMS[name]:
                row["issue"] = "Source MD5 differs from the Zenodo release"
            else:
                (output / name).write_bytes(r.content)
                row.update(sha256=hashlib.sha256(r.content).hexdigest(), bytes=len(r.content))
        except requests.RequestException as exc:
            row["issue"] = type(exc).__name__
        records[name] = row
        print(name, row.get("status"), row.get("bytes"), row.get("issue"), flush=True)
        (output / "source-receipt.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acquire", type=Path, required=True)
    acquire(parser.parse_args().acquire)
