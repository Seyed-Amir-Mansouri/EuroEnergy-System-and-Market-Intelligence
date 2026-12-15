"""Retry only failed zonal requests in a separate archive with verifiable source lineage."""

import argparse
import json
import os
from pathlib import Path

from euroenergy.entsoe_evidence import _checked_xml, _utc
from euroenergy.entsoe_schedule import API_URL
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import _capture_zonal_documents, _queries, read_registry


RECORD = "source-receipt.json"


def _failure_bound(row):
    # Legacy timeouts recorded only the start. Do not invent a response time.
    if row.get("issue") in {"ReadTimeout", "ConnectTimeout"} and "http_status" not in row:
        return _utc(row.get("failed_utc", row["requested_utc"]))
    return _utc(row["retrieved_utc"])


def inspect(registry, folder):
    spec, fingerprint = read_registry(registry)
    path = folder / RECORD
    original = json.loads(path.read_bytes())
    queries = dict(_queries(spec))
    if (original["schema_version"] != 1 or original["registry_sha256"] != fingerprint
            or original["source"] != API_URL or original["usage"] != "historical_reconstruction"
            or original["source_publication_history_verified"] is not False
            or (original["start_utc"], original["end_exclusive_utc"]) !=
               (spec["valid_from_utc"], spec["valid_to_utc"])
            or set(original["files"]) != set(queries)):
        raise ValueError("Incomplete zonal acquisition or unmatched geography")
    retry = {}
    for key, q in queries.items():
        row = original["files"][key]
        if row["request"] != q or _utc(row["requested_utc"]) > _failure_bound(row):
            raise ValueError("Unmatched original query or invalid receipt clock")
        if "issue" in row:
            status = row.get("http_status")
            transient = (type(status) is int and (status in (408, 429) or 500 <= status < 600)
                         and row["issue"] == f"HTTP {status}")
            timeout = (row["issue"] in {"ReadTimeout", "ConnectTimeout"}
                       and set(row) <= {"request", "requested_utc", "failed_utc", "issue"})
            if "sha256" in row or (folder/(key+".xml")).exists() or not (transient or timeout):
                raise ValueError("Source returned a document or a permanent failure. Review it separately.")
            retry[key] = q
        else:
            _checked_xml(folder, key, q, row)
            if _utc(row["created_utc"]) > _utc(row["retrieved_utc"]):
                raise ValueError(f"Zonal document created after retrieval for {key}")
    return original, _sha256(path), retry


def lineage(original, fingerprint, retry):
    return {"parent_receipt_sha256": fingerprint, "repeated_requests": sorted(retry),
            "original_failures": {k: original["files"][k] for k in retry}}


def verify(registry, source, output, *, require_complete=True):
    original, fingerprint, retry = inspect(registry, source)
    current, result_sha, missing = inspect(registry, output)
    if (not retry or current.get("retry") != lineage(original, fingerprint, retry)
            or {k: v for k, v in current.items() if k not in ("retry", "files")}
            != {k: v for k, v in original.items() if k not in ("retry", "files")}):
        raise ValueError("Missing or incorrect retry history")
    for key, row in original["files"].items():
        new = current["files"][key]
        if key not in retry and row != new:
            raise ValueError(f"Unchanged source was replaced for {key}")
        if key in retry and _utc(new["requested_utc"]) <= _failure_bound(row):
            raise ValueError("Retry predates original failure")
    if require_complete and missing:
        raise ValueError(f"Zonal retry still incomplete for {sorted(missing)}")
    return {"receipt_sha256": result_sha, **current["retry"]}


def verify_chain(registry, source, retries):
    """Check all ancestors, including any intermediate captures with transient failures."""
    retries = list(retries)
    if not retries:
        raise ValueError("An explicit retry sequence is required")
    history = []
    for i, folder in enumerate(retries):
        history.append(verify(registry, source, folder, require_complete=i == len(retries)-1))
        source = folder
    return history


def acquire(registry, source, output):
    token = os.environ.get("ENTSOE_API_KEY")
    if not token:
        raise ValueError("Set ENTSOE_API_KEY for zonal retries")
    original, fingerprint, retry = inspect(registry, source)
    if not retry:
        raise ValueError("No transient failures to retry")
    output.mkdir(parents=True, exist_ok=False)
    keep = {k: v for k, v in original["files"].items() if k not in retry}
    for key in keep:
        name = key+".xml"
        with (output / name).open("xb") as f:
            f.write((source / name).read_bytes())
    manifest = {**original, "files": keep, "retry": lineage(original, fingerprint, retry)}
    _capture_zonal_documents(retry.items(), output, manifest, token)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("registry", "source", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--acquire", action="store_true")
    args = parser.parse_args()
    if args.acquire:
        acquire(args.registry, args.source, args.output)
    print(json.dumps(verify(args.registry, args.source, args.output), indent=2))
