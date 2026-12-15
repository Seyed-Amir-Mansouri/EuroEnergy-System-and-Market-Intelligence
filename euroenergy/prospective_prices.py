"""Append local DE-LU price observations without inferring an earlier publication."""

from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

import numpy as np
import pandas as pd
import requests

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.day_ahead import AVAILABLE, DELIVERY
from euroenergy.entsoe_price_snapshots import _read_snapshot
from euroenergy.entsoe_schedule import API_URL, STEP
from euroenergy.forecast_benchmark import ACTUAL
from euroenergy.sources import _sha256


AREA = "DE-LU"
CODE = BIDDING_ZONE_EIC[AREA]
ZONE = "Europe/Berlin"
LAUNCH = date(2026, 12, 15)
ENDPOINTS = {"entsoe": API_URL, "nordpool": "https://dataportal-api.nordpoolgroup.com/api/DayAheadPrices"}
FILES = {"entsoe": "entsoe.xml", "nordpool": "nordpool.json"}
SEQUENCE = 1
BASIS = "documented_capture"


def _now():
    return pd.Timestamp.now(tz="UTC")


def _day(value):
    day = date.fromisoformat(value)
    if value != day.isoformat() or day < LAUNCH:
        raise ValueError(f"Use a prospective Berlin delivery date from {LAUNCH} onwards")
    return day


def _window(day):
    start, end = [pd.Timestamp(d, tz=ZONE).tz_convert("UTC") for d in (day, day + timedelta(days=1))]
    return pd.date_range(start, end, freq=STEP, inclusive="left", name=DELIVERY)


def _requests(day, times):
    return {
        "entsoe": {"documentType": "A44", "in_Domain": CODE, "out_Domain": CODE,
                   "periodStart": times[0].strftime("%Y%m%d%H%M"), "periodEnd": (times[-1]+STEP).strftime("%Y%m%d%H%M")},
        "nordpool": {"market": "DayAhead", "currency": "EUR", "date": day.isoformat(), "deliveryArea": "GER"},
    }


def _stamp(value):
    if not isinstance(value, str) or not value.endswith(("Z", "+00:00")):
        raise ValueError("Expected explicit UTC time")
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None or pd.isna(stamp):
        raise ValueError("Invalid source clock")
    return stamp


def _portal(raw, day, times, captured):
    record = json.loads(raw)
    if (record["market"] != "DayAhead" or record["currency"] != "EUR" or record["deliveryAreas"] != ["GER"]
            or record["deliveryDateCET"] != day.isoformat() or type(record["version"]) is not int
            or record["version"] < 1 or len(record["areaStates"]) != 1
            or record["areaStates"][0]["areas"] != ["GER"]):
        raise ValueError("Unexpected Nord Pool product, date, delivery area, version or state")
    state = record["areaStates"][0]["state"]
    updated = _stamp(record["updatedAt"])
    if updated > captured or state not in ("Final", "Preliminary", "Prelim"):
        raise ValueError("Invalid Nord Pool update time or state")
    entries = record["multiAreaEntries"]
    if len(entries) != len(times):
        raise ValueError("Incomplete Nord Pool delivery day")
    values = {}
    for entry in entries:
        start, stop = _stamp(entry["deliveryStart"]), _stamp(entry["deliveryEnd"])
        amounts = entry["entryPerArea"]
        if (start in values or start not in times or stop != start + STEP or set(amounts) != {"GER"}
                or type(amounts["GER"]) not in (int, float) or not np.isfinite(amounts["GER"])):
            raise ValueError("Invalid Nord Pool quarter, zone or price")
        values[start] = amounts["GER"]
    return pd.Series(values, dtype=float).reindex(times), {
        "state": state, "version": record["version"], "source_updated_at_utc": updated.isoformat(),
    }


def _decode(name, raw, day, times, captured):
    if name == "nordpool":
        return _portal(raw, day, times, captured)
    prices, created = _read_snapshot(raw, CODE, SEQUENCE, times, captured)
    return prices, {"sequence": SEQUENCE, "source_document_created_at_utc": created.isoformat()}


