"""Audit only pinned G01 development delivery intervals. No market values or live requests."""

import argparse
from collections import Counter
from datetime import datetime, time
from hashlib import sha256
import json
from pathlib import Path
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.entsoe_schedule import API_URL
from euroenergy.independent_panel import FOLDERS
from euroenergy.independent_prices import _domains, _periods
from euroenergy.planning_window_audit import ORIGINAL
from euroenergy.routing_inventory import verified
from euroenergy.validation_archive import write
from scripts.formation_calendar import CONTROL, DAY, UTC, cells, iso
from scripts.formation_inputs import BASE
from scripts.register_validation import design, stamp
from scripts.validation_controls import development_window
from scripts.verify_foundation import BENCH, require


CLOCK = "Europe/Brussels"
ARCHIVES = {"may": "italian-independent-2026", "summer_trade": "external-independent-2026",
            "august": "nordic-independent-2026"}
PRODUCTS = {"prices": "A44", "italian-capacity": "A31"}


def instruments():
    control = verified(Path("data/independent-replay-2026.json"), CONTROL)
    result = {}
    for kind, code in PRODUCTS.items():
        rows = {}
        for key, source, target, params in _domains(control, kind):
            require(key not in rows and params["documentType"] == code, "Repeated or wrong instrument")
            rows[key] = dict(params, in_Domain=BIDDING_ZONE_EIC[target], out_Domain=BIDDING_ZONE_EIC[source])
        result[code] = rows
    require(len(result["A44"]) == 38 and len(result["A31"]) == 16, "Wrong market scope")
    return result


def whole_days(start, stop):
    """Test a fixed publication clock hypothesis against each selected native series."""
    zone = ZoneInfo(CLOCK)
    day = start.astimezone(zone).date()
    result = []
    while True:
        a = datetime.combine(day, time(), zone).astimezone(UTC)
        if a >= stop:
            break
        b = datetime.combine(day+DAY, time(), zone).astimezone(UTC)
        result.append((a, b))
        day += DAY
    return result


def historical_summary(week, spec, baseline):
    require(week in ORIGINAL, "Only the five development archives")
    row = baseline["windows"][week]
    a, b = development_window(row["calibration_start"], row["end_exclusive"], spec)
    require(a+7*DAY == stamp(row["start"]) == b-7*DAY, "Different development interval")
    spans = whole_days(a, b)
    development_window(iso(spans[0][0]), iso(spans[-1][1]), spec)
    folder = BASE/ORIGINAL[week][0]/week
    comparison = verified(folder/"comparison.json", row["comparison_sha256"])
    expected = comparison["results"]["joint"]["sha256"]["summary.json"]
    raw = (folder/"joint/summary.json").read_bytes()
    require(sha256(raw).hexdigest() == expected, "Unverified joint metadata")
    summary = json.loads(raw)
    require(all(row[k] == summary[k] for k in ("calibration_start", "start", "end_exclusive")),
            "Mismatched historical window")
    panel = summary["price_panel"]
    limits = summary["additional_zonal_reconstructions"][-1]["limits"]
    require(panel["window"] == limits["window"] == week and not panel["first_publication_verified"]
            and not panel["complete_revision_history"], "Unexpected evidence or dates")
    return a, b, spans, {"A44": panel["zones"], "A31": limits["directions"]}, panel["plan_sha256"], expected


def document(directory, week, key, pin, query, plan_hash):
    """Use only the original receipt, including separately captured retries."""
    for attempt in ("capture-01", "capture-02"):
        receipt = directory/attempt/f"{week}-{key}.json"
        if not receipt.is_file():
            continue
        data = receipt.read_bytes()
        if sha256(data).hexdigest() != pin["receipt_sha256"]:
            continue
        record = json.loads(data)
        require(record["zone"] == key and record["window"] == week and record["source"] == API_URL
                and record["plan_sha256"] == plan_hash and record["request"] == query
                and record["http_status"] == 200 and "issue" not in record
                and record["sha256"] == pin["sha256"], "Wrong source, scope, request or receipt")
        raw = receipt.with_suffix(".xml").read_bytes()
        require(sha256(raw).hexdigest() == pin["sha256"], "Changed native archive")
        metadata = _periods(raw, key, query)
        require(metadata == record["metadata"] and all(pin[k] == v for k, v in metadata.items())
                and stamp(record["retrieved_utc"]) == stamp(pin["retrieved_utc"]) >= stamp(metadata["created_utc"])
                and pin["in_domain"] == query["in_Domain"] and pin["out_domain"] == query["out_Domain"]
                and metadata["period_quarters"] == 1344, "Different historical product metadata")
        return raw, attempt
    raise ValueError(f"No matching {week} {key} receipt")


