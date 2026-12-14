"""Recheck metadata offline. Read numerical capacities only from the March development archives."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.entsoe_schedule import API_URL, STEP, _exchange_periods
from euroenergy.independent_prices import _capture, _periods, _requests
from euroenergy.italian_market import LIMITS, _archive
from euroenergy.replay_prices import TIMES
from euroenergy.sources import _sha256
from euroenergy.validation_plan import PLAN_SHA256, read_plan


def _march_control(root, sample):
    origin, target = "IT-Centre-North", "IT-North"
    reference = Path(root) / "raw/entsoe" / LIMITS
    if _sha256(reference) != "167a509c28f6c02d1e46b7488be9f4b13f350b4890cd3c23eda5a02ce6c4b2a2":
        raise ValueError("Changed March capacity archive")
    raw = Path(sample).read_bytes()
    query = {
        "documentType": "A31", "out_Domain": BIDDING_ZONE_EIC[origin], "in_Domain": BIDDING_ZONE_EIC[target],
        "periodStart": "202603160000", "periodEnd": "202603300000",
        "auction.Type": "A01", "contract_MarketAgreement.Type": "A01",
    }
    meta = _periods(raw, f"{origin}-to-{target}", query)
    series = []
    for start, end, step, values in _exchange_periods(raw, origin, target, "A31"):
        if step != STEP or start < TIMES[0]-pd.Timedelta(days=1) or end > TIMES[-1]+pd.Timedelta(days=1):
            raise ValueError("Expected the March 2026 development document only")
        series.append(pd.Series(values, index=pd.date_range(start, end, freq=step, inclusive="left")))
    measured = pd.concat(series, verify_integrity=True).reindex(TIMES)
    if not np.isfinite(measured).all() or measured.lt(0).any():
        raise ValueError("Missing or invalid capacity")
    library, receipt = _archive(root, LIMITS, TIMES)
    difference = (library[origin, target] - measured).abs()
    return {
        "role": "development", "request": query, "origin": origin, "destination": target,
        "catalog_sha256": receipt["sha256"], "web_api_sha256": _sha256(sample),
        "quarters": len(difference), "revision": meta["revision"],
        "max_difference_mw": float(difference.max()), "mismatched_quarters": int(difference.ne(0).sum()),
    }


def audit(plan_path, price_dir, capacity_dir):
    plan = read_plan(plan_path)
    result = {
        "schema_version": 1, "plan_sha256": PLAN_SHA256, "source": API_URL,
        "scope": "Identifiers and delivery periods only. Point values and point coverage unexamined.",
        "publication_history_verified": False, "independent_windows": {},
    }
    for key, window in plan["windows"].items():
        if window["role"] == "independent":
            result["independent_windows"][key] = dict(window)
    for product, directory in (("prices", price_dir), ("italian-capacity", capacity_dir)):
        for period, name, query in _requests(plan, product):
            # No token and no network fallback, including for a missing receipt.
            entry = _capture(Path(directory), period, name, query, None)
            group = result["independent_windows"][period].setdefault(product, {
                "document_type": query["documentType"], "periods_verified": 0, "issues": {},
                "original_document_sha256": {},
            })
            if "sha256" in entry:
                group["original_document_sha256"][name] = entry["sha256"]
            if "issue" in entry:
                group["issues"][name] = entry["issue"]
            else:
                if entry["http_status"] != 200 or entry["metadata"]["period_quarters"] != 1344:
                    raise ValueError("Unexpected status or duration in archived metadata")
                group["periods_verified"] += 1
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--prices", type=Path, required=True)
    parser.add_argument("--capacities", type=Path, required=True)
    parser.add_argument("--march-sample", type=Path)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = audit(args.plan, args.prices, args.capacities)
    if args.march_sample:
        report["march_capacity_check"] = _march_control(args.data, args.march_sample)
    encoded = json.dumps(report, indent=2, allow_nan=False)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8") as file:
        file.write(encoded + "\n")
    for key, window in report["independent_windows"].items():
        print(key, {kind: window[kind]["periods_verified"] for kind in ("prices", "italian-capacity")})
    if any(w[k]["issues"] for w in report["independent_windows"].values() for k in ("prices", "italian-capacity")):
        parser.exit(1, "Unresolved archive entries. See report.\n")
    if report.get("march_capacity_check", {}).get("mismatched_quarters"):
        parser.exit(1, "Differences in the March development sample. See report.\n")