def _download(name, params, folder):
    public = {"source": ENDPOINTS[name], "parameters": params, "requested_at_utc": _now().isoformat()}
    secret = os.environ.get("ENTSOE_API_KEY", "")
    if name == "entsoe" and not secret:
        return dict(public, issue="missing ENTSOE_API_KEY")
    query = params | ({"securityToken": secret} if name == "entsoe" else {})
    try:
        # Never record the full request URL, exception text or an HTTP error body.
        response = requests.get(ENDPOINTS[name], params=query, timeout=(10, 40), allow_redirects=False)
        raw = response.content
    except requests.RequestException as error:
        return dict(public, issue=type(error).__name__, finished_at_utc=_now().isoformat())
    public.update(status=response.status_code, received_at_utc=_now().isoformat())
    if response.status_code != 200:
        return dict(public, issue=f"HTTP {response.status_code}")
    if not raw or (secret and secret.encode() in raw):
        return dict(public, issue="empty or unsafe response")
    with (folder / FILES[name]).open("xb") as target:
        target.write(raw)
    return dict(public, file=FILES[name], sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))


def _identity(day, times):
    return {
        "schema_version": 1, "area": AREA, "bidding_zone_eic": CODE, "delivery_date_berlin": day.isoformat(),
        "delivery_start_utc": times[0].isoformat(), "delivery_end_utc": (times[-1]+STEP).isoformat(),
        "expected_quarters": len(times), "native_minutes": 15, "unit": "EUR/MWh",
        "availability_basis": BASIS, "original_publication_verified": False, "complete_revision_history": False,
        "actual_auction_closure_verified": False, "usage": "prospective_observation_only",
        "rights": "Local verification. Source-specific redistribution rights unverified.",
    }


def _finished(name, entry, day):
    """Only a completed request or a documented failure can enter a time-bounded audit."""
    opened = _stamp(entry.get("requested_at_utc"))
    issue = entry.get("issue")
    if "received_at_utc" in entry:
        finished = _stamp(entry["received_at_utc"])
        status = entry.get("status")
        if (type(status) is not int or not 100 <= status <= 599 or "finished_at_utc" in entry
                or status != 200 and issue != f"HTTP {status}"
                or status == 200 and "issue" in entry and issue != "empty or unsafe response"):
            raise ValueError(f"Invalid {name} response status or issue")
    elif "status" not in entry and issue == "missing ENTSOE_API_KEY" and name == "entsoe":
        if "finished_at_utc" in entry:
            raise ValueError("Unexpected network attempt without credentials")
        finished = opened
    elif ("status" not in entry and isinstance(issue, str) and issue.isidentifier()
          and "finished_at_utc" in entry):
        finished = _stamp(entry["finished_at_utc"])
    else:
        raise ValueError(f"Missing {name} response or failure time")
    if (not opened <= finished <= _now() or opened.tz_convert(ZONE).date() < day - timedelta(days=1)):
        raise ValueError(f"Invalid {name} capture time or fingerprint")
    return finished


def _acknowledgements(folder, entry):
    """Report only numeric acknowledgement codes, never free text from an error response."""
    if "file" not in entry:
        return []
    try:
        root = ElementTree.fromstring((folder / FILES["entsoe"]).read_bytes())
    except ElementTree.ParseError:
        return []
    if root.tag.split("}")[-1] != "Acknowledgement_MarketDocument" or root.findall("{*}TimeSeries"):
        return []
    codes = [item.findtext("{*}code", "") for item in root.findall("{*}Reason")]
    return [code for code in codes if len(code) == 3 and code.isascii() and code.isdigit()]


def _excluded_sequence(folder, entry, times):
    """Identify a complete alternate A44 curve without retaining any prices or treating it as sequence 1."""
    if "file" not in entry:
        return None
    try:
        values, created = _read_snapshot((folder / FILES["entsoe"]).read_bytes(), CODE, 2, times,
                                         _stamp(entry["received_at_utc"]))
    except (ValueError, KeyError, TypeError, IndexError, OverflowError):
        return None
    return {"sequence": 2, "quarters": len(values), "source_document_created_at_utc": created.isoformat(),
            "eligible_for_pairing": False}


