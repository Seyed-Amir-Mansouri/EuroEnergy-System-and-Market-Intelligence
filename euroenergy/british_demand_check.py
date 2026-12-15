"""Recheck the last complete NESO day and the five absent days without altering the frozen UK panel."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from euroenergy.british_settlement import _settlement_times, _timestamps, demand_series
from euroenergy.entsoe_evidence import _spans, _utc, _values_digest
from euroenergy.source_contract import digest
from euroenergy.sources import GB_DEMAND_URL, _sha256, market_folder, replay_downloads


ROOT = Path("raw/neso/late-november-2026/capture-01")
RECEIPT = "84e98b205fa810ca750f8a6cd80a47ad52df23ba78440ec0278a2ba6b0806a66"
INDO = Path("raw/elexon/late-november-2026/capture-02")
INDO_RECEIPT = "a49384bc247d7d5f6064eb543e27ede926b7f7bab3557381c33e15b69440a769"
ORIGINAL = "765d0767bc9e9a7056c42b42a4743832a847ab19d9cbed6f3d92356710b79d91"


def query(indo=False):
    if indo:
        return dict(provider="https://data.elexon.co.uk/bmrs/api/v1/demand/outturn/stream",
                    parameters={"settlementDateFrom": "2026-11-16", "settlementDateTo": "2026-11-29"},
                    native_minutes=30, unit="MW", usage="coverage_check_only", forecast_eligible=False)
    item, = (r for r in replay_downloads(Path("data"), "2026-11-24T00:00Z", "2026-11-29T23:59Z")
             if r.url == GB_DEMAND_URL)
    return dict(provider=item.url, parameters=item.parameters, native_minutes=30, unit="MW",
                usage="coverage_check_only", forecast_eligible=False)


def acquire(output, indo=False):
    record = query(indo)
    output.mkdir(parents=True, exist_ok=False)
    record["requested_utc"] = datetime.now(timezone.utc).isoformat()
    try:
        response = requests.get(record["provider"], params=record["parameters"], timeout=(10, 50),
                                allow_redirects=False)
        record["retrieved_utc"] = datetime.now(timezone.utc).isoformat()
        record["http_status"] = response.status_code
        raw = output/"demand.json"
        raw.write_bytes(response.content)
        record["sha256"] = _sha256(raw)
    except requests.RequestException as exc:
        record["issue"] = type(exc).__name__
        record["failed_utc"] = datetime.now(timezone.utc).isoformat()
    receipt = output/"source-receipt.json"
    with receipt.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(record, out, indent=2)
        out.write("\n")
    print(record.get("http_status"), record.get("issue"), _sha256(receipt))


def checked_source(folder, fingerprint, indo):
    meta, raw = folder/"source-receipt.json", folder/"demand.json"
    receipt = json.loads(meta.read_bytes())
    if (_sha256(meta) != fingerprint or _sha256(raw) != receipt["sha256"] or receipt["http_status"] != 200
            or any(receipt[k] != v for k, v in query(indo).items())
            or not pd.Timestamp("2026-11-30T00:00Z") <= _utc(receipt["requested_utc"]) <= _utc(receipt["retrieved_utc"])):
        raise ValueError("Different British demand source or request")
    return json.loads(raw.read_bytes()), dict(receipt, receipt_sha256=fingerprint)


def initial_demand(rows, clock):
    frame = pd.DataFrame(rows)
    starts = _timestamps(frame.startTime)
    published = _timestamps(frame.publishTime)
    settlement = _settlement_times(frame.settlementDate, frame.settlementPeriod)
    if (not starts.equals(settlement) or not pd.DatetimeIndex(starts).equals(clock)
            or published.isna().any() or (published < starts+pd.Timedelta(minutes=30)).any()
            or not np.isfinite(frame.initialDemandOutturn).all() or frame.initialDemandOutturn.le(0).any()):
        raise ValueError("Invalid Elexon national demand, settlement clock or publication")
    return pd.Series(frame.initialDemandOutturn.to_numpy(), index=clock), published


def compare(original, repeat, alternative):
    if (not original.index.equals(alternative.index) or not original.index.is_unique or alternative.isna().any()
            or not repeat.index.equals(original.loc["2026-11-24":].dropna().index)
            or not np.array_equal(repeat.to_numpy(), original.loc[repeat.index].to_numpy())):
        raise ValueError("Different NESO reading, demand gap or Elexon coverage")
    difference = (alternative-original).dropna()
    absent = original.isna()
    if not len(difference) or not absent.any():
        raise ValueError("Require both common and missing half-hours")
    return dict(observed_neso_half_hours=len(difference), repeated_neso_half_hours=len(repeat),
                missing_neso_utc=_spans(original.index[absent].union(original.index[absent]+pd.Timedelta(minutes=15))),
                indo_half_hours=len(alternative), indo_only_half_hours=int(absent.sum()),
                indo_only_mwh=float(alternative[absent].sum()/2), equal_half_hours=int(difference.eq(0).sum()),
                mean_indo_minus_neso_mw=float(difference.mean()), mae_mw=float(difference.abs().mean()),
                max_absolute_mw=float(difference.abs().max()), indo_mw_sha256=_values_digest(alternative),
                neso_mw_sha256=_values_digest(original.dropna()))


def audit(data):
    clock = pd.date_range("2026-11-16T00:00Z", periods=672, freq="30min")
    folder = market_folder(data, "2026-11-16T00:00Z", "2026-11-30T00:00Z")
    original = folder/"gb/demand.json"
    if _sha256(original) != ORIGINAL:
        raise ValueError("Changed original NESO file")
    values = demand_series(json.loads(original.read_bytes())["result"]["records"]).reindex(clock)
    neso, meta = checked_source(data/ROOT, RECEIPT, False)
    outturn, official = checked_source(data/INDO, INDO_RECEIPT, True)
    alternative, published = initial_demand(outturn, clock)
    if not neso["success"] or published.max() > _utc(official["retrieved_utc"]):
        raise ValueError("Unverified NESO capture or late publication")
    result = compare(values, demand_series(neso["result"]["records"]), alternative)
    return dict(schema_version=1, usage="coverage_check_only", forecast_eligible=False, substitutions=0,
                original_neso_sha256=ORIGINAL, neso=meta, elexon=official, terms="review_provider_terms",
                field="initialDemandOutturn", delivery_start_utc=clock[0].isoformat(),
                delivery_end_exclusive_utc=(clock[-1]+pd.Timedelta(minutes=30)).isoformat(),
                first_publication_field_utc=published.min().isoformat(),
                last_publication_field_utc=published.max().isoformat(), revision_history_verified=False,
                publication_times_sha256=digest([t.isoformat() for t in published]), **result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--acquire", type=Path)
    mode.add_argument("--audit", type=Path)
    parser.add_argument("--indo", action="store_true")
    args = parser.parse_args()
    if args.acquire:
        acquire(args.acquire, args.indo)
    else:
        report = audit(Path("data"))
        with args.audit.open("x", encoding="utf-8", newline="\n") as out:
            json.dump(report, out, indent=2, allow_nan=False)
            out.write("\n")
        print(report["observed_neso_half_hours"], report["indo_only_half_hours"], report["mae_mw"])
