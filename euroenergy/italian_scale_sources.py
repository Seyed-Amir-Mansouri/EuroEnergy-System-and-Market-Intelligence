"""Preserve Terna's year-end generation benchmarks for a scale check of Italian A95 filings."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

import requests

from euroenergy.sources import _sha256
from euroenergy.terna import SITE, SOURCE


ROOT = Path("data/raw/terna/annual-2025")
PUBLICATION = "https://www.terna.it/it/sistema-elettrico/statistiche/pubblicazioni-statistiche"
PDF = "https://download.terna.it/terna/03_IMPIANTI%20DI%20GENERAZIONE_8df305a81b289bb.pdf"
QUERY = dict(f="xlsx", filterDataset="GenerationPlants", filterYear="2025", orderByColumn="Anno",
             orderByDir="desc", db="dati", pageSize="120000")
FILES = {"GenerationPlants.xlsx": (SOURCE, QUERY, b"PK"), "plants.pdf": (PDF, {}, b"%PDF")}


def acquire(output):
    output.mkdir(exist_ok=False, parents=True)
    evidence = dict(schema_version=1, forecast_eligible=False, dispatch_eligible=False, reference_date="2025-12-31",
                    purpose="registered_capacity_scale", terms="review_provider_terms", publisher=PUBLICATION, files={})
    for name, (url, params, prefix) in FILES.items():
        row = dict(source=url, parameters=params, requested_utc=datetime.now(timezone.utc).isoformat())
        try:
            response = requests.get(url, params=params, headers={"Referer": SITE}, timeout=(15, 120), allow_redirects=False)
            row.update(status=response.status_code, received_utc=datetime.now(timezone.utc).isoformat(),
                       last_modified=response.headers.get("Last-Modified"))
            if response.status_code != 200:
                row["issue"] = f"HTTP {response.status_code}"
            elif not response.content.startswith(prefix):
                row["issue"] = "Unexpected file format"
            else:
                with (output/name).open("xb") as file:
                    file.write(response.content)
                row.update(sha256=_sha256(output/name), bytes=len(response.content))
        except requests.RequestException as exc:
            row.update(issue=type(exc).__name__, failed_utc=datetime.now(timezone.utc).isoformat())
        evidence["files"][name] = row
        (output/"receipt.json").write_text(json.dumps(evidence, indent=2)+"\n", encoding="utf-8", newline="\n")
        print(name, row.get("status"), row.get("bytes"), row.get("issue"), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    acquire(parser.parse_args().output)
