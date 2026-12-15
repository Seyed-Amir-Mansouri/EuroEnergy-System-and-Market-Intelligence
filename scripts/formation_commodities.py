"""Verify only the historical fuel and carbon calibration windows allowed by G01."""

import argparse
from contextlib import closing
from datetime import datetime, timedelta
import math
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from euroenergy.commodity_inventory import AUCTIONS, BOOKS, EEX, EEX_LINKS, receipt
from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256, snapshot_source, read_verified_snapshot
from euroenergy.the_gas import URL, _gas_boundary, _parse_report
from euroenergy.validation_archive import write
from scripts.formation_inputs import WEEKS
from scripts.register_validation import design
from scripts.validation_controls import development_window
from scripts.verify_foundation import BENCH, require


GAS_RECEIPTS = {
    "march": "e6b0206292758a8288107689b554a1663151fb1e911f06727aef94c618b10268",
    "may": "b362084dc9cc1abc394350667a0440d0e1ea4fb7b3109167fc231d8c9f125ecb",
    "july": "a0a03a464209ce422567584007f8a9b8f4f6533ebad2c7306695cae69bfba428",
    "summer_trade": "3697d6179aee3c39e6265517fbd67debabc454c972303e6e7119321a39c74566",
    "august": "a8d66fefeb1dd49749ab66bae00bf28626db312f69fe4ca800bbbf415d02b9eb",
    "november": "85f5d25f8ac998cc96b9598f071332725a5cdbde51c4029a11abdca4f8e89a00",
}
COMMON = "5d59b4e01a389230ce773fcb3c5d69aa79f77aad6f1c77f868a9e733f620c1b5"
TYPES = ("CCGT present 1", "CCGT old 2", "OCGT new")
HEADER = ("Date", "Time", "Auction Name", "Contract", "Status", "Auction Price €/tCO2",
          "Minimum Bid €/tCO2", "Maximum Bid €/tCO2", "Mean €/tCO2", "Median €/tCO2", "Auction Volume tCO2")


def windows():
    """Only Monday through Saturday gas days fit fully inside each 7-day calibration."""
    spec = design()
    pinned = verified(BENCH/"validation-baseline-v1.json", spec["baseline_sha256"])
    result = {}
    for week in WEEKS:
        row = pinned["windows"][week]
        start, end = development_window(row["calibration_start"], row["start"], spec)
        require(end-start == timedelta(days=7) and start.weekday() == 0, "Invalid calibration period")
        days = tuple(start.date()+timedelta(days=i) for i in range(6))
        left = _gas_boundary(days[0])
        right = _gas_boundary(days[-1]+timedelta(days=1))
        development_window(left.isoformat(), right.isoformat(), spec)
        require(start <= left < right <= end and all(d.year == 2026 for d in days), "Gas outside calibration")
        result[week] = days
    return result


def gas(root, week, days):
    first, last = days[0], days[-1]
    path = root/"g02/the"/f"{first}_{last}"/"manifest.json"
    capture, = receipt(path, GAS_RECEIPTS[week])["captures"]
    source = snapshot_source(path, capture, "Europe/Berlin")
    require(capture["source_ref"] == f"{URL}?startDate={first}&endDate={last}"
            and datetime.fromisoformat(capture["available_at_utc"]) >= _gas_boundary(last+timedelta(days=1)),
            "Wrong THE product, range or capture time")
    rows = _parse_report(read_verified_snapshot(source))
    require(set(rows) == set(days) and all(v is not None and math.isfinite(v) for v in rows.values()),
            "Missing, excess or invalid gas days")
    return dict(xml_sha256=capture["sha256"], receipt_sha256=GAS_RECEIPTS[week],
                captured_utc=capture["available_at_utc"], original_publication_utc=None,
                index_eur_per_mwh={str(d): rows[d] for d in days})


def selected_rows(sheet, days):
    """Match only column B date serials on the positive list before decoding any quote cells."""
    from openpyxl.utils.datetime import to_excel

    require(days and set(days) <= {d for period in windows().values() for d in period},
            "Unregistered carbon calibration")
    serials = {str(int(to_excel(d))).encode(): d for d in days}
    allowed = b"|".join(sorted(serials))
    pattern = rb'<row r="(\d+)"[^>]*><c r="B\1" t="n"[^>]*><v>(' + allowed + rb')(?:\.0)?</v>'
    for m in re.finditer(pattern, sheet):
        stop = sheet.index(b"</row>", m.end())+6
        yield serials[m[2]], sheet[m.start():stop]


