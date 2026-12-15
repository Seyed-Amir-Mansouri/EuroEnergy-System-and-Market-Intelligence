"""Source and delivery rules for the national replay panels in euroenergy.source/1."""

from functools import lru_cache
from pathlib import Path
import re

import pandas as pd

from euroenergy.entsoe_evidence import STEP, _utc
from euroenergy.history import COUNTRY_NAMES, GB_FUELS, OFFER_PRICES
from euroenergy.national_periods import clock, periods
from euroenergy.sources import replay_downloads


FIELDS = {
    "country_load": ("MW", "reported"),
    "country_generation": ("MW", "reported"),
    "country_storage_withdrawal": ("MW", "reported"),
    "country_reported_trade": ("MW", "reported"),
    "country_bilateral_import": ("MW", "reported"),
    "country_total_import": ("MW", "reported"),
    "gb_interconnector": ("MW", "reported"),
    "energy_charts_price": ("EUR/MWh", "reported"),
    "energy_charts_non_euro_price": ("UAH/MWh", "reported"),
}
TRADE_NAMES = COUNTRY_NAMES | {"Malta": "MT", "Belarus": "BY", "Russia": "RU", "Turkey": "TR"}
UNMODELLED = {"Other renewables", "Fossil peat", "Fossil oil shale"}
EXCLUDED_DERIVED = {"Residual load", "Renewable share of generation", "Renewable share of load"}
GB_LINKS = {"INTELEC", "INTEW", "INTFR", "INTGRNL", "INTIFA2", "INTIRL", "INTNED", "INTNEM", "INTNSL", "INTVKL"}


@lru_cache(maxsize=7)
def _requests(window):
    span = periods(routing=True)[window]
    return {f"{x.path.parent.name}/{x.path.name}": x for x in replay_downloads(
        Path("data"), span["calibration_start"], span["end_exclusive"])
        if x.path.parent.name != "grid" and (window == "march" or x.path.parent.name != "price")}


def identity(window, file, name):
    """Validate the supplier's own area. Keep reporter and partner in that order."""
    request = _requests(window).get(file)
    if not request:
        raise ValueError(f"Unknown source or unsupported delivery period for {file}")
    endpoint = request.path.parent.name
    region = "GB" if endpoint == "gb" else request.path.stem
    areas = [region]
    field, usage = None, "historical_reconstruction"
    if endpoint == "public_power":
        if name == "Load":
            field = "country_load"
        elif name in ("Battery Consumption", "Hydro pumped storage consumption"):
            field, usage = "country_storage_withdrawal", "validation_only"
        elif name == "Cross border electricity trading":
            field, usage = "country_reported_trade", "validation_only"
        elif name in OFFER_PRICES or name in UNMODELLED:
            field = "country_generation"
            if name in UNMODELLED:
                usage = "validation_only"
    elif endpoint == "cbet":
        if name == "sum":
            field, usage = "country_total_import", "validation_only"
        elif name in TRADE_NAMES and TRADE_NAMES[name] != region:
            field = "country_bilateral_import"
            areas.append(TRADE_NAMES[name])
            if name not in COUNTRY_NAMES or set(areas) == {"DE", "LU"}:
                usage = "validation_only"
    elif file == "gb/demand.json" and name == "ND":
        field = "country_load"
    elif file == "gb/generation.json":
        if name in GB_FUELS:
            field = "country_generation"
        elif name in GB_LINKS:
            field, usage = "gb_interconnector", "validation_only"
    elif endpoint == "price" and name == "price":
        field = "energy_charts_non_euro_price" if region == "UA-IPS" else "energy_charts_price"
        usage = "validation_only"
    if not field:
        raise ValueError(f"Unknown or inconsistent national series {file} {name}")
    unit, factor = FIELDS[field][0], 1
    if endpoint == "cbet":
        unit, factor = "GW", 1000
    return {"field": field, "usage": usage, "areas": areas, "provider": request.url,
            "parameters": request.parameters, "native_unit": unit, "multiplier": factor,
            "geography": "source_price_zone" if endpoint == "price" else "reporting_country",
            "dataset": "NESO/ND" if file == "gb/demand.json" else "Elexon/FUELHH" if endpoint == "gb"
            else "Energy-Charts/" + endpoint}


def _hash(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def validate(row, start, stop):
    window, file, name = row["national_period"], row["source_id"], row["series_id"]
    times = clock(window)
    specification = identity(window, file, name)
    step = row["native_minutes"]
    if (any(row[k] != v for k, v in specification.items()) or row["terms"] not in
            {"CC-BY-4.0", "review_provider_terms", "private_and_internal_only"}
            or start != times[0] or stop != times[-1]+STEP or row["available_at_utc"] is not None
            or row["availability_basis"] != "local_file_only" or _utc(row["local_file_time_utc"]) < stop
            or type(step) is not int or step not in (15, 30, 60) or file.startswith("gb/") and step != 30
            or not _hash(row["receipt_sha256"]) or not _hash(row["normalized_values_sha256"])
            or row["notice_sha256"] is not None and not _hash(row["notice_sha256"])):
        raise ValueError("Invalid national source, use, units, clock or coverage evidence")
    if file == "gb/generation.json":
        if (not _hash(row["selected_publications_sha256"]) or row["selection"] != "latest_archived_issue"
                or type(row["additional_versions"]) is not int or row["additional_versions"] < 0
                or not _utc(row["publication_min_utc"]) <= _utc(row["publication_max_utc"]) <= _utc(row["local_file_time_utc"])):
            raise ValueError("Invalid Elexon archived version evidence")
    cadence = pd.Timedelta(minutes=step)
    end, counts = start, {"absent_timestamp": 0, "null_value": 0}
    for gap in row["missing"]:
        left, right = _utc(gap["start"]), _utc(gap["end_exclusive"])
        if (gap["reason"] not in counts or not end <= left < right <= stop
                or left.floor(cadence) != left or right.floor(cadence) != right):
            raise ValueError("Overlapping, partial or out-of-period native gap")
        end = right
        counts[gap["reason"]] += (right-left)//cadence
    expected = (stop-start)//cadence - sum(counts.values())
    if (type(row["native_intervals"]) is not int or row["native_intervals"] != expected
            or row["covered_quarters"] != expected*(step//15) or row["missing_native"] != counts
            or row["coverage"] != ("empty" if not expected else "partial" if sum(counts.values()) else "complete")):
        raise ValueError("Inconsistent native series support")
