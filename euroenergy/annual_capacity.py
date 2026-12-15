"""Audit annual aggregate and production-unit net capacity independently of the A95 register."""

from collections import defaultdict
import json
from math import isfinite
from xml.etree import ElementTree

from euroenergy.annual_capacity_sources import API_URL, TERMS, retryable, scope
from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.source_contract import digest, source
from euroenergy.sources import _sha256
from euroenergy.swiss_unit_inventory import _field
from euroenergy.zone_configuration import CONTROLS, _identifier
from euroenergy.zone_configuration_sources import ZONES


START, END = "2025-12-31T23:00Z", "2026-12-31T23:00Z"
PRIOR = "2024-12-31T23:00Z"
PRODUCT = {"A68": ("annual_capacity_by_type", "A08"), "A71": ("annual_production_unit_capacity", "A06")}


def query_domain(area):
    return BIDDING_ZONE_EIC[area] if area in ZONES else CONTROLS[area]


def parse_series(item, area, doc):
    domain = _identifier(item, "inBiddingZone_Domain.mRID")
    if (_field(item, "businessType") != "A37" or _field(item, "curveType") != "A03"
            or _field(item, "quantity_Measure_Unit.name") != "MAW"
            or _field(item, "objectAggregation") != PRODUCT[doc][1]):
        raise ValueError("Wrong capacity aggregation, units or curve type")
    period, = item.findall("{*}Period")
    point, = period.findall("{*}Point")
    start = _field(period, "timeInterval/{*}start")
    end = _field(period, "timeInterval/{*}end")
    mw = float(_field(point, "quantity"))
    kind, = item.findall("{*}MktPSRType")
    fuel = _field(kind, "psrType")
    if (not isfinite(mw) or mw < 0 or _field(period, "resolution") != "P1Y" or _field(point, "position") != "1"
            or (start, end) not in ((START, END), (PRIOR, START))):
        raise ValueError("Invalid annual capacity interval or quantity")
    if doc == "A68":
        if domain != query_domain(area) or item.findall("{*}registeredResource.mRID"):
            raise ValueError("Aggregate domain or level mismatch")
        return start, fuel, dict(technology=fuel, domain=domain, net_mw=mw)
    zone, = [z for z in ZONES if BIDDING_ZONE_EIC[z] == domain]
    key = _identifier(item, "registeredResource.mRID")
    voltage, = kind.findall("{*}voltage_PowerSystemResources.highVoltageLimit")
    kv = float(voltage.text)
    if (zone != area and zone[:2] != area or voltage.get("unit") != "KVT" or not isfinite(kv) or kv < 0):
        raise ValueError("Unmatched production unit area or voltage")
    return start, key, dict(zone=zone, zone_eic=domain, resource_eic=key, name=_field(item, "registeredResource.name"),
                            technology=fuel, net_mw=mw, voltage_kv=kv)


def consolidate(records):
    """Deduplicate identical contents, withholding every ambiguous identifier and preserving alternatives."""
    groups = defaultdict(list)
    excluded = 0
    for start, key, row in records:
        if start == PRIOR:
            excluded += 1
        elif start != START:
            raise ValueError("Unexpected annual period")
        else:
            groups[key].append(row)
    if not groups:
        raise ValueError("No current annual series")
    retained, conflicts, duplicates = {}, {}, 0
    for key, candidates in sorted(groups.items()):
        unique = {digest(row): row for row in candidates}
        duplicates += len(candidates)-len(unique)
        if len(unique) == 1:
            retained[key] = candidates[0]
        else:
            conflicts[key] = [unique[fp] for fp in sorted(unique)]
    stats = dict(series=len(records), prior_year=excluded, duplicate_rows=duplicates, conflicts=len(conflicts),
                 distinct=len(groups), retained=len(retained), zero_mw=sum(r["net_mw"] == 0 for r in retained.values()),
                 net_mw=round(sum(r["net_mw"] for r in retained.values()), 6),
                 retained_sha256=digest(retained), conflicts_sha256=digest(conflicts))
    return dict(records=retained, conflicts=conflicts, counts=stats)


