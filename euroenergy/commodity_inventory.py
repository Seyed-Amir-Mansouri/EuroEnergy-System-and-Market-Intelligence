"""Audit THE gas days and EEX primary carbon auctions against immutable source snapshots."""

import argparse
from collections import Counter
import csv
from datetime import date, datetime, timedelta
from io import BytesIO
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import warnings
from zipfile import ZipFile

import pandas as pd

from euroenergy import national_inventory, the_gas
from euroenergy.entsoe_evidence import _utc
from euroenergy.nordic_evidence import BENCHMARKS
from euroenergy.routing_inventory import verified, verified_parent
from euroenergy.source_contract import digest, source, summarize
from euroenergy.sources import _sha256


PARENT = "5d5214dc4bd3b5125ab0eddfd021b4a804baa7c4cebfbf07d82af9c886dd1676"
GAS = "b0e7a89eaa965daffc896a94fbe352987f591650a83cf6886ede1ea6a0bc1ea1"
XML = "2164c2cccbaf6cba4589b02acb739c126cc165b3ffd31ed8224b630f4ca09813"
TABLE = "af5a8a2a4f2af16b4d2f75a00d770d4eaad7154ca7fa560f51f08fd677dcf944"
EEX = "c455b812f5d06b5acc41023b790229ddbaffedb123a459580509a3df48b9ea19"
BOOKS = {2025: "37baf2b0175624e3c420f0d6ca265b14da0d6e48f4b3d459a18fcacaf0a2a6d8",
         2026: "216ce3a744f3637ab547de8685471508c832941c11bd76658691332d517bf8e7"}
FIRST, LAST = "2025-12-25", "2026-05-10"
AUCTION_FIRST = "2025-12-01"
AUCTIONS = {"Auction 4. Period CAP3 EU", "Auction 4. Period CAP3 PL", "Auction 4. Period DE"}
TERMS = "review_provider_terms"
CAPTURE = "2026-12-14T02:38:51.450057+00:00"
GAS_LINK = f"{the_gas.URL}?startDate={FIRST}&endDate={LAST}"
EEX_LINKS = {
    2025: ("https://www.eex.com/fileadmin/EEX/Downloads/Markets/Environmentals/"
           "EUA_Emission_Spot_Primary_Market_Auction_Report/Archive_Reports/"
           "emission-spot-primary-market-auction-report-2012-2025-data.zip"),
    2026: "https://public.eex-group.com/eex/eua-auction-report/emission-spot-primary-market-auction-report-2026-data.xlsx",
}


def validate(row):
    """Keep auction events distinct from delivery series and retrospective data out of forecasts."""
    if (row["terms"] != TERMS or row["usage"] != "historical_reconstruction"
            or row["native_unit"] != row["unit"] or not re.fullmatch("[0-9a-f]{64}", row["value_sha256"])
            or row.get("target_year") is not None or row.get("cutoff_utc") is not None):
        raise ValueError("Invalid commodity evidence, purpose or native unit")
    if row["field"] == "gas_day_index":
        day = date.fromisoformat(row["gas_day"])
        start, stop = (the_gas._gas_boundary(t) for t in (day, day+timedelta(days=1)))
        if (row["areas"] != ["THE"] or row["dataset"] != "THE/PricesEnergyImbalance"
                or row["series_id"] != the_gas.INDEX or row["receipt_sha256"] != GAS or row["source_sha256"] != XML
                or row["table_receipt_sha256"] != TABLE or row["availability_basis"] != "documented_snapshot"
                or row["source_ref"] != GAS_LINK or _utc(row["available_at_utc"]) != _utc(CAPTURE)
                or not FIRST <= day.isoformat() <= LAST or row["gas_day"] != day.isoformat()
                or _utc(row["delivery_start_utc"]) != start or _utc(row["delivery_end_exclusive_utc"]) != stop
                or row["native_minutes"] != (stop-start).total_seconds()/60 or _utc(row["available_at_utc"]) < stop):
            raise ValueError("Invalid gas-day delivery, index or capture time")
    elif row["field"] == "eua_primary_auction_price":
        event = datetime.fromisoformat(row["reported_time"])
        day = event.date().isoformat()
        if (row["areas"] != ["EU-ETS1"] or row["dataset"] != "EEX/EUA-primary"
                or row["contract"] != "T3PA" or row["auction"] not in AUCTIONS or row["status"] != "successful"
                or row["series_id"] != "T3PA/"+day or row["receipt_sha256"] != EEX
                or row["source_sha256"] != BOOKS.get(event.year) or not AUCTION_FIRST <= day <= LAST
                or row["source_ref"] != EEX_LINKS[event.year] or type(row["volume_tco2"]) not in (int, float)
                or event.tzinfo is not None or row["reported_timezone"] is not None
                or event.isoformat() != row["reported_time"] or row["volume_tco2"] <= 0
                or not math.isfinite(row["volume_tco2"]) or row["native_minutes"] is not None
                or {"delivery_start_utc", "delivery_end_exclusive_utc"}.intersection(row)
                or row["availability_basis"] != "historical_file_only" or row["available_at_utc"] is not None):
            raise ValueError("Invalid carbon auction, event time or availability")
    else:
        raise ValueError("Unknown historical commodity")


