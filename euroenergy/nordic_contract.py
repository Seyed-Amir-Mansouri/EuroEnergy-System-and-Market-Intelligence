"""Restrictions on the two frozen Nordic periods in the versioned source inventory."""

from functools import lru_cache
import re

import pandas as pd

from euroenergy import settlement, svk_meter
from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.entsoe_evidence import KINDS, _utc, validate_delivery
from euroenergy.independent_prices import _domains
from euroenergy.nordic_observations import DANISH, ENDPOINT
from euroenergy.nordic_plan import NORDIC_SHA256, read_nordic_plan
from euroenergy.source_contract import digest


@lru_cache(maxsize=1)
def _design():
    return read_nordic_plan()


def _hash(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _provider(row, start, stop, first, week, end):
    field, areas, name = row["field"], row["areas"], row["series_id"]
    kind = row["dataset"]
    usage = "validation_only"
    if field.startswith("esett_"):
        area, = areas
        load = field == "esett_load"
        product = "EXP15" if load else "EXP16"
        if load or area.startswith("SE"):
            usage = "historical_reconstruction"
        missing = row["unreported_components"]
        parts = [p for p in settlement.COMPONENTS[product] if p not in missing]
        valid = (area in {"DK1", "DK2", *svk_meter.AREAS} and row["mba"] == BIDDING_ZONE_EIC[area]
                 and (load or not area.startswith("DK") or parts == ["other"])
                 and row["provider"] == settlement.API and kind == product + "/" + settlement.PRODUCTS[product]
                 and name == product + "-" + area and _hash(row["options_sha256"]) and _hash(row["registry_sha256"])
                 and len(set(missing)) == len(missing) and set(missing) < set(settlement.COMPONENTS[product])
                 and row["components"] == (["load"] if load else parts) and (start, stop) == (first, end))
        unit, minutes, multiplier = "MWh", 15, -4 if load else 4
    elif field == "svk_physical_flow":
        hashes = row["batch_sha256"]
        expected = set(pd.date_range(week, end, freq="12h", inclusive="left").strftime("%Y%m%dT%H%MZ.json"))
        valid = (name in _design()["validation"]["meter_quarters_utc"][-3:] and areas == name.split("--")
                 and kind == svk_meter.RESOURCE and row["provider"] == svk_meter.SOURCE
                 and row["terms"] == "CC-BY-4.0" and row["components"] == [name]
                 and set(hashes) == expected and all(_hash(h) for h in hashes.values())
                 and row["source_sha256"] == digest(hashes) and (start, stop) == (week, end))
        unit, minutes, multiplier = "MW", 15, 1
    else:
        span = {"week": (week, end), "calibration": (first, week)}
        flow = field == "energinet_end_flow"
        unit, minutes, multiplier = "MWh", 60, -1 if flow and name == "DK1" else 1
        components = [name]
        if flow:
            components = ["west_mw" if name == "DK1" else "east_mw"]
        elif field == "energinet_generation":
            usage = "historical_reconstruction"
            components = ["wind", "windOffshore", "solar", "thermal"]
        valid = (name in ("DK1", "DK2") and areas == (["DK1", "DK2"] if flow else [name])
                 and kind == DANISH and row["provider"] == ENDPOINT and row["components"] == components
                 and span.get(row["part"]) == (start, stop) and (not flow or start == week))
    if (not valid or row["usage"] != usage or row["native_unit"] != unit or row["native_minutes"] != minutes
            or row["multiplier_to_mw"] != multiplier or row["available_at_utc"] is not None
            or type(row["native_intervals"]) is not int
            or row["native_intervals"] != (stop-start) // pd.Timedelta(minutes=minutes)):
        raise ValueError("Invalid native settlement or physical meter series")


def _api(row, start, stop, first, week, end):
    kind, areas = row["dataset"], row["areas"]
    purpose = row["purpose"]
    check = row.get("overlap_check")
    zones = _design()["observed_zones"]
    if kind == "A44":
        valid = (areas[0] in zones and purpose == "preceding_week_calibration_and_validation"
                 and _utc(row["calibration_end_exclusive_utc"]) == week)
    elif kind == "A31":
        legs = {(a, b) for _, a, b, _ in _domains(_design(), "italian-capacity")}
        valid = (tuple(areas) in legs and purpose == "offered_capacity" and _hash(row["registry_sha256"]))
    elif kind == "A11":
        links = _design()["validation"]["meter_quarters_utc"]
        first = week
        valid = ("--".join(sorted(areas)) in links and purpose == (
            "svk_cross_check" if all(a.startswith("SE") for a in areas) else "meter_comparison"))
    elif row["usage"] == "historical_reconstruction":
        country = {"zonal_reconstruction": "NO", "swedish_observation_check": "SE"}.get(purpose)
        valid = (kind in {"A09", "A65", "A75"} and country and any(a.startswith(country) for a in areas)
                 and all(a in zones or kind == "A09" for a in areas)
                 and _hash(row["registry_sha256"]))
    elif purpose == "italian_clock_check":
        valid = (row["window"] == "october" and kind in {"A65", "A65/A01"} and areas[0].startswith("IT-")
                 and areas[0] in zones and row["native_minutes"] == 15 and not row["missing_quarters"])
    else:
        valid = (kind == "A65" and purpose == "national_load_gap_check" and row["window"] == "october"
                 and areas[0] in ("BG", "DK1", "DK2") and row["native_minutes"] == 60 and bool(check))
        if valid:
            short = end - pd.Timedelta(days=2)
            validate_delivery(check, short, end)
            valid = (all(check[key] == row[key] for key in (
                "areas", "eic", "dataset", "field", "purpose", "basis", "unit", "usage", "native_minutes",
                "gaps_utc", "revision_history_verified", "original_publication_utc", "forecast_eligible",
                "availability_basis", "terms"))
                and _utc(check["delivery_start_utc"]) == short and _utc(check["delivery_end_exclusive_utc"]) == end
                and all(_hash(check[k]) for k in ("receipt_sha256", "source_sha256", "normalized_mw_sha256"))
                and _utc(check["retrieved_utc"]) >= end and check["document_revision"]
                and check["receipt_sha256"] != row["receipt_sha256"])
    if (not valid or (start, stop) != (first, end) or (check and purpose != "national_load_gap_check")
            or kind in {"A11", "A65", "A65/A01", "A09"} and not _hash(row["normalized_mw_sha256"])):
        raise ValueError("Invalid Nordic document purpose, overlap or delivery window")


def validate(row, start, stop):
    span = _design()["windows"].get(row.get("window"))
    if (not span or row.get("plan_sha256") != NORDIC_SHA256 or row["availability_basis"] != "retrospective_capture"
            or row["eic"] != [BIDDING_ZONE_EIC[a] for a in row["areas"]] or _utc(row["retrieved_utc"]) < stop
            or not _hash(row["receipt_sha256"])):
        raise ValueError("Invalid independent window, area or receipt")
    first, week, end = (_utc(span[k]) for k in ("calibration_start", "start", "end_exclusive"))
    if row["field"].startswith(("esett_", "energinet_", "svk_")):
        if row["dataset"] in KINDS or not _hash(row["normalized_mw_sha256"]):
            raise ValueError("Invalid normalized observations")
        _provider(row, start, stop, first, week, end)
    elif row["dataset"] in KINDS:
        _api(row, start, stop, first, week, end)
    else:
        raise ValueError("Unexpected Nordic dataset")
