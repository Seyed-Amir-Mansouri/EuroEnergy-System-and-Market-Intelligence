"""Validate independent Italian study scope when reopening the versioned source inventory."""

from functools import lru_cache
from pathlib import Path
import re

from euroenergy.entsoe_evidence import _utc
from euroenergy.independent_prices import _domains
from euroenergy.italian_generation import CHARGE, PRODUCTION, ZONES
from euroenergy.italian_validation_plan import COVERAGE, COVERAGE_SHA, PIN, read_italian_plan
from euroenergy.routing_inventory import verified


MAY_INPUTS = Path("docs/benchmarks/italian-independent-may-inputs-2026.json")
MAY_SHA = "affb02a05f7bb43b357c1d69da9670d0bf8518a6e9b50d0b9a495c42865a2764"


@lru_cache(maxsize=1)
def design():
    study = read_italian_plan()
    rejected = verified(COVERAGE, COVERAGE_SHA)["issues"]
    norway = verified(MAY_INPUTS, MAY_SHA)["may"]["norway"]
    return study, rejected, norway


def _hash(value):
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{64}", value))


def directions(series):
    if not series or not set(series).issubset(set(PRODUCTION) | {k+"-load" for k in CHARGE}):
        raise ValueError("Unexpected Italian generation direction")
    for code, values in series.items():
        published = values["published_quarters"]
        inactive = values["inactive_paired_quarters"]
        if (type(published) is not int or type(inactive) is not int or min(published, inactive) < 0
                or published+inactive != 1344 or not _hash(values["published_positions_sha256"])
                or not _hash(values["published_mw_sha256"])
                or inactive and code.removesuffix("-load") not in CHARGE):
            raise ValueError("Invalid Italian series coverage or fingerprint")
    for code in CHARGE:
        left, right = series.get(code), series.get(code+"-load")
        if (left is None) != (right is None) or left and (
                left["published_quarters"]+right["published_quarters"] not in (1344, 2688)):
            raise ValueError("Missing or ambiguous paired Italian directions")


def validate(row, start, stop):
    study, rejected, norway = design()
    name = row["study_period"]
    span = study["windows"].get(name)
    if (row["plan_sha256"] != PIN or not span or _utc(row["retrieved_utc"]) < stop
            or (start, stop) != (_utc(span["calibration_start"]), _utc(span["end_exclusive"]))
            or row["missing_quarters"] or row["covered_quarters"] != 1344):
        raise ValueError("Unexpected study dates, scope or publication evidence")
    kind, areas = row["dataset"], row["areas"]
    zone = areas[0]
    role, minutes = "validation_only", 15
    if kind == "A44":
        valid = (zone in study["observed_zones"] and name+"/prices/"+zone not in rejected
                 and row["sequence"] == ("1" if zone in ("DE-LU", "AT") else "unnumbered"))
    elif kind == "A31":
        legs = {(a, b) for _, a, b, _ in _domains(study, "italian-capacity")}
        valid = name == "may" and tuple(areas) in legs and row["sequence"] == "unnumbered"
    elif kind in ("A65", "A75") and zone in ZONES:
        if name == "may":
            role = "historical_reconstruction"
        if kind == "A75":
            directions(row["directional_coverage"])
            valid = name == "may"
        else:
            valid = _hash(row.get("normalized_mw_sha256"))
    else:
        role = "historical_reconstruction"
        schedule = "-to-".join(areas)
        valid = (name == "may" and row.get("registry_sha256") == norway["registry_sha256"]
                 and row["receipt_sha256"] == norway["receipt_sha256"])
        if kind == "A09":
            if all(a.startswith("NO") for a in areas):
                minutes = 60
            valid = (valid and schedule in norway["a09_mw_sha256"]
                     and row.get("normalized_mw_sha256") == norway["a09_mw_sha256"][schedule])
        elif kind == "A65":
            valid = (valid and zone in norway["a65_vs_exp15"]
                     and row.get("normalized_mw_sha256") == norway["a65_vs_exp15"][zone]["a65_observed_mw_sha256"])
        else:
            valid = valid and kind == "A75" and zone in norway["a75"]
    if not valid or row["usage"] != role or row["native_minutes"] != minutes:
        raise ValueError("Unverified independent geography, cadence, auction or usage")