def receipt(path, expected):
    if _sha256(path) != expected:
        raise ValueError(f"Different source receipt {path.name}")
    return json.loads(path.read_bytes())


def gas(folder):
    archive = folder / "xml" / (FIRST+"_"+LAST)
    manifest = archive / "manifest.json"
    capture, = receipt(manifest, GAS)["captures"]
    table = receipt(folder / "current-api-receipt.json", TABLE)["public-table"]
    file = folder / "public-table.json"
    if (table["response_status"] != 200 or file.stat().st_size != table["size_bytes"]
            or _sha256(file) != table["sha256"] or _sha256(archive / capture["file"]) != XML):
        raise ValueError("Changed Trading Hub Europe table or XML")
    quotes = json.loads(file.read_bytes())
    indexed = {r["gastag"][:10]: r["gastagesindex"] for r in quotes}
    if (len(indexed) != len(quotes) or any(row["letzteAktualisierung"] is not None for row in quotes)):
        raise ValueError("Different THE gas days or table publication metadata")
    with TemporaryDirectory() as temp:
        summary = the_gas.import_the_gas_prices(manifest, Path(temp)/"full", FIRST, LAST)
        failed = the_gas.import_the_gas_prices(manifest, Path(temp)/"early", FIRST, LAST, as_of="2026-04-12T09:00Z")
        frame = pd.read_csv(Path(temp)/"full/gas_index.csv", float_precision="round_trip")
    if (summary["expected_gas_days"] != 137 or failed["populated_gas_days"] or len(frame) != 137
            or frame.gas_day.duplicated().any() or set(frame.gas_day) != set(indexed)
            or not frame.published_at_utc.isna().all()):
        raise ValueError("Unmatched gas-day archive, cutoff or availability")
    rows = []
    for record in frame.itertuples():
        if indexed[record.gas_day] != record.value or record.unit != "EUR/MWh":
            raise ValueError("THE gas-day value differs from public table")
        rows.append(source("gas_day_index", "THE/PricesEnergyImbalance", "historical_reconstruction", ["THE"],
                           record.revision_id, TERMS, receipt_sha256=GAS, table_receipt_sha256=TABLE,
                           series_id=record.series, gas_day=record.gas_day, native_minutes=record.native_minutes,
                           delivery_start_utc=record.gas_day_start_utc, delivery_end_exclusive_utc=record.gas_day_end_exclusive_utc,
                           native_unit=record.unit, availability_basis=record.availability_basis,
                           available_at_utc=record.available_at_utc, source_ref=record.source_ref,
                           value_sha256=digest([record.gas_day, record.unit, record.value])))
    return rows, {"first": FIRST, "last_inclusive": LAST, "matched_table_days": len(rows),
                  "native_day_minutes": dict(Counter(str(row["native_minutes"]) for row in rows)),
                  "xml_receipt_sha256": GAS, "table_receipt_sha256": TABLE,
                  "xml_sha256": XML, "table_sha256": table["sha256"], "source": capture["source_ref"],
                  "captured_utc": capture["available_at_utc"], "as_of_utc": failed["as_of_utc"],
                  "gas_days_available_at_cutoff": failed["populated_gas_days"]}


