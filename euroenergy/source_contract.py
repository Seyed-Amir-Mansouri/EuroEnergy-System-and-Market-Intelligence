"""Versioned provenance for evidence used in replay, development and planning studies."""

from collections import Counter
import hashlib
import json
import re

import pandas as pd

from euroenergy.entsoe_evidence import KINDS, _utc, validate_delivery
from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy import national_contract


VERSION = "euroenergy.source/1"
PRODUCTS = {name: (unit, basis) for name, unit, basis in KINDS.values()}
PRODUCTS.update(national_contract.FIELDS)
PRODUCTS.update({
    "external_net_import": ("MW", "reported"),
    "actual_generation_by_unit": ("MW", "observed"),
    "registered_generation_capacity": ("MW", "registered"),
    "annual_capacity_by_type": ("MW", "registered"),
    "annual_production_unit_capacity": ("MW", "registered"),
    "gas_day_index": ("EUR/MWh", "reported"),
    "eua_primary_auction_price": ("EUR/tCO2", "reported"),
    "jao_remaining_margin": ("MW", "published_constraint"),
    "jao_border_projection": ("MW", "published_coefficients"),
    "jao_cleared_position": ("MW", "market_result"),
    "jao_cleared_flow": ("MW", "market_result"),
    "esett_load": ("MW", "settlement"),
    "esett_generation": ("MW", "settlement"),
    "energinet_generation": ("MW", "settlement"),
    "energinet_gross_consumption": ("MW", "settlement"),
    "energinet_end_flow": ("MW", "observed"),
    "svk_physical_flow": ("MW", "observed"),
    "gfs_temperature_c": ("degC", "forecast"),
    "gfs_wind_speed_cubed": ("m3/s3", "forecast"),
    "gfs_shortwave_w_per_m2": ("W/m2", "forecast"),
    "outage_available_capacity": ("MW", "reconstructed"),
    "planning_demand": ("MW", "scenario_assumption"),
    "renewable_capacity_factor": ("fraction", "scenario_assumption"),
    "storage_energy": ("MWh", "scenario_assumption"),
    "storage_charge": ("MW", "scenario_assumption"),
    "storage_discharge": ("MW", "scenario_assumption"),
    "fuel_price": ("EUR/GJ", "scenario_assumption"),
    "carbon_price": ("EUR/tCO2", "scenario_assumption"),
})
ENTSOE_FIELDS = {name for name, _, _ in KINDS.values()}
RTE_FIELDS = ("consommation", "thermique", "nucleaire", "eolien", "solaire", "hydraulique", "pompage",
              "bioenergies", "ech_physiques")
PRODUCTS.update({"rte_" + key: ("MW", "consolidated") for key in RTE_FIELDS})


def digest(obj):
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def source(field, dataset, usage, areas, source_sha256, terms, **metadata):
    """Never infer first publication or permission to train from an archive timestamp."""
    unit, basis = PRODUCTS[field]
    return {"schema": VERSION, "field": field, "unit": unit, "basis": basis, "usage": usage,
            "areas": list(areas), "dataset": dataset, "source_sha256": source_sha256, "terms": terms,
            "original_publication_utc": None, "revision_history_verified": False, "forecast_eligible": False,
            **metadata}