def check_envelope(raw, sequence, spans, spec):
    """Keep the original auction rule. Inspect dates even on excluded sequences."""
    selected, others = [], Counter()
    for series in ET.fromstring(raw).findall("{*}TimeSeries"):
        mark = series.findtext("{*}classificationSequence_AttributeInstanceComponent.position") or "unnumbered"
        contract = series.findtext("{*}contract_MarketAgreement.type")
        require(contract in {"A01", "A07"}, "Unknown contract")
        for period in series.findall("{*}Period"):
            left, right = development_window(*(period.findtext(f"{{*}}timeInterval/{{*}}{field}")
                                              for field in ("start", "end")), spec)
            require(spans[0][0] <= left < right <= spans[-1][1], "Unexpected interval outside envelope")
            if mark == sequence:
                require(contract == "A01", "Non-daily contract on selected sequence")
                selected.append((left, right))
            else:
                others[f"{contract}/{mark}"] += 1
    require(sorted(selected) == spans, "Selected series diverges from full local delivery days")
    return dict(others)


def audit_week(week, spec, baseline, products):
    start, stop, spans, records, plan_hash, summary_hash = historical_summary(week, spec, baseline)
    counts, extra_sequences, attempts = {}, {}, Counter()
    for kind, code in PRODUCTS.items():
        folder = Path("data/raw/entsoe")/ARCHIVES.get(week, FOLDERS[kind])
        require(records[code].keys() == products[code].keys(), "Different instrument mapping")
        for key, instrument in products[code].items():
            query = dict(instrument, periodStart=start.strftime("%Y%m%d%H%M"), periodEnd=stop.strftime("%Y%m%d%H%M"))
            pin = records[code][key]
            raw, attempt = document(folder, week, key, pin, query, plan_hash)
            attempts[attempt] += 1
            other = check_envelope(raw, pin["sequence"], spans, spec)
            if other:
                extra_sequences[key] = other
        counts[code] = len(records[code])
    a, b = spans[0][0], spans[-1][1]
    return dict(summary_sha256=summary_hash, query_utc=[iso(start), iso(stop)], envelope_utc=[iso(a), iso(b)],
                documents=counts, captures=dict(attempts), selected_periods_per_document=len(spans),
                clipped_quarters_per_document=cells(start, stop), extra_before=cells(a, start),
                extra_after=cells(stop, b), excluded_periods_by_contract_sequence=extra_sequences)


def analyze():
    spec = design()
    baseline = verified(BENCH/"validation-baseline-v1.json", spec["baseline_sha256"])
    products = instruments()
    require(set(ORIGINAL) == set(ARCHIVES) | {"july", "november"}, "Changed development sample")
    weeks = {w: audit_week(w, spec, baseline, products) for w in ORIGINAL}
    totals = {}
    for code in PRODUCTS.values():
        n = len(products[code])
        totals[code] = dict(documents=n*len(weeks),
                            selected_quarters=n*sum(w["clipped_quarters_per_document"] for w in weeks.values()),
                            extra_before=n*sum(w["extra_before"] for w in weeks.values()),
                            extra_after=n*sum(w["extra_after"] for w in weeks.values()))
    return dict(schema_version=1, use="development_transport_metadata_only", trial_access=False,
                baseline_sha256=spec["baseline_sha256"], market_sha256=CONTROL, clock_tested=CLOCK,
                first_publication_verified=False, complete_revision_history=False,
                totals=totals, weeks=weeks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = analyze()
    args.output.parent.mkdir(exist_ok=True, parents=True)
    write(args.output, result)
    print(result["totals"])