def auction(row, year, book, link):
    day, event, name, contract, status, value, low, high, _, _, volume = row
    if (not isinstance(day, datetime) or not isinstance(event, datetime) or day.year != year
            or event.date() != day.date() or day.time() != datetime.min.time()
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in (value, low, high, volume))
            or not 0 <= low <= value <= high or volume <= 0):
        raise ValueError("Invalid auction date, bid range or volume")
    item = source("eua_primary_auction_price", "EEX/EUA-primary", "historical_reconstruction", ["EU-ETS1"],
                  book, TERMS, series_id=contract+"/"+day.date().isoformat(), receipt_sha256=EEX,
                  source_ref=link, contract=contract, auction=name, status=status, reported_time=event.isoformat(),
                  reported_timezone=None, native_minutes=None, native_unit="EUR/tCO2", volume_tco2=volume,
                  value_sha256=digest([contract, event.isoformat(), value, volume]),
                  availability_basis="historical_file_only", available_at_utc=None)
    validate(item)
    return item


def carbon(folder):
    from hashlib import sha256
    import openpyxl

    records = receipt(folder/"commodity-audit.json", EEX)
    for record in records:
        file = folder / record["name"]
        if record["status"] != 200 or file.stat().st_size != record["bytes"] or _sha256(file) != record["sha256"]:
            raise ValueError(f"Different EEX source {file.name}")
    old, new, ngp = records
    with ZipFile(folder / old["name"]) as archive:
        member, = [name for name in archive.namelist() if name.endswith("-2025-data.xlsx")]
        earlier = archive.read(member)
    rows = []
    for year, raw, link in ((2025, earlier, old["url"]), (2026, (folder/new["name"]).read_bytes(), new["url"])):
        if sha256(raw).hexdigest() != BOOKS[year]:
            raise ValueError("Wrong auction workbook")
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Workbook contains no default style.*", category=UserWarning)
            workbook = openpyxl.load_workbook(BytesIO(raw), data_only=True, read_only=True)
        try:
            sheet, = workbook.worksheets
            data = sheet.iter_rows(min_row=6, min_col=2, max_col=12, values_only=True)
            if next(data) != ("Date", "Time", "Auction Name", "Contract", "Status", "Auction Price €/tCO2",
                              "Minimum Bid €/tCO2", "Maximum Bid €/tCO2", "Mean €/tCO2", "Median €/tCO2",
                              "Auction Volume tCO2"):
                raise ValueError("Changed EEX contract, native unit or workbook columns")
            for row in data:
                if AUCTION_FIRST <= row[0].date().isoformat() <= LAST:
                    rows.append(auction(row, year, BOOKS[year], link))
        finally:
            workbook.close()
    with (folder/ngp["name"]).open(encoding="utf-8-sig", newline="") as stream:
        dates = [row["Delivery date"] for row in csv.DictReader(stream, delimiter=";")]
    if (sorted(dates) != pd.date_range("2026-10-04", "2026-12-02").strftime("%Y-%m-%d").tolist()
            or len(rows) != 86 or len(set(r["series_id"] for r in rows)) != len(rows)):
        raise ValueError("Unexpected archive coverage for EUA or TTF")
    rows.sort(key=lambda r: r["reported_time"])
    return rows, {"first": AUCTION_FIRST, "last_inclusive": LAST, "last_event": rows[-1]["reported_time"],
                  "clock": "Workbook time without an explicit zone. Original publication unknown.",
                  "successful": dict(Counter(r["auction"] for r in rows)), "receipt_sha256": EEX,
                  "sources": [old, new], "archive_member": member, "workbook_sha256": {str(k): v for k, v in BOOKS.items()},
                  "excluded_ttf_ngp": {"source": ngp, "first": min(dates), "last": max(dates), "days": len(dates),
                                       "overlap_with_gas_days": 0}}


def build(data, original, output):
    if output.exists():
        raise FileExistsError("Use a new commodity inventory folder")
    benchmark = verified(BENCHMARKS/"source-inventory-routing-2026.json", PARENT)
    previous, base = verified_parent(original, benchmark, "routing")
    daily, index = gas(data / "raw/pilot-commodities/the")
    events, auctions = carbon(data / "raw/eex")
    additional = daily + events
    extension = {"additional": summarize(additional), "gas": index, "carbon": auctions,
                 "scope": "Historical THE gas-day index and primary EUA auctions only. No forecast inputs."}
    return national_inventory.append_inventory(original, output, previous, base, additional, extension, "commodities")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--original", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    result = build(**vars(parser.parse_args()))
    print(result["records"], result["records_sha256"])