def _validate(row):
    field = row["field"]
    if (row["schema"] != VERSION or field not in PRODUCTS
            or (row["unit"], row["basis"]) != PRODUCTS[field] or not row["dataset"] or not row["terms"]
            or not re.fullmatch("[0-9a-f]{64}", row["source_sha256"]) or not row["areas"]
            or any(not a for a in row["areas"]) or len(set(row["areas"])) != len(row["areas"])):
        raise ValueError(f"Invalid source identity, geography or units for {field}")
    if (row["forecast_eligible"] is not False or row["original_publication_utc"] is not None
            or row["revision_history_verified"] is not False):
        raise ValueError("This inventory cannot certify forecast eligibility or original publication")
    if field in {"annual_capacity_by_type", "annual_production_unit_capacity"}:
        from euroenergy.annual_capacity_inventory import validate

        validate(row)
        return
    if field in {"registered_generation_capacity", "actual_generation_by_unit"} and row["areas"] == ["FR"]:
        from euroenergy.french_unit_inventory import validate

        validate(row)
        return
    if field == "registered_generation_capacity":
        from euroenergy.zone_configuration import validate

        validate(row)
        return
    if field in {"gas_day_index", "eua_primary_auction_price"}:
        from euroenergy.commodity_inventory import validate

        validate(row)
        return
    if row["basis"] == "scenario_assumption":
        year = row["target_year"]
        minutes = 60 if field in {"planning_demand", "renewable_capacity_factor"} else None
        if (row["usage"] != "planning" or year not in (2026, 2028, 2030, 2035, 2040, 2050)
                or row["native_minutes"] != minutes or row["availability_basis"] != "scenario_edition"
                or "delivery_start_utc" in row or "delivery_end_exclusive_utc" in row
                or row["available_at_utc"] is not None or not row["edition"]):
            raise ValueError("Planning inputs must retain their target year and native time basis")
        if field in {"fuel_price", "carbon_price"}:
            base = 2023 if year == 2026 else 2024
            if year in (2026, 2028):
                native = f"{base} €/ton" if field == "carbon_price" else f"{base} €/GJ"
            else:
                native = "EUR/tCO2" if field == "carbon_price" else "EUR/net GJ"
            if row["currency_base_year"] != base or row["native_unit"] != native:
                raise ValueError("Wrong monetary base year or native unit")
        else:
            series = row["series"]
            if (not series or len(series) != len(set(series))
                    or {s.split(":")[0] for s in series} != set(row["areas"])
                    or (minutes == 60 and row["hours_per_series"] != 8760)):
                raise ValueError("Inconsistent planning areas or native standard year")
        return
    start, stop = (_utc(row[key]) for key in ("delivery_start_utc", "delivery_end_exclusive_utc"))
    if start >= stop:
        raise ValueError("Empty delivery window")
    if (field == "external_net_import" or row.get("purpose") == "external_trade_comparison"
            or field in ENTSOE_FIELDS and "market_sha256" in row):
        from euroenergy.external_trade_inventory import validate

        validate(row)
        if field == "external_net_import":
            return
    if field == "actual_generation_by_unit":
        from euroenergy.swiss_unit_inventory import validate

        validate(row, start, stop)
        return
    if field in national_contract.FIELDS:
        national_contract.validate(row, start, stop)
        return
    if field.startswith("jao_"):
        from euroenergy.jao_evidence import validate

        validate(row, start, stop)
        return
    if (field.startswith(("esett_", "energinet_", "svk_"))
            or field in ENTSOE_FIELDS and ("window" in row or "overlap_check" in row)):
        from euroenergy.nordic_contract import validate

        validate(row, start, stop)
        if field not in ENTSOE_FIELDS:
            return
    if field.startswith("rte_"):
        from euroenergy.french_archive import SERIES
        from euroenergy.french_geography import REGIONS

        code = row["insee_region"]
        valid = (row["dataset"] == SERIES and code in REGIONS
                 and start in {pd.Timestamp("2026-03-16T00:00Z"), pd.Timestamp("2026-03-23T00:00Z")}
                 and (row["usage"] == "validation_only" or stop <= pd.Timestamp("2026-03-23T00:00Z")))
        if "french_window" in row:
            from euroenergy.french_windows import FINGERPRINT, PRODUCTS as DATASETS, period

            purpose = row["purpose"]
            times = period(row["french_window"], purpose)
            valid = (row["plan_sha256"] == FINGERPRINT and (start, stop) == times and purpose in DATASETS
                     and row["dataset"] == DATASETS[purpose]
                     and (code == "FR" if purpose == "national" else code in REGIONS)
                     and (purpose != "evaluation" or row["usage"] == "validation_only"))
        if (not valid or row["areas"] != ["FR"]
                or row["series_id"] != code + "/" + field[4:] or row["native_minutes"] != 30
                or row["availability_basis"] != "retrospective_capture" or _utc(row["available_at_utc"]) < stop
                or row["usage"] not in {"historical_reconstruction", "validation_only"}
                or (field == "rte_ech_physiques" and row["usage"] != "validation_only")
                or stop - start != pd.Timedelta(days=7)):
            raise ValueError("Invalid RTE regional time, geography or use")
        return
    if field == "outage_available_capacity" and row["areas"] == ["FR"]:
        from math import isfinite

        from euroenergy.entsoe_outages import ARCHIVE_ITEM

        cutoff = _utc(row["cutoff_utc"])
        if (row["dataset"] != ARCHIVE_ITEM or row["usage"] != "historical_reconstruction"
                or row["eic"] != [BIDDING_ZONE_EIC["FR"]] or row["area_type"] != "BZN/CTA"
                or row["production_type"] != "Nuclear" or row["asset_type"] != "GENERATION"
                or row["availability_basis"] != "version_publication" or row["native_minutes"] is not None
                or row["available_at_utc"] is not None or _utc(row["version_published_utc"]) > cutoff
                or cutoff != start.floor("D") - pd.Timedelta(days=1) or stop > start.floor("D") + pd.Timedelta(days=1)
                or start < pd.Timestamp("2026-03-23T00:00Z") or stop > pd.Timestamp("2026-03-30T00:00Z")
                or _utc(row["segment_start_utc"]) > start or stop > _utc(row["segment_end_utc"])
                or not row["instance_code"] or not row["asset_code"]
                or type(row["revision"]) is not int or row["revision"] < 1
                or not isfinite(row["available_capacity_mw"]) or row["available_capacity_mw"] < 0
                or not re.fullmatch("[0-9a-f]{64}", row.get("assignment_sha256", ""))
                or not re.fullmatch("[0-9a-f]{64}", row["revision_archive_sha256"])):
            raise ValueError("Invalid French nuclear notice, version cutoff, units or historical use")
        return
    if field in ENTSOE_FIELDS:
        from euroenergy.external_validation_plan import PIN as external_plan

        validate_delivery(row, start, stop)
        if ("external_period" in row or row.get("plan_sha256") == external_plan
                or row.get("purpose") == "terna_coverage_check"):
            from euroenergy.external_validation_inventory import validate

            validate(row)
        if "study_period" in row:
            from euroenergy.italian_independent_contract import validate

            validate(row, start, stop)
        if "national_period" in row or row.get("purpose") == "cross_reporter_check":
            from euroenergy.german_swedish_exchange import EXISTING, LINK, RECEIPTS
            from euroenergy.national_periods import clock

            name = row.get("national_period")
            panel = clock(name)
            if (start != panel[0] or stop != panel[-1]+pd.Timedelta(minutes=15)
                    or row.get("purpose") != "cross_reporter_check" or row["usage"] != "validation_only"
                    or row["dataset"] not in ("A11", "A09") or name in EXISTING and row["dataset"] == "A09"
                    or set(row["areas"]) != set(LINK) or row["receipt_sha256"] != RECEIPTS[name]
                    or row["native_minutes"] != 15 or _utc(row["retrieved_utc"]) < stop
                    or not re.fullmatch("[0-9a-f]{64}", row.get("normalized_mw_sha256", ""))):
                raise ValueError("Invalid DE-LU and SE4 verification scope")
        if (row["usage"] not in {"historical_reconstruction", "validation_only"}
                or row["availability_basis"] != "retrospective_capture" or not row["document_revision"]
                or KINDS[row["dataset"]][0] != field or [BIDDING_ZONE_EIC[a] for a in row["areas"]] != row["eic"]
                or row["dataset"] in {"A11", "A31", "A44", "A65/A01"} and row["usage"] != "validation_only"
                or not re.fullmatch("[0-9a-f]{64}", row["receipt_sha256"])):
            raise ValueError("Historical observations cannot enter forecast features")
        return
    cutoff = _utc(row["cutoff_utc"])
    if (row["usage"] != "development" or row["areas"] != ["DE-LU"] or cutoff >= start
            or start < pd.Timestamp("2025-12-31T23:00Z")
            or stop > pd.Timestamp("2026-04-12T22:00Z")):
        raise ValueError("Development evidence outside its time or geographic scope")
    if field == "outage_available_capacity":
        if (row["availability_basis"] != "version_publication" or row["native_minutes"] is not None
                or _utc(row["version_published_utc"]) > cutoff or row["revision"] < 1
                or row["available_at_utc"] is not None or not _utc(row["segment_start_utc"]) <= start
                or stop > _utc(row["segment_end_utc"]) or row["eic"] != [BIDDING_ZONE_EIC["DE-LU"]]):
            raise ValueError("Invalid or late outage version")
    elif (row["availability_basis"] != "http_last_modified" or row["native_minutes"] != 180
          or not _utc(row["run_utc"]) <= _utc(row["available_at_utc"]) <= cutoff):
        raise ValueError("Invalid or late weather proxy")


def summarize(rows):
    if not rows:
        raise ValueError("Empty source inventory")
    counts, seen = Counter(), set()
    for row in rows:
        _validate(row)
        key = (row["dataset"], row["field"], tuple(row["areas"]), row["usage"], row.get("target_year"),
               row.get("delivery_start_utc"), row.get("delivery_end_exclusive_utc"),
               row.get("instance_code"), row.get("series_id"), row.get("receipt_sha256"))
        if key in seen:
            raise ValueError(f"Duplicate evidence for {row['field']}")
        seen.add(key)
        counts[row["field"]] += 1
    return {"schema": VERSION, "records": len(rows), "records_sha256": digest(rows),
            "records_by_field": dict(sorted(counts.items())), "forecast_eligible_records": 0}
