"""Audit Nordic constraints and archive integrity without computing any outcome comparisons."""

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from euroenergy.nordic_archive import PRODUCTS, ROOT, SOURCE, batches, read
from euroenergy.nordic_domain import BORDERS, COORDS, load_domain
from euroenergy.nordic_plan import NORDIC_SHA256, read_nordic_plan
from euroenergy.sources import _sha256


ARCHIVE = Path("raw/jao/nordic-independent-2026")


def _inventory(folder, window, kind):
    receipts, failures = [], []
    for (name, query), (receipt, rows) in zip(batches(kind, window=window), read(folder, kind, window=window),
                                              strict=True):
        if receipt["parameters"] != query["parameters"]:
            raise ValueError("JAO receipt not in requested order")
        receipts.append({
            "from": query["parameters"]["FromUtc"], "to": query["parameters"]["ToUtc"],
            "sha256": receipt["sha256"], "receipt_sha256": _sha256(folder / kind / f"{name}.json"),
            "rows": len(rows), "last_modified": receipt["last_modified_utc"],
            "retrieved_utc": receipt["retrieved_utc"],
        })
        for path in sorted((folder / kind).glob(f"{name}-failed-*.json")):
            failed = json.loads(path.read_bytes())
            if not failed.get("issue") or any(failed.get(k) != v for k, v in query.items()):
                raise ValueError("Unexpected JAO failure receipt")
            failures.append({"sha256": _sha256(path), "from": query["parameters"]["FromUtc"],
                             "to": query["parameters"]["ToUtc"], "issue": failed["issue"],
                             "retrieved_utc": failed["retrieved_utc"]})
    endpoint, selection, hours, usage = PRODUCTS[kind]
    return {
        "source": ROOT + endpoint, "selection": selection, "usage": usage, "batch_hours": hours,
        "batches": len(receipts), "rows": sum(r["rows"] for r in receipts),
        "first_retrieved_utc": min(r["retrieved_utc"] for r in receipts),
        "last_retrieved_utc": max(r["retrieved_utc"] for r in receipts),
        "failed_attempts": failures,
        "ordered_receipts_sha256": hashlib.sha256(json.dumps(receipts, sort_keys=True).encode()).hexdigest(),
    }


def unavailable_intervals(monitors):
    unavailable = pd.DataFrame.from_dict(
        {time: ~monitor.available for time, monitor in monitors.items()}, orient="index", columns=BORDERS,
    )
    intervals = []
    for border in unavailable:
        missing = unavailable.index[unavailable[border]].to_series()
        step = pd.Timedelta(minutes=15)
        for _, group in missing.groupby(missing.diff().ne(step).cumsum()):
            intervals.append({
                "border": border, "start": group.min().isoformat(),
                "end_exclusive": (group.max()+step).isoformat(), "quarters": len(group),
                "reason": "JAO OUT on both directions. No published transfer factors. Projection unavailable.",
            })
    return intervals


def audit(root):
    report = {
        "schema_version": 1, "plan_sha256": NORDIC_SHA256, "source_definition": SOURCE,
        "native_minutes": 15, "unit": "MW, dimensionless PTDF", "reuse": "Review JAO publication terms before reuse",
        "original_publication_verified": False, "complete_revision_history": False,
        "scope": "Market inputs validated. Shadow price archives checked only for delivery coverage and integrity.",
        "coordinates": list(COORDS), "monitored_borders": list(BORDERS), "windows": {},
    }
    for window, span in read_nordic_plan()["windows"].items():
        folder = root / ARCHIVE / window / "capture-01"
        products = {kind: _inventory(folder, window, kind) for kind in PRODUCTS}
        evidence = {}
        domain, monitors = load_domain(folder, evidence, window=window)
        if (set(evidence) != {"domain", "monitor"}
                or sum(len(block.ptdf) for block in domain.values()) != products["domain"]["rows"]
                or sum(len(m.ids) for m in monitors.values()) != products["monitor"]["rows"]):
            raise ValueError("Nordic dispatch inputs disagree with the source inventory")
        report["windows"][window] = {
            "start": span["start"], "end_exclusive": span["end_exclusive"],
            "quarters": len(domain), "products": products,
            "projectable_border_quarters": sum(int(m.available.sum()) for m in monitors.values()),
            "unavailable_projections": unavailable_intervals(monitors),
        }
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.root)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
    for name, row in result["windows"].items():
        print(name, row["quarters"], {k: v["rows"] for k, v in row["products"].items()})
