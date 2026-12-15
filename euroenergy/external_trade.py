"""Identify commercial exchanges with areas outside the European replay and audit independent observations."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import balkan_exchanges as balkan
from euroenergy import entsoe_evidence as api
from euroenergy.external_trade_sources import BORDERS, NEW, REPORTERS, ROOT, TRADE, captures, commercial_requests, requests
from euroenergy.national_checks import common_intervals, imports_by_reporter
from euroenergy.national_observations import energy_charts
from euroenergy.national_periods import clock
from euroenergy.nordic_archive import CLOCK
from euroenergy.replay_archive import _check_file
from euroenergy.sources import _sha256


def national(pair):
    return tuple(z.split("-")[0] for z in pair)


def perimeter(trade, included, minutes, *, timeline=CLOCK):
    """Retain the reporter sign. Check every crossing, including partners absent from the model."""
    edges = {(a, b) for a, b in trade if a in included and b not in included}
    if edges != {national(p) for p in BORDERS}:
        raise ValueError(f"Different commercial boundary {sorted(edges)}")
    records, values = {}, {}
    for pair in BORDERS:
        a, b = national(pair)
        incoming = trade[a, b].loc[timeline]
        if not incoming.index.equals(timeline) or not np.isfinite(incoming).all():
            raise ValueError("Missing or repeated external commercial values")
        details = {"reporter": a, "partner": b, "native_minutes": minutes[a],
                   "normalized_mw_sha256": api._values_digest(incoming),
                   "net_import_mwh": float(incoming.sum()/4), "gross_absolute_mwh": float(incoming.abs().sum()/4),
                   "import_mwh": float(incoming.clip(lower=0.).sum()/4),
                   "export_mwh": float(-incoming.clip(upper=0.).sum()/4)}
        if (b, a) in trade:
            opposite = trade[b, a].loc[timeline]
            if not opposite.index.equals(timeline) or not np.allclose(incoming, -opposite, rtol=0, atol=1e-6):
                raise ValueError("External trade reporters disagree")
            details["reciprocal_reporter"] = b
        records["--".join(pair)] = details
        values[pair] = incoming
    return pd.DataFrame(values), records


def commercial(data, reference, archive):
    base = json.loads((reference/"joint/base_sources.json").read_bytes())
    resources = {r["source_id"]: r for r in base["sources"] if r["status"] == "available"}
    included = {r["geography"] for k, r in resources.items() if k.startswith("public_power/")} | {"GB"}
    expected = json.loads((reference/"joint/summary.json").read_bytes())["market_areas"]
    actual = {a.split("-")[0] if a.startswith("IT-") else a[:2] if a[:2] in {"SE", "DK", "NO"} else a
              for a in expected}
    if actual != (included-{"DE", "LU"}) | {"DE-LU"}:
        raise ValueError("Country and market endpoints disagree")
    full = clock("march")
    receipt = data/TRADE/"capture-01/source-receipt.json"
    verification = json.loads(receipt.read_bytes())
    reports = verification.pop("files")
    jobs = commercial_requests(receipt.parent/"cbet")
    if (verification != {"schema_version": 1, "forecast_eligible": False, "usage": "historical_reconstruction",
                         "unit": "GW", "reported_as": "net_import"}
            or [r["path"] for r in reports] != [j.path.name for j in jobs]):
        raise ValueError("Unexpected commercial archive or usage")
    rechecked = {}
    for job, row in zip(jobs, reports, strict=True):
        key = "cbet/"+job.path.name
        checked = _check_file(job, row, key, full)
        if (checked["status"] != "available" or checked["sha256"] != resources[key]["sha256"]
                or api._utc(checked["local_file_time_utc"]) < full[-1]+api.STEP):
            raise ValueError(f"Reconcile changed or missing reporter {key} before replay")
        rechecked[key] = checked
    frames, minutes = {}, {}
    for key, item in resources.items():
        if not key.startswith("cbet/"):
            continue
        name = Path(key).stem
        path = receipt.parent/key if name in REPORTERS else archive/key
        if _sha256(path) != item["sha256"]:
            raise ValueError("Country source checksum mismatch")
        _, frame, _ = energy_charts("march", base["manifest_sha256"], item, json.loads(path.read_bytes()))
        frames[name], minutes[name] = frame, item["native_minutes"]
    trade, rounding = imports_by_reporter(frames)
    values, records = perimeter(trade, included, minutes)
    return values, {"schema_version": 1, "usage": "historical_reconstruction", "forecast_eligible": False,
                    "source_unit": "GW", "unit": "MW", "positive": "import_into_model",
                    "publication_history_verified": False, "original_publication_utc": None,
                    "manifest_sha256": base["manifest_sha256"], "repeat_receipt_sha256": _sha256(receipt),
                    "matching_reporters": rechecked, "largest_country_rounding_mw": max(rounding.values()),
                    "links": records}


def checked_direction(folder, entry, query, a, b, kind, timeline):
    key = f"{kind}-{a}-to-{b}"
    raw = api._checked_xml(folder, key, query, entry)
    if (len(entry["native_resolutions"]) != 1 or entry["native_resolutions"][0] not in api.NATIVE
            or api._utc(entry["retrieved_utc"]) < timeline[-1]+api.STEP
            or not entry["document_id"] or not entry["revision"]):
        raise ValueError("Invalid external receipt or native clock")
    minutes = api.NATIVE[entry["native_resolutions"][0]]
    observed = balkan.direction(raw, a, b, kind, minutes, clock=timeline)
    if observed.empty or observed.lt(0.).any() or not np.isfinite(observed).all():
        raise ValueError("Invalid directional schedule or meter")
    native = observed.reindex(timeline[::minutes//15])
    quarters = pd.Series(np.repeat(native.to_numpy(), minutes//15), index=timeline)
    if max(api._utc(entry[k]) for k in ("created_utc", "requested_utc")) > api._utc(entry["retrieved_utc"]):
        raise ValueError("External source time mismatch")
    return quarters, {**entry, "receipt_sha256": _sha256(folder/"source-receipt.json"),
                      "native_intervals": int(native.count()), "native_minutes": minutes,
                      "missing_utc": api._spans(timeline[quarters.isna()]),
                      "normalized_mw_sha256": api._values_digest(observed)}


def validation(data, attempts):
    """Read only for diagnostics after clearing. Keep missing reported directions missing."""
    pending, docs, failures = captures(data/ROOT, attempts)
    if pending:
        raise ValueError(f"Missing external validation evidence {sorted(pending)}")
    old_folder = data/balkan.ROOT/"capture-01"
    old_path = old_folder/"source-receipt.json"
    old = json.loads(old_path.read_bytes())
    if (_sha256(old_path) != balkan.RECEIPT or any(old[k] != v for k, v in balkan.header().items())
            or set(old["files"]) != set(balkan.requests())):
        raise ValueError("Changed Bulgarian and Greek evidence")
    net, rows = {}, {}
    for pair in BORDERS:
        for kind in ("A09", "A11"):
            parts = []
            for a, b in (pair, pair[::-1]):
                key = f"{kind}-{a}-to-{b}"
                if pair in NEW:
                    folder, entry = docs[key]
                    query = requests()[key]
                else:
                    folder, entry = old_folder, old["files"][key]
                    query = balkan.requests()[key]
                quarters, rows[key] = checked_direction(folder, entry, query, a, b, kind, CLOCK)
                missing = rows[key]["missing_utc"]
                if missing and not (kind == "A09" and pair == ("BG", "TR")
                                    and missing == [["2026-03-26T23:00:00+00:00", "2026-03-27T23:00:00+00:00"]]):
                    raise ValueError(f"Unreviewed source gap for {key}")
                parts.append(quarters)
            net[kind, pair] = parts[1]-parts[0]
    return net, {"source": balkan.API_URL, "terms": balkan.header()["terms"], "usage": "validation_only",
                 "unit": "MW", "revision_history_verified": False, "forecast_eligible": False,
                 "failures": failures, "documents": rows}


def compare(trade, evidence, actual, sources, *, partial=False):
    comparisons = {}
    for pair in BORDERS:
        label = "--".join(pair)
        rows = {}
        for kind in ("A09", "A11"):
            d = sources["documents"]
            if partial and actual[kind, pair].isna().all():
                rows[kind] = {"comparison_minutes": None, "count": 0, "mae_mw": None}
                continue
            minutes = max(evidence["links"][label]["native_minutes"],
                          *(d[f"{kind}-{a}-to-{b}"]["native_minutes"] for a, b in (pair, pair[::-1])))
            diff = common_intervals(trade[pair], actual[kind, pair], minutes)
            if partial and diff.empty:
                rows[kind] = {"comparison_minutes": minutes, "count": 0, "mae_mw": None}
                continue
            if diff.empty:
                raise ValueError("No matching native observations")
            rows[kind] = {"comparison_minutes": minutes, "count": len(diff),
                          "mae_mw": float(diff.abs().mean()), "bias_mw": float(diff.mean()),
                          "maximum_mw": float(diff.abs().max()), "above_one_mw": int(diff.abs().gt(1.).sum())}
        comparisons[label] = rows
    return comparisons
