"""Versioned ENTSO-E historical zonal observations for market reconstruction."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd
import requests

from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.entsoe_schedule import API_URL, STEP, _read_direction
from euroenergy.history import TIME_ZONES
from euroenergy.sources import PRICE_ZONES


def read_registry(path):
    raw = Path(path).read_bytes()
    spec = json.loads(raw)
    country, zones = spec["country"], spec["zones"]
    if (spec["schema_version"] != 1 or country not in PRICE_ZONES or len(zones) < 2
            or sorted(zones) != sorted(PRICE_ZONES[country])
            or spec["delivery_timezone"] != f"Europe/{TIME_ZONES[country]}"
            or spec["market_time_unit_minutes"] != 15 or spec["coupling"] != "SDAC"
            or not spec["control_area"] or not spec["capacity_calculation_region"] or not spec["source_refs"]):
        raise ValueError("Invalid zone inventory, market structure or source references")
    start, end = (pd.Timestamp(spec[k]) for k in ("valid_from_utc", "valid_to_utc"))
    if (any(t.tzinfo is None or t.utcoffset().total_seconds() or t.floor("15min") != t for t in (start, end))
            or end <= start):
        raise ValueError("Registry requires a nonempty quarter-hour UTC validity period")
    seen = set()
    for a, b in spec["borders"] + spec["fixed_external"]:
        pair = frozenset((a, b))
        if (len(pair) != 2 or pair in seen or a not in zones or not pair.issubset(BIDDING_ZONE_EIC)
                or ([a, b] in spec["fixed_external"] and b in zones)):
            raise ValueError(f"Invalid or duplicate zonal border {a}--{b}")
        seen.add(pair)
        for area in pair:
            check_zone_delivery_window(BIDDING_ZONE_EIC[area], start, end)
    if not set(zones).issubset(set().union(*seen)):
        raise ValueError("Every zone needs at least one corridor")
    return spec, hashlib.sha256(raw).hexdigest()


def check_registry_portfolio(specs, start, end):
    """Check all simultaneous market partitions before reading their settlement or market values."""
    countries = {spec["country"] for spec in specs}
    if len(countries) != len(specs):
        raise ValueError("Multiple active market registries for the same country")
    owners = {zone: spec["country"] for spec in specs for zone in spec["zones"]}
    if len(owners) != sum(len(spec["zones"]) for spec in specs):
        raise ValueError("Active market registries share a bidding zone")
    links = set()
    for spec in specs:
        if not pd.Timestamp(spec["valid_from_utc"]) <= start < end <= pd.Timestamp(spec["valid_to_utc"]):
            raise ValueError(f"{spec['country']} registry does not cover calibration and replay")
        for kind in ("borders", "fixed_external"):
            for a, b in spec[kind]:
                if b in owners and owners[b] != spec["country"]:
                    links.add((a, b, kind))
    for a, b, kind in sorted(links):
        if (b, a, kind) not in links:
            raise ValueError(f"Registries disagree on the {a} to {b} commercial corridor")


def _queries(spec):
    window = {field: pd.Timestamp(spec[key]).strftime("%Y%m%d%H%M") for field, key in
              (("periodStart", "valid_from_utc"), ("periodEnd", "valid_to_utc"))}
    for zone in spec["zones"]:
        for kind, parameter in (("A65", "outBiddingZone_Domain"), ("A75", "in_Domain")):
            yield f"{kind}-{zone}", {**window, "documentType": kind, "processType": "A16",
                                     parameter: BIDDING_ZONE_EIC[zone]}
    for first, last in spec["borders"]:
        for a, b in ((first, last), (last, first)):
            yield f"A09-{a}-to-{b}", {**window, "documentType": "A09", "contract_MarketAgreement.Type": "A01",
                                      "out_Domain": BIDDING_ZONE_EIC[a], "in_Domain": BIDDING_ZONE_EIC[b]}


def _validation_queries(pair, start, end):
    a, b = pair
    for kind in ("A11", "A09"):
        for origin, target in ((a, b), (b, a)):
            request = {
                "documentType": kind, "out_Domain": BIDDING_ZONE_EIC[origin], "in_Domain": BIDDING_ZONE_EIC[target],
                "periodStart": start.strftime("%Y%m%d%H%M"), "periodEnd": end.strftime("%Y%m%d%H%M"),
            }
            if kind == "A09":
                request["contract_MarketAgreement.Type"] = "A01"
            yield f"{kind}-{origin}-to-{target}", request


def acquire_zonal_archive(registry, output, *, meter_pair=None, meter_start=None):
    """Preserve each downloaded document and write a receipt without credentials."""
    spec, digest = read_registry(registry)
    if (meter_pair is None) != (meter_start is None):
        raise ValueError("Supply both meter endpoints and a UTC start to acquire separate validation data")
    start, end = pd.Timestamp(spec["valid_from_utc"]), pd.Timestamp(spec["valid_to_utc"])
    if meter_pair:
        at = pd.Timestamp(meter_start)
        if (len(set(meter_pair)) != 2 or not set(meter_pair).issubset(spec["zones"])
                or at.tzinfo is None or at.utcoffset().total_seconds() or at != at.floor("15min")
                or not start <= at < end or not any(set(x) == set(meter_pair) for x in spec["borders"])):
            raise ValueError("Choose a registered domestic cut and a quarter-hour within its validity")
        start = at
    key = os.environ.get("ENTSOE_API_KEY")
    if not key:
        raise ValueError("Set ENTSOE_API_KEY to retrieve historical zonal inputs")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    report = {
        "schema_version": 1, "source": API_URL, "registry_sha256": digest,
        "usage": "historical_reconstruction", "source_publication_history_verified": False,
        "terms": "https://www.entsoe.eu/data/transparency-platform/",
        "start_utc": spec["valid_from_utc"], "end_exclusive_utc": spec["valid_to_utc"], "files": {},
    }
    queries = _queries(spec)
    if meter_pair:
        report.update(usage="validation_only", start_utc=start.isoformat())
        queries = _validation_queries(meter_pair, start, end)
    return _capture_zonal_documents(queries, output, report, key)


def _capture_zonal_documents(queries, output, report, key):
    """Write one receipt in request order. The caller supplies a new, empty output directory."""
    def retrieve(query):
        name, params = query
        entry = {"request": params, "requested_utc": datetime.now(timezone.utc).isoformat()}
        try:
            response = requests.get(API_URL, params={**params, "securityToken": key}, timeout=(8, 40),
                                    allow_redirects=False)
            entry["retrieved_utc"] = datetime.now(timezone.utc).isoformat()
            entry["http_status"] = response.status_code
            raw = response.content
            if key.encode() in raw:
                entry["issue"] = "Source echoed credentials. Response withheld."
            elif response.status_code != 200:
                entry["issue"] = f"HTTP {response.status_code}"
            else:
                root = ElementTree.fromstring(raw)
                entry["sha256"] = hashlib.sha256(raw).hexdigest()
                entry["native_resolutions"] = sorted({r.text for r in root.findall(".//{*}resolution")})
                entry["document_id"] = root.findtext("{*}mRID")
                entry["revision"] = root.findtext("{*}revisionNumber")
                entry["created_utc"] = root.findtext("{*}createdDateTime")
                if root.findtext("{*}type") != params["documentType"] or not root.findall("{*}TimeSeries"):
                    entry["issue"] = "Unexpected or empty document"
                    entry["reasons"] = [r.findtext("{*}code") for r in root.findall("{*}Reason")]
                with (output / f"{name}.xml").open("xb") as file:
                    file.write(raw)
        except (requests.RequestException, ElementTree.ParseError) as error:
            entry["issue"] = type(error).__name__
            if isinstance(error, requests.Timeout):
                entry["failed_utc"] = datetime.now(timezone.utc).isoformat()
        return name, entry

    # Keep one writer for a deterministic receipt even if the responses arrive out of order.
    with ThreadPoolExecutor(max_workers=4) as pool:
        for name, entry in pool.map(retrieve, queries):
            report["files"][name] = entry
            (output / "source-receipt.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def _actual_blocks(series, timeline):
    curve = series.findtext("{*}curveType")
    if curve not in ("A01", "A03") or series.findtext("{*}quantity_Measure_Unit.name") != "MAW":
        raise ValueError("Expected fixed or variable block generation/load in MW")
    blocks = []
    for period in series.findall("{*}Period"):
        start, end = (pd.Timestamp(period.findtext("{*}timeInterval/{*}" + field)) for field in ("start", "end"))
        if (start not in timeline or end <= start or end > timeline[-1] + STEP or end.floor("15min") != end
                or period.findtext("{*}resolution") != "PT15M"):
            raise ValueError("Expected a complete native quarter-hour period within the source window")
        slots = pd.date_range(start, end, inclusive="left", freq=STEP)
        values = {}
        for point in period.findall("{*}Point"):
            i = int(point.findtext("{*}position", "0")) - 1
            value = float(point.findtext("{*}quantity", "nan"))
            if not 0 <= i < len(slots) or i in values or not np.isfinite(value) or value < 0:
                raise ValueError("Invalid point position, duplicate or invalid actual MW")
            values[i] = value
        native = pd.Series(values, dtype=float).sort_index().reindex(
            range(len(slots)), method="ffill" if curve == "A03" else None,
        )
        if native.isna().any():
            raise ValueError("Missing position in published actuals")
        blocks.append(pd.Series(native.to_numpy(), slots))
    if not blocks:
        raise ValueError("Empty actual series")
    return pd.concat(blocks, verify_integrity=True).sort_index()


def _actuals(raw, zone, kind, timeline):
    """Keep consumption separate from production and never extend a block beyond its period."""
    root = ElementTree.fromstring(raw)
    if (kind not in ("A65", "A75") or root.findtext("{*}type") != kind
            or root.findtext("{*}process.processType") != "A16"):
        raise ValueError(f"Expected {kind} actuals (A16)")
    eic = BIDDING_ZONE_EIC[zone]
    fields = {}
    for series in root.findall("{*}TimeSeries"):
        incoming, outgoing = (series.findtext("{*}" + side + "BiddingZone_Domain.mRID") for side in ("in", "out"))
        psr = series.findtext("{*}MktPSRType/{*}psrType")
        business = series.findtext("{*}businessType")
        if kind == "A65":
            if (incoming, outgoing, business, psr) != (None, eic, "A04", None):
                raise ValueError(f"Unexpected load identity for {zone}")
            field = "load"
        elif business == "A01" and psr and (incoming, outgoing) == (eic, None):
            field = psr
        elif business == "A01" and psr == "B10" and (incoming, outgoing) == (None, eic):
            field = "pumping"
        else:
            raise ValueError(f"Unexpected production identity or direction for {zone}")
        if field in fields:
            raise ValueError(f"Duplicate series for {zone} {field}")
        fields[field] = _actual_blocks(series, timeline)
    frame = pd.DataFrame(fields, index=timeline)
    if "pumping" in frame and "B10" in frame:
        # A directional storage series can alternate between charging and generating.
        pair = frame[["pumping", "B10"]]
        if pair.isna().any().any():
            if not pair.notna().sum(axis=1).eq(1).all():
                raise ValueError("Incomplete or overlapping pumped storage directions")
            frame[["pumping", "B10"]] = pair.fillna(0.0)
    if frame.empty or frame.isna().any().any():
        raise ValueError(f"Incomplete {kind} observations for {zone}")
    return frame


def read_zonal_archive(registry, archive, timeline):
    spec, digest = read_registry(registry)
    folder = Path(archive)
    receipt = (folder / "source-receipt.json").read_bytes()
    report = json.loads(receipt)
    if (report["schema_version"] != 1 or report["source"] != API_URL or report["registry_sha256"] != digest
            or report["usage"] != "historical_reconstruction" or report["source_publication_history_verified"]
            or report["start_utc"] != spec["valid_from_utc"] or report["end_exclusive_utc"] != spec["valid_to_utc"]):
        raise ValueError("Zonal receipt disagrees with the historical registry")
    full = pd.date_range(spec["valid_from_utc"], spec["valid_to_utc"], freq=STEP, inclusive="left")
    if timeline.empty or not timeline.equals(full[:len(timeline)]):
        raise ValueError("Replay must start at the zonal archive boundary and lie inside its validity")
    raw = {}
    for name, request in _queries(spec):
        entry = report["files"].get(name, {})
        if (entry.get("request") != request or entry.get("http_status") != 200 or "issue" in entry
                or pd.Timestamp(entry.get("retrieved_utc")).tzinfo is None):
            raise ValueError(f"Missing or invalid zonal receipt for {name}")
        content = (folder / f"{name}.xml").read_bytes()
        if hashlib.sha256(content).hexdigest() != entry["sha256"]:
            raise ValueError(f"Checksum mismatch for {name}")
        source = ElementTree.fromstring(content)
        if (entry["document_id"] != source.findtext("{*}mRID")
                or entry["revision"] != source.findtext("{*}revisionNumber")
                or entry["created_utc"] != source.findtext("{*}createdDateTime")
                or entry["native_resolutions"] != sorted({x.text for x in source.findall(".//{*}resolution")})):
            raise ValueError(f"Source metadata mismatch for {name}")
        raw[name] = content
    actuals = {}
    for zone in spec["zones"]:
        actuals[zone] = pd.concat([
            _actuals(raw[f"{kind}-{zone}"], zone, kind, full) for kind in ("A65", "A75")
        ], axis=1, verify_integrity=True).loc[timeline]
    schedules = {}
    for a, b in spec["borders"]:
        directions = []
        for origin, target in ((a, b), (b, a)):
            power = _read_direction(raw[f"A09-{origin}-to-{target}"], origin, target)
            if not power.index.equals(full) or not np.isfinite(power).all() or power.lt(0).any():
                raise ValueError(f"Incomplete or invalid day-ahead schedule for {origin} to {target}")
            directions.append(power.loc[timeline])
        schedules[a, b] = directions[0] - directions[1]
    provenance = {
        "registry_sha256": digest, "source_receipt_sha256": hashlib.sha256(receipt).hexdigest(),
        "usage": report["usage"], "source_files": len(raw), "registry": spec,
        "schedule_resolutions": {k: v["native_resolutions"] for k, v in report["files"].items()
                                 if k.startswith("A09-")},
    }
    return actuals, schedules, provenance