def _verify(folder, receipt, day):
    times = _window(day)
    if (any(receipt.get(k) != v for k, v in _identity(day, times).items())
            or set(receipt["sources"]) != set(FILES)):
        raise ValueError("Inconsistent prospective receipt scope")
    curves, details, issues = {}, {}, {}
    for name, params in _requests(day, times).items():
        entry = receipt["sources"][name]
        if entry["source"] != ENDPOINTS[name] or entry["parameters"] != params:
            raise ValueError(f"Unexpected {name} query")
        received = _finished(name, entry, day)
        if "issue" in entry:
            if {"file", "sha256", "bytes"}.intersection(entry) or (folder / FILES[name]).exists():
                raise ValueError("Untracked capture bytes")
            issues[name] = entry["issue"]
            continue
        path = folder / FILES[name]
        if (entry["file"] != path.name or entry["status"] != 200 or path.is_symlink()
                or path.stat().st_size != entry["bytes"] or _sha256(path) != entry["sha256"]):
            raise ValueError(f"Invalid {name} capture time or fingerprint")
        try:
            curves[name], details[name] = _decode(name, path.read_bytes(), day, times, received)
        except (ValueError, KeyError, TypeError, IndexError, OverflowError):
            issues[name] = "Response does not contain a valid complete delivery day for the declared product"
    matched, difference, available = 0, None, None
    if len(curves) == 2:
        delta = (curves["entsoe"] - curves["nordpool"]).abs()
        matched, difference = int(delta.eq(0).sum()), float(delta.max())
        if matched != len(times):
            issues["agreement"] = f"{len(times) - matched} differing quarters"
        if details["nordpool"]["state"] != "Final":
            issues["state"] = "Nord Pool final prices have not been observed"
        if not issues:
            available = max(_stamp(r["received_at_utc"]) for r in receipt["sources"].values()).isoformat()
    result = {"details": details, "issues": issues, "matching_quarters": matched,
              "maximum_difference_eur_per_mwh": difference, "paired_available_at_utc": available}
    return result, curves


def capture_prices(archive, delivery_date):
    day = _day(delivery_date)
    if day > _now().tz_convert(ZONE).date() + timedelta(days=1):
        raise ValueError("The delivery day must be no later than tomorrow in Berlin")
    times = _window(day)
    folder = Path(archive) / day.isoformat() / uuid4().hex
    folder.mkdir(parents=True, exist_ok=False)
    receipt = _identity(day, times)
    receipt["sources"] = {name: _download(name, params, folder) for name, params in _requests(day, times).items()}
    report, _ = _verify(folder, receipt, day)
    receipt["comparison"] = report
    path = folder / "receipt.json"
    with path.open("x", encoding="utf-8") as target:
        target.write(json.dumps(receipt, indent=2, allow_nan=False, sort_keys=True) + "\n")
    return {"receipt": str(path), "sha256": _sha256(path), **report}


