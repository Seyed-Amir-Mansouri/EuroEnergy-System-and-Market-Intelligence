"""Versioned evidence for retrospective ENTSO-E Web API series, separate from forecast inputs."""

from collections import Counter
import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.entsoe_schedule import API_URL, STEP, _exchange_periods, _read_direction
from euroenergy.zonal_inputs import _queries, _validation_queries, read_registry, read_zonal_archive


KINDS = {
    "A65": ("actual_load", "MW", "observed"),
    "A65/A01": ("day_ahead_load_forecast", "MW", "forecast"),
    "A75": ("actual_generation_by_type", "MW", "observed"),
    "A09": ("day_ahead_schedule", "MW", "scheduled"),
    "A11": ("metered_physical_flow", "MW", "observed"),
    "A31": ("day_ahead_offered_capacity", "MW", "published_offer"),
    "A44": ("day_ahead_price", "EUR/MWh", "observed"),
}
NATIVE = {"PT15M": 15, "PT60M": 60}


def _utc(value):
    stamp = pd.Timestamp(value)
    if pd.isna(stamp) or stamp.tzinfo is None or stamp.utcoffset() != pd.Timedelta(0):
        raise ValueError("Source evidence requires UTC timestamps")
    return stamp


def _spans(index):
    spans = []
    for t in index:
        if spans and spans[-1][1] == t:
            spans[-1][1] = t + STEP
        else:
            spans.append([t, t + STEP])
    return [[start.isoformat(), stop.isoformat()] for start, stop in spans]


def record(entry, kind, areas, clock, observed, role, terms, receipt_sha256):
    """Describe verified coverage. A document revision is not a history of price revisions."""
    if (kind not in KINDS or role not in {"historical_reconstruction", "validation_only"}
            or not terms or not entry.get("document_id") or not entry.get("revision")
            or not entry["sha256"] or any(len(d) != 64 or set(d) - set("0123456789abcdef")
                                           for d in (entry["sha256"], receipt_sha256))):
        raise ValueError("Missing or invalid ENTSO-E provenance")
    if (not len(clock) or _utc(clock[0]) != clock[0].floor(STEP)
            or not clock.equals(pd.date_range(clock[0], periods=len(clock), freq=STEP))
            or not observed.is_unique or not observed.is_monotonic_increasing or len(observed.difference(clock))):
        raise ValueError("Invalid delivery, duplicate or out-of-range observations")
    if (len(set(areas)) != len(areas) or len(areas) != (2 if kind in {"A09", "A11", "A31"} else 1)):
        raise ValueError("Unexpected commercial or physical endpoints")
    codes = [BIDDING_ZONE_EIC[z] for z in areas]
    for code in codes:
        check_zone_delivery_window(code, clock[0], clock[-1] + STEP)
    created = _utc(entry["created_utc"])
    retrieved = _utc(entry["retrieved_utc"])
    requested = _utc(entry["requested_utc"]) if "requested_utc" in entry else None
    if created > retrieved or requested is not None and requested > retrieved:
        raise ValueError("Capture precedes document creation or request")
    resolutions = entry["native_resolutions"]
    if len(resolutions) != 1 or resolutions[0] not in NATIVE:
        raise ValueError("Split mixed or unknown source resolutions")
    minutes = NATIVE[resolutions[0]]
    if minutes == 60:
        hourly_check = kind in {"A11", "A65"} and role == "validation_only"
        if (clock[0] != clock[0].floor("h") or len(clock) % 4
                or not (hourly_check or kind == "A09" and len(observed) == len(clock))
                or not np.isin(clock.isin(observed).reshape(-1, 4).sum(axis=1), (0, 4)).all()):
            raise ValueError("Hourly source values must cover whole hours")
    missing = clock.difference(observed)
    if len(missing) and (kind not in {"A11", "A65"} or role != "validation_only"):
        raise ValueError("Incomplete market input")
    if role != "validation_only" and kind in {"A11", "A44", "A31", "A65/A01"}:
        raise ValueError("Meter and independent observations are restricted to validation")
    request = entry.get("request", {})
    if kind == "A65/A01" and (request.get("documentType"), request.get("processType")) != ("A65", "A01"):
        raise ValueError("A65 forecast requires a verified day-ahead process")
    if kind == "A65" and request.get("processType", "A16") != "A16":
        raise ValueError("Actual load must use the realized process")
    field, unit, basis = KINDS[kind]
    return {"schema_version": 1, "provider": API_URL, "dataset": kind, "field": field, "unit": unit,
            **({"process_type": "A01", "document_type": "A65"} if kind == "A65/A01" else {}),
            "basis": basis, "usage": role, "terms": terms, "areas": list(areas), "eic": codes,
            "delivery_start_utc": clock[0].isoformat(), "delivery_end_exclusive_utc": (clock[-1] + STEP).isoformat(),
            "native_minutes": minutes, "native_intervals": len(observed) * 15 // minutes,
            "covered_quarters": len(observed), "missing_quarters": len(missing), "gaps_utc": _spans(missing),
            "document_id": entry["document_id"], "document_revision": entry["revision"],
            "sequence": entry.get("sequence"), "document_created_utc": created.isoformat(),
            "requested_utc": requested.isoformat() if requested is not None else None,
            "retrieved_utc": retrieved.isoformat(), "availability_basis": "retrospective_capture",
            "original_publication_utc": None, "revision_history_verified": False, "forecast_eligible": False,
            "source_sha256": entry["sha256"], "receipt_sha256": receipt_sha256}