def cells(raw, strings):
    row = ET.fromstring(raw)
    values = {}
    for cell in row.findall("c"):
        col = cell.attrib["r"].removesuffix(row.attrib["r"])
        if col not in tuple("BCDEFGHIJKL"):
            continue
        v = cell.findtext("v")
        require(v is not None and col not in values and cell.get("t") in ("n", "s"), "Malformed EEX row")
        values[col] = strings[int(v)] if cell.get("t") == "s" else float(v)
    return tuple(values[k] for k in "BCDEFGHIJKL")


def carbon(root):
    from openpyxl.utils.datetime import from_excel

    permitted = {d for period in windows().values() for d in period}
    entry, = [r for r in receipt(root/"eex/commodity-audit.json", EEX) if r["url"] == EEX_LINKS[2026]]
    file = root/"eex"/entry["name"]
    require(entry["status"] == 200 and _sha256(file) == entry["sha256"] == BOOKS[2026], "Wrong EEX version")
    with ZipFile(file) as book:
        sheet = book.read("xl/worksheets/sheet1.xml")
        strings = [s.findtext("{*}t") for s in ET.fromstring(book.read("xl/sharedStrings.xml"))]
    header = sheet.index(b'<row r="6"')
    require(cells(sheet[header:sheet.index(b"</row>", header)+6], strings) == HEADER, "Changed EEX columns")
    events = {}
    for day, raw in selected_rows(sheet, permitted):
        stamp, time, name, contract, status, value, low, high, _, _, volume = cells(raw, strings)
        event = from_excel(time)
        require(day == from_excel(stamp).date() == event.date() and day not in events and name in AUCTIONS
                and contract == "T3PA" and status == "successful" and 0 <= low <= value <= high and volume > 0
                and all(math.isfinite(x) for x in (value, low, high, volume)), "Unverified EUA auction")
        events[day] = dict(time_as_reported=event.isoformat(), auction=name, contract=contract,
                           price_eur_per_tco2=value, tonnes=volume)
    return events


def technology(root):
    from openpyxl import load_workbook

    file = root/"tyndp-2026/PEMMDB_CommonData.xlsx"
    require(_sha256(file) == COMMON, "Wrong thermal assumptions")
    with closing(load_workbook(file, read_only=True, data_only=True)) as book:
        sheet = book["Common Data"]
        require(sheet["F5"].value == "Standard efficiency in NCV terms" and sheet["G8"].value == "kg / Net GJ"
                and sheet["H8"].value == "€/MWh", "Wrong technology units")
        parameters = {}
        for _, _, fuel, kind, _, efficiency, factor, variable in sheet.iter_rows(
                min_row=9, max_row=35, max_col=8, values_only=True):
            if fuel == "Gas" and kind in TYPES:
                require(kind not in parameters and 0 < efficiency <= 1 and factor > 0 and math.isfinite(float(variable)),
                        "Wrong gas technology")
                parameters[kind] = dict(efficiency_ncv=efficiency, kg_co2_per_net_gj=factor,
                                        vom_reference_eur_per_mwh=float(variable))
    require(set(parameters) == set(TYPES), "Incomplete gas technology coverage")
    return parameters


def build(root):
    periods = windows()
    events = carbon(root)
    weeks = {}
    for week, days in periods.items():
        auctions = {str(d): events[d] for d in days if d in events}
        weeks[week] = dict(first=str(days[0]), last_inclusive=str(days[-1]), gas=gas(root, week, days),
                           carbon_auctions=auctions, auction_count=len(auctions),
                           carbon_dates_without_event=[str(d) for d in days if d not in events])
    return dict(schema_version=1, use="local_historical_input_audit_only", forecast_eligible=False,
                trial_eligible=False, rights="unverified_for_commercial_use_or_redistribution",
                gas="THE final gas-day VTP daily average, 06:00 to 06:00 Europe/Berlin",
                carbon="EEX primary EUA auctions, native event date, unspecified time zone and publication",
                eex_source_sha256=BOOKS[2026], eex_receipt_sha256=EEX, technology_source_sha256=COMMON,
                technology=technology(root), weeks=weeks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data/raw"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = build(args.root)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    write(args.output, result)
    for name, row in result["weeks"].items():
        print(name, "gas days", len(row["gas"]["index_eur_per_mwh"]), "T3PA events", row["auction_count"])
    print(_sha256(args.output))
