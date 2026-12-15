"""Retrieve retrospective zonal production for the March Italian market study."""

import argparse
import json
import os
from pathlib import Path

from euroenergy.entsoe_schedule import API_URL
from euroenergy.swiss_unit_sources import TERMS
from euroenergy.zonal_inputs import _capture_zonal_documents, _queries, read_registry


ROOT = Path("data/raw/entsoe/italy-zonal-generation-202603")
REGISTRY = Path("data/italy-market-march-2026.json")


def queries(*, include_load=False):
    spec, fingerprint = read_registry(REGISTRY)
    kinds = ("A75", "A65") if include_load else ("A75",)
    return [(name, params) for name, params in _queries(spec) if params["documentType"] in kinds], fingerprint


def acquire(output, retry_from=None, include_load=False):
    key = os.environ.get("ENTSOE_API_KEY")
    if not key:
        raise ValueError("Set ENTSOE_API_KEY for A75 actual generation")
    jobs, fingerprint = queries(include_load=include_load)
    if retry_from is not None:
        files = json.loads((retry_from/"source-receipt.json").read_bytes())["files"]
        jobs = [(name, spec) for name, spec in jobs if name not in files or "issue" in files[name]]
        if not jobs:
            raise ValueError("No outstanding request failures")
    output.mkdir(parents=True, exist_ok=False)
    report = {"schema_version": 1, "source": API_URL, "terms": TERMS, "registry_sha256": fingerprint,
              "usage": "historical_reconstruction", "forecast_eligible": False, "files": {}}
    _capture_zonal_documents(jobs, output, report, key)
    for name, row in report["files"].items():
        print(name, row.get("http_status"), row.get("issue"), row.get("native_resolutions"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--retry-from", type=Path)
    parser.add_argument("--include-load", action="store_true")
    acquire(**vars(parser.parse_args()))