def _audit_day(folder, day, *, cutoff=None):
    times = _window(day)
    records, versions, trials, frames = {}, {}, [], []
    for path in sorted(folder.iterdir()) if folder.exists() else ():
        receipt_path = path / "receipt.json"
        if path.is_symlink() or not path.is_dir() or not receipt_path.is_file() or receipt_path.is_symlink():
            raise ValueError(f"Incomplete or unexpected capture in {folder.name}")
        receipt = json.loads(receipt_path.read_bytes())
        if cutoff is not None:
            if set(receipt["sources"]) != set(FILES):
                raise ValueError("Incomplete prospective receipt")
            end = max(_finished(name, entry, day) for name, entry in receipt["sources"].items())
            if end > cutoff:
                continue
        result, curves = _verify(path, receipt, day)
        if result != receipt["comparison"]:
            raise ValueError("The stored comparison differs from its source evidence")
        digest = _sha256(receipt_path)
        if digest in records:
            raise ValueError("Duplicate prospective capture receipt")
        records[digest] = {
            "received_at_utc": {key: obj.get("received_at_utc") for key, obj in receipt["sources"].items()},
            "source_sha256": {key: obj.get("sha256") for key, obj in receipt["sources"].items()}, **result,
        }
        if cutoff is not None:
            records[digest]["completed_at_utc"] = end.isoformat()
            records[digest]["http_status"] = {key: obj.get("status") for key, obj in receipt["sources"].items()}
            if "entsoe" in result["issues"]:
                records[digest]["entsoe_acknowledgements"] = _acknowledgements(path, receipt["sources"]["entsoe"])
                excluded = _excluded_sequence(path, receipt["sources"]["entsoe"], times)
                if excluded:
                    records[digest]["entsoe_excluded_curve"] = excluded
        if "nordpool" in curves:
            meta = result["details"]["nordpool"]
            version = meta["version"]
            if version in versions and not curves["nordpool"].equals(versions[version]):
                raise ValueError(f"Different prices for the same Nord Pool version on {day}")
            versions[version] = curves["nordpool"]
        if result["paired_available_at_utc"]:
            trials.append((_stamp(result["paired_available_at_utc"]), digest, curves["entsoe"]))
    previous, seen = None, set()
    changed = 0
    for received, digest, prices in sorted(trials, key=lambda x: x[0]):
        if received in seen:
            raise ValueError(f"Ambiguous paired capture time on {day}")
        seen.add(received)
        if previous is not None:
            different = int(prices.ne(previous).sum())
            changed += different
            if different == 0:
                continue
        previous = prices
        meta = records[digest]["details"]["nordpool"]
        frames.append(prices.rename(ACTUAL).reset_index().assign(
            area=AREA, available_at_utc=received, source_ref=f"paired-capture/{digest}",
            revision_id=digest, native_minutes=15, availability_basis=BASIS, source_version=meta["version"],
            source_updated_at_utc=meta["source_updated_at_utc"], original_publication_verified=False,
        ))
    summary = {
        "expected_quarters": len(times), "paired_captures": len(trials), "observed_price_curves": len(frames),
        "changed_quarters_across_updates": changed, "observed_nord_pool_versions": sorted(versions),
        "first_paired_at_utc": min(seen).isoformat() if seen else None,
        "attempts": records,
    }
    if cutoff is not None and len(versions) > 1:
        # Compare observed portal versions separately. Only final pairs enter the output curves above.
        ordered = sorted(versions)
        summary["nord_pool_version_comparisons"] = [
            {"from_version": a, "to_version": b, "unobserved_intermediate_versions": b-a-1,
             "quarters": len(times), "changed_quarters": int(versions[a].ne(versions[b]).sum()),
             "maximum_difference_eur_per_mwh": float((versions[b]-versions[a]).abs().max())}
            for a, b in zip(ordered, ordered[1:])]
    return summary, frames


def audit_prices(archive, first, last, output, *, as_of_utc=None):
    """Replay checks locally and retain the first observation of each distinct price curve."""
    first, last = _day(first), _day(last)
    cutoff = _stamp(as_of_utc) if as_of_utc is not None else None
    if cutoff is not None and cutoff > _now():
        raise ValueError("An observation cutoff cannot be in the future")
    output = Path(output)
    if first > last or output.exists():
        raise ValueError("Choose an ordered inclusive date range and a new output directory")
    days, curves = {}, []
    for n in range((last-first).days + 1):
        day = first + timedelta(days=n)
        summary, frames = _audit_day(Path(archive) / day.isoformat(), day, cutoff=cutoff)
        days[day.isoformat()] = summary
        curves.extend(frames)
    missing = [d for d, meta in days.items() if not meta["paired_captures"]]
    result = {
        "schema_version": 1, "area": AREA, "bidding_zone_eic": CODE, "availability_basis": BASIS,
        "sources": ENDPOINTS, "unit": "EUR/MWh", "native_minutes": 15, "entsoe_sequence": SEQUENCE,
        "delivery_zone": ZONE, "first_delivery": first.isoformat(), "last_delivery": last.isoformat(),
        "expected_quarters": sum(v["expected_quarters"] for v in days.values()),
        "matched_quarters": sum(v["expected_quarters"] for v in days.values() if v["paired_captures"]),
        "missing_final_paired_dates": missing, "observed_revision_rows": sum(map(len, curves)),
        "original_publication_verified": False, "actual_auction_closure_verified": False,
        "complete_revision_history": False, "usage": "prospective_observation_only", "days": days,
    }
    if cutoff is not None:
        result.update(schema_version=2, as_of_utc=cutoff.isoformat())
    output.mkdir(parents=True, exist_ok=False)
    if curves:
        path = output / "observed-captures.csv"
        pd.concat(curves, ignore_index=True).sort_values([DELIVERY, AVAILABLE]).to_csv(path, index=False)
        result["observed_captures_sha256"] = _sha256(path)
    with (output / "summary.json").open("x", encoding="utf-8") as target:
        target.write(json.dumps(result, indent=2, allow_nan=False, sort_keys=True) + "\n")
    return result
