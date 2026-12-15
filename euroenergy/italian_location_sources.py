"""Preserve Italian administrative evidence for candidate generator locations."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from zipfile import is_zipfile

import requests

from euroenergy.sources import _sha256


ROOT = Path("data/raw/istat/administrative-2026")
TERMS = "https://www.istat.it/note-legali/"
BASE = "https://www.istat.it/"
SHAPES = BASE+"storage/cartografia/confini_amministrativi/"
SOURCES = {
    "municipalities.xlsx": BASE+"storage/codici-unita-amministrative/Elenco-comuni-italiani.xlsx",
    "sardinia.zip": BASE+"wp-content/uploads/2024/09/Codici-statistici-e-denominazioni-delle-unita-amministrative-della-Sardegna.zip",
    "generalized.zip": SHAPES+"generalizzati/2026/Limiti01012026_g.zip",
    "detailed.zip": SHAPES+"non_generalizzati/2026/Limiti01012026.zip",
}


def acquire(output):
    output.mkdir(exist_ok=False, parents=True)
    records = dict(schema_version=1, publisher="Istat", terms=TERMS, licence="CC-BY-4.0", files={},
                   forecast_eligible=False, purpose="geographic_candidates")
    for name, url in SOURCES.items():
        row = dict(url=url, requested_utc=datetime.now(timezone.utc).isoformat())
        path = output/name
        try:
            with requests.get(url, timeout=(15, 120), stream=True, allow_redirects=False) as response:
                row.update(status=response.status_code, last_modified=response.headers.get("Last-Modified"))
                if response.status_code == 200:
                    with path.open("xb") as file:
                        for chunk in response.iter_content(2**20):
                            file.write(chunk)
                    row["received_utc"] = datetime.now(timezone.utc).isoformat()
                    row.update(bytes=path.stat().st_size, sha256=_sha256(path))
                    if not is_zipfile(path):
                        row["issue"] = "Expected ZIP or XLSX"
                else:
                    row["issue"] = f"HTTP {response.status_code}"
        except requests.RequestException as exc:
            row["issue"] = type(exc).__name__
        if "issue" in row:
            row["failed_utc"] = datetime.now(timezone.utc).isoformat()
        records["files"][name] = row
        (output/"receipt.json").write_text(json.dumps(records, indent=2)+"\n", encoding="utf-8", newline="\n")
        print(name, row.get("status"), row.get("bytes"), row.get("issue"), flush=True)
        if row.get("status") in {401, 403, 429}:
            break


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    acquire(parser.parse_args().output)
