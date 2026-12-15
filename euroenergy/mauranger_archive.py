"""Repeat the 14 Mauranger JAO queries, keeping each response and revision separate."""

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np

from euroenergy.mauranger_limit import ARCHIVE, RECEIPT_SHA256, SOURCE, STUDY, _base_cases, load_limits
from euroenergy.sources import _session


def _check(raw, timeline):
    obj = json.loads(raw)
    if (obj["rejected"] or obj["skip"] != 0 or len(obj["data"]) != obj["totalRowsWithFilter"]
            or obj["appliedFilter"]["cnecName"] != "Mauranger" or not obj["lastModifiedOn"]):
        raise ValueError("Incomplete or unexpected JAO response")
    return obj["lastModifiedOn"], _base_cases(obj["data"], timeline)


def pinned_receipt():
    # The original capture wrote CRLF. Normalize only Git's text checkout convention.
    raw = Path("data/mauranger-march-2026-receipt.json").read_text(encoding="utf-8").replace("\n", "\r\n").encode()
    if hashlib.sha256(raw).hexdigest() != RECEIPT_SHA256:
        raise ValueError("Unreviewed JAO query or archive digest")
    return raw


def capture(output, *, restore=False):
    pinned = pinned_receipt()
    original = json.loads(pinned)
    previous = None if restore else load_limits()
    output.mkdir(parents=True, exist_ok=False)
    report = {
        "schema_version": 1, "source": SOURCE, "prior_receipt_sha256": RECEIPT_SHA256,
        "product": "day_ahead_base_case_terminal_fmax", "native_unit": "MW", "native_resolution_minutes": 15,
        "licence": "unverified", "use": "local_audit", "forecast_eligible": False, "batches": [],
    }
    with _session() as session:
        for i, old in enumerate(original["requests"]):
            timeline = STUDY[48*i:48*(i+1)]
            entry = {key: old[key] for key in ("request", "start_utc", "end_exclusive_utc")}
            entry.update(prior_sha256=old["sha256"], prior_last_modified_utc=old["response_last_modified_utc"])
            try:
                reply = session.get(SOURCE, params=entry["request"], allow_redirects=False, timeout=(12, 45))
                entry.update(http_status=reply.status_code, retrieved_utc=datetime.now(timezone.utc).isoformat())
                if reply.status_code != 200:
                    raise ValueError(f"HTTP {reply.status_code}")
                data = reply.content
                filename = f"mauranger-{timeline[0]:%Y%m%dT%H%MZ}.json.gz"
                (output / filename).write_bytes(gzip.compress(data, mtime=0))
                entry.update(file=filename, sha256=hashlib.sha256(data).hexdigest())
                modified, values = _check(data, timeline)
                if restore and entry["sha256"] != old["sha256"]:
                    raise ValueError("The live response differs from the original capture")
                entry.update(last_modified_utc=modified, quarters=len(values),
                             changed_quarters=0 if restore else int(np.count_nonzero(values != previous[48*i:48*(i+1)])))
            except (OSError, KeyError, TypeError, ValueError) as exc:
                entry.update(issue=f"{type(exc).__name__}: {exc}", checked_utc=datetime.now(timezone.utc).isoformat())
            report["batches"].append(entry)
            print(entry["start_utc"], entry.get("issue", "verified"), flush=True)
            (output / "repeat.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    if restore and not any("issue" in entry for entry in report["batches"]):
        (output / "archive-receipt.json").write_bytes(pinned)
        load_limits(output)
    return report


def verify_repeat(output):
    """Recompute value and payload differences from saved source bytes without making requests."""
    previous = load_limits(output if (output / "archive-receipt.json").exists() else ARCHIVE)
    original = json.loads(pinned_receipt())
    report = json.loads((output / "repeat.json").read_bytes())
    if (report["source"] != SOURCE or report["prior_receipt_sha256"] != RECEIPT_SHA256
            or report["forecast_eligible"] is not False or len(report["batches"]) != len(original["requests"])):
        raise ValueError("Incomplete JAO repeat audit")
    changed, unchanged, versions = 0, 0, 0
    for i, (entry, old) in enumerate(zip(report["batches"], original["requests"], strict=True)):
        timeline = STUDY[48*i:48*(i+1)]
        if (entry.get("issue") or entry["http_status"] != 200 or entry["prior_sha256"] != old["sha256"]
                or entry["file"] != f"mauranger-{timeline[0]:%Y%m%dT%H%MZ}.json.gz"
                or any(entry[k] != old[k] for k in ("request", "start_utc", "end_exclusive_utc"))):
            raise ValueError("Invalid JAO repeat request")
        data = gzip.decompress((output / entry["file"]).read_bytes())
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError("JAO repeat checksum mismatch")
        modified, values = _check(data, timeline)
        difference = int(np.count_nonzero(values != previous[48*i:48*(i+1)]))
        if (modified != entry["last_modified_utc"] or entry["quarters"] != len(values)
                or difference != entry["changed_quarters"] or entry["prior_last_modified_utc"] != old["response_last_modified_utc"]
                or datetime.fromisoformat(entry["retrieved_utc"]) < datetime.fromisoformat(original["retrieved_utc"])):
            raise ValueError("JAO source version or value discrepancy")
        changed += difference
        unchanged += int(entry["sha256"] == old["sha256"])
        versions += int(modified == old["response_last_modified_utc"])
    return {"quarters": len(STUDY), "changed_fmax_quarters": changed, "identical_responses": unchanged,
            "identical_source_modification_times": versions, "batches": len(report["batches"]),
            "first_retrieved_utc": report["batches"][0]["retrieved_utc"],
            "last_retrieved_utc": report["batches"][-1]["retrieved_utc"],
            "repeat_receipt_sha256": hashlib.sha256((output / "repeat.json").read_bytes()).hexdigest(),
            "response_sha256": [entry["sha256"] for entry in report["batches"]]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--restore", action="store_true", help="Require every live response to match the pinned bytes")
    mode.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if not args.verify_only:
        receipt = capture(args.output, restore=args.restore)
        if any("issue" in entry for entry in receipt["batches"]):
            raise SystemExit("Some Mauranger queries could not be verified. See repeat.json")
    print(json.dumps(verify_repeat(args.output), indent=2))