def parse(raw, area, doc, row):
    root = ElementTree.fromstring(raw)
    series = root.findall("{*}TimeSeries")
    if (not series or _field(root, "type") != doc or _field(root, "process.processType") != "A33"
            or row["series"] != len(series) or len({_field(s, "mRID") for s in series}) != len(series)
            or _field(root, "mRID") != row["document"] or _field(root, "createdDateTime") != row["created_utc"]
            or int(_field(root, "revisionNumber")) < 1):
        raise ValueError("Unexpected annual document or duplicated time series")
    records = [parse_series(item, area, doc) for item in series]
    if (_field(root, "time_Period.timeInterval/{*}start") != min(stamp for stamp, _, _ in records)
            or _field(root, "time_Period.timeInterval/{*}end") != END):
        raise ValueError("Annual document and internal periods disagree")
    return consolidate(records), _field(root, "revisionNumber")


def captures(root, mode, attempts):
    pending, documents, failures, receipts = scope(mode), {}, defaultdict(list), []
    for i in range(1, attempts+1):
        folder = root/f"{mode}-{i:02}"
        path = folder/"receipt.json"
        report = json.loads(path.read_bytes())
        if (report["scope"] != mode or report["schema_version"] != 1 or report["purpose"] != "historical_mapping"
                or report["forecast_eligible"] is not False or report["dispatch_eligible"] is not False
                or report["previous_receipt_sha256"] != (receipts[-1] if receipts else None)
                or set(report["files"]) != set(pending) or not pending):
            raise ValueError("Incorrect annual capture scope or retry history")
        receipts.append(_sha256(path))
        next_round = {}
        for name, row in report["files"].items():
            file = folder/name
            if (row["request"] != pending[name] or row["terms"] != TERMS or row["source"] != API_URL
                    or "sha256" in row and (row["bytes"] != file.stat().st_size or _sha256(file) != row["sha256"])):
                raise ValueError("Invalid annual source or raw bytes")
            if "issue" in row:
                if retryable(row):
                    next_round[name] = pending[name]
                elif row.get("status") == 200 and row.get("reasons") == ["999"]:
                    issue = ElementTree.fromstring(file.read_bytes())
                    reason = _field(issue, "Reason/{*}text")
                    if ("No matching data" not in reason or pending[name]["in_Domain"] not in reason
                            or _field(issue, "Reason/{*}code") != "999"):
                        raise ValueError("Unverified no-data acknowledgement")
                else:
                    raise ValueError(f"Unreviewed annual request failure for {name}")
                failures[name].append(dict(attempt=i, **row))
            elif row["status"] == 200 and row.get("sha256"):
                documents[name] = (file, row, receipts[-1])
            else:
                raise ValueError("Unverified annual response")
        pending = next_round
    return documents, dict(failures), receipts, pending


def extract(documents):
    records, parsed = [], {}
    for name, (path, row, receipt) in sorted(documents.items()):
        area, doc, year = name.rsplit("-", 2)
        if year != "2026.xml" or row["request"]["in_Domain"] != query_domain(area):
            raise ValueError("Unmatched domain in annual evidence")
        data, revision = parse(path.read_bytes(), area, doc, row)
        parsed.setdefault(area, {})[doc] = data
        records.append(source(PRODUCT[doc][0], doc+"/A33", "historical_mapping", [area], row["sha256"], TERMS,
                              document=row["document"], document_revision=revision, receipt_sha256=receipt,
                              requested_utc=row["requested_utc"], retrieved_utc=row["received_utc"],
                              created_utc=row["created_utc"], availability_basis="retrospective_capture",
                              native_minutes=None, native_period="P1Y", series_id="2026", start_utc=START,
                              end_exclusive_utc=END, area_type="bidding_zone" if area in ZONES else "control_area",
                              requested_domain=query_domain(area), dispatch_eligible=False, counts=data["counts"]))
    return parsed, records