def validate_delivery(row, start, stop):
    """Recheck native counts and disjoint missing intervals when a saved record is reopened."""
    kind, role, minutes = row["dataset"], row["usage"], row["native_minutes"]
    if (kind not in KINDS or minutes not in (15, 60) or start.floor(STEP) != start or stop.floor(STEP) != stop
            or not row["document_id"] or row["provider"] != API_URL or type(row["native_intervals"]) is not int
            or row["native_intervals"] <= 0 or len(row["eic"]) != (2 if kind in {"A09", "A11", "A31"} else 1)
            or kind == "A65/A01" and (row.get("document_type"), row.get("process_type")) != ("A65", "A01")
            or kind == "A65" and row.get("process_type", "A16") != "A16"):
        raise ValueError("Invalid source document, process, cadence or endpoint count")
    if ("missing_utc" in row) == ("gaps_utc" in row):
        raise ValueError("Missing or conflicting gap evidence")
    for code in row["eic"]:
        check_zone_delivery_window(code, start, stop)
    cadence = pd.Timedelta(minutes=minutes)
    if (minutes == 60 and kind != "A09" and not (kind in {"A11", "A65"} and role == "validation_only")
            or start.floor(cadence) != start or stop.floor(cadence) != stop):
        raise ValueError("Invalid native hour coverage")
    if "missing_utc" in row:
        # The French A11 importer retains individual native timestamps.
        gaps = [(_utc(t), _utc(t) + cadence) for t in row["missing_utc"]]
    else:
        gaps = [(_utc(a), _utc(b)) for a, b in row["gaps_utc"]]
    last, missing = start, 0
    for a, b in gaps:
        if (role != "validation_only" or kind not in {"A11", "A65"} or not last <= a < b <= stop
                or a.floor(cadence) != a or b.floor(cadence) != b):
            raise ValueError("Invalid, overlapping or ineligible delivery gap")
        missing += (b-a) // STEP
        last = b
    covered = row["native_intervals"] * (minutes // 15)
    if (covered + missing != (stop-start) // STEP or row.get("covered_quarters", covered) != covered
            or row.get("missing_quarters", missing) != missing):
        raise ValueError("Native measurements and missing quarters do not reconcile")
    received = _utc(row.get("retrieved_utc", row.get("available_at_utc")))
    if (_utc(row["document_created_utc"]) > received
            or row.get("requested_utc") is not None and _utc(row["requested_utc"]) > received):
        raise ValueError("Capture precedes document creation or request")


def _checked_xml(folder, name, request, entry):
    raw = (folder / f"{name}.xml").read_bytes()
    if (entry["request"] != request or entry["http_status"] != 200 or "issue" in entry
            or hashlib.sha256(raw).hexdigest() != entry["sha256"]):
        raise ValueError(f"Unverified source {name}")
    root = ElementTree.fromstring(raw)
    for field, value in (("type", request["documentType"]), ("mRID", entry["document_id"]),
                         ("revisionNumber", entry["revision"]), ("createdDateTime", entry["created_utc"])):
        if len(root.findall("{*}" + field)) != 1 or root.findtext("{*}" + field) != value:
            raise ValueError(f"Invalid document {field} in {name}")
    if sorted({x.text for x in root.findall(".//{*}resolution")}) != entry["native_resolutions"]:
        raise ValueError(f"Different source cadence in {name}")
    return raw


def _receipt(folder, spec_hash, role, clock, requests):
    path = folder / "source-receipt.json"
    raw = path.read_bytes()
    data = json.loads(raw)
    if (data["schema_version"] != 1 or data["source"] != API_URL or data["usage"] != role
            or data["registry_sha256"] != spec_hash or data["source_publication_history_verified"] is not False
            or _utc(data["start_utc"]) != clock[0] or _utc(data["end_exclusive_utc"]) != clock[-1] + STEP
            or set(data["files"]) != set(requests)):
        raise ValueError("Mismatched ENTSO-E receipt, purpose or delivery window")
    return data, hashlib.sha256(raw).hexdigest()


def _values_digest(values):
    """Hash normalized series in UTC order. The record pins the clock, geography and units."""
    array = np.asarray(values, dtype="<f8")
    if not np.isfinite(array).all():
        raise ValueError("Invalid source values")
    return hashlib.sha256(np.where(array == 0., 0., array).astype("<f8").tobytes()).hexdigest()


def market(registry, folder):
    spec, spec_hash = read_registry(registry)
    clock = pd.date_range(spec["valid_from_utc"], spec["valid_to_utc"], freq=STEP, inclusive="left")
    requests = dict(_queries(spec))
    report, digest = _receipt(folder, spec_hash, "historical_reconstruction", clock, requests)
    actuals, schedules, provenance = read_zonal_archive(registry, folder, clock)
    if digest != provenance["source_receipt_sha256"]:
        raise ValueError("Zonal receipt changed during checks")
    evidence = []
    for name, request in requests.items():
        kind, endpoints = name.split("-", 1)
        entry = report["files"][name]
        raw = _checked_xml(folder, name, request, entry)
        areas = endpoints.split("-to-")
        row = record(entry, kind, areas, clock, clock, report["usage"], report["terms"], digest)
        if kind == "A09":
            values = _read_direction(raw, *areas)
            if not values.index.equals(clock):
                raise ValueError("Misaligned day-ahead direction")
            row["normalized_mw_sha256"] = _values_digest(values)
        evidence.append(row)
    return actuals, schedules, evidence


def validation_pair(registry, folder, pair, clock):
    spec, spec_hash = read_registry(registry)
    if (not any(set(pair) == set(link) for link in spec["borders"]) or not set(pair).issubset(spec["zones"])
            or clock[0] < _utc(spec["valid_from_utc"]) or clock[-1] + STEP > _utc(spec["valid_to_utc"])):
        raise ValueError("Expected registered domestic direction within its validity")
    queries = dict(_validation_queries(pair, clock[0], clock[-1] + STEP))
    report, digest = _receipt(folder, spec_hash, "validation_only", clock, queries)
    evidence, values = [], {}
    for name, request in queries.items():
        kind, endpoints = name.split("-", 1)
        a, b = endpoints.split("-to-")
        entry = report["files"][name]
        raw = _checked_xml(folder, name, request, entry)
        parts = []
        for start, end, step, native in _exchange_periods(raw, a, b, kind):
            if step not in (STEP, 4*STEP) or (kind == "A11" and step != STEP):
                raise ValueError("Invalid native observation cadence")
            parts.append(pd.Series(np.repeat(native, step // STEP),
                                   index=pd.date_range(start, end, freq=STEP, inclusive="left")))
        series = pd.concat(parts, verify_integrity=True).sort_index()
        if not np.isfinite(series.values).all() or series.lt(0.).any():
            raise ValueError("Malformed directional MW observations")
        evidence.append(record(entry, kind, (a, b), clock, series.index, report["usage"], report["terms"], digest))
        values[kind, a, b] = series.reindex(clock)
    a, b = pair
    net = {kind: values[kind, a, b] - values[kind, b, a] for kind in ("A11", "A09")}
    return net, evidence


def panel_documents(panel, clock):
    """Keep commercial endpoint identities and evidence restrictions on either frozen panel."""
    from euroenergy.independent_panel import RIGHTS

    if not panel.prices.index.equals(clock) or not panel.capacities.index.equals(clock):
        raise ValueError("Unmatched price or capacity clock")
    selected = []
    for dataset, kind in (("prices", "A44"), ("italian-capacity", "A31")):
        for name, entry in panel.documents[dataset].items():
            areas = name.split("-to-")
            if (entry["out_domain"] != BIDDING_ZONE_EIC[areas[0]]
                    or entry["in_domain"] != BIDDING_ZONE_EIC[areas[-1]]):
                raise ValueError(f"{name} delivery identity disagrees with the verified request")
            item = {**entry, "native_resolutions": [entry["resolution"]]}
            selected.append(record(item, kind, areas, clock, clock, "validation_only", RIGHTS, entry["receipt_sha256"]))
    return selected


def independent(data):
    from euroenergy.independent_panel import PLAN, load_panel
    from euroenergy.validation_plan import read_plan

    selected = []
    for window in read_plan(PLAN)["windows"].values():
        if window["role"] != "independent":
            continue
        clock = pd.date_range(window["calibration_start"], window["end_exclusive"], freq=STEP, inclusive="left")
        panel = load_panel(data, clock, pd.Timestamp(window["start"]))
        selected.extend(panel_documents(panel, clock))
    return selected


def inventory(rows):
    if not rows:
        raise ValueError("Empty evidence inventory")
    groups, keys, receipts = {}, {}, set()
    for entry in rows:
        key = (entry["dataset"], tuple(entry["eic"]), entry["usage"], entry["delivery_start_utc"],
               entry["delivery_end_exclusive_utc"])
        instance = (key, entry["receipt_sha256"])
        if instance in receipts:
            raise ValueError("Repeated document for one delivery scope")
        receipts.add(instance)
        group = groups.setdefault(entry["dataset"], {
            "field": entry["field"], "unit": entry["unit"], "documents": 0, "native_intervals": 0,
            "covered_quarters": 0, "missing_quarters": 0, "source_cadences_minutes": Counter(),
            "verified_repeat_captures": 0,
        })
        group["documents"] += 1
        if key in keys:
            other = keys[key]
            if (entry["dataset"] != "A09" or not entry.get("normalized_mw_sha256")
                    or any(entry[k] != other.get(k) for k in ("normalized_mw_sha256", "native_minutes", "unit"))):
                raise ValueError("Unresolved duplicate delivery scope in the evidence inventory")
            group["verified_repeat_captures"] += 1
            continue
        keys[key] = entry
        for field in ("native_intervals", "covered_quarters", "missing_quarters"):
            group[field] += entry[field]
        group["source_cadences_minutes"][entry["native_minutes"]] += 1
    raw = json.dumps(rows, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return {"schema_version": 1, "documents": len(rows), "canonical_records_sha256": hashlib.sha256(raw).hexdigest(),
            "forecast_eligible_documents": sum(r["forecast_eligible"] for r in rows),
            "unique_delivery_scopes": len(keys),
            "count_basis": "Distinct document delivery scopes per usage. Validation and reconstruction may overlap.",
            "by_dataset": groups}


def collect(data, swedish, meters):
    from euroenergy.nordic_archive import CLOCK

    entsoe = data / "raw/entsoe"
    se, no = data / "sweden-market-march-2026.json", data / "norway-market-march-2026.json"
    batches = {
        "norwegian_market": market(no, entsoe / "norway-20260316-20260330")[2],
        "swedish_market": market(se, swedish)[2],
        "NO5--NO2": validation_pair(no, entsoe / "no5-no2-20260323-20260330", ("NO5", "NO2"), CLOCK)[1],
    }
    for a, b in (("SE1", "SE2"), ("SE2", "SE3"), ("SE3", "SE4")):
        name = f"{a}--{b}"
        batches[name] = validation_pair(se, meters / name, (a, b), CLOCK)[1]
    batches["independent_validation"] = independent(data)
    return batches


def build(data, swedish, meters, output):
    batches = collect(data, swedish, meters)
    rows = [r for batch in batches.values() for r in batch]
    report = inventory(rows)
    report["batches"] = {name: inventory(group) for name, group in batches.items()}
    output.mkdir(parents=True, exist_ok=False)
    for name, obj in (("documents", rows), ("inventory", report)):
        with (output / (name + ".json")).open("x", encoding="utf-8") as file:
            file.write(json.dumps(obj, indent=2, allow_nan=False) + "\n")
    return report


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--swedish-archive", type=Path, required=True)
    parser.add_argument("--meters", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    summary = build(args.data, args.swedish_archive, args.meters, args.output)
    print(summary["documents"], "source documents checked", summary["canonical_records_sha256"])
