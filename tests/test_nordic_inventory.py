"""Bounds and native-time accounting for the frozen August and October inventories."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from euroenergy.entsoe_evidence import record
from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.settlement import API, COMPONENTS
from euroenergy.nordic_demand_check import difference, swedish_displacement
from euroenergy.nordic_evidence import clocks
from euroenergy.nordic_observations import DANISH, ENDPOINT, _native
from euroenergy.nordic_plan import NORDIC_SHA256, read_nordic_plan
from euroenergy.source_contract import VERSION, summarize


FULL, WEEK = clocks(read_nordic_plan()["windows"]["october"])
ENTRY = {"created_utc": "2026-12-01T10:00Z", "retrieved_utc": "2026-12-01T10:01Z",
         "sha256": "a" * 64, "native_resolutions": ["PT15M"], "revision": "1", "document_id": "test"}
SCOPE = {"schema": VERSION, "window": "october", "plan_sha256": NORDIC_SHA256}


def test_native_gap_hours_and_overlap_are_validation_only():
    hourly = {**ENTRY, "native_resolutions": ["PT60M"]}
    short = FULL[-192:]
    missing = short[92:108]

    def capture(clock, key):
        row = record(hourly, "A65", ["DK1"], clock, clock.difference(missing), "validation_only", "terms", key * 64)
        return dict(row, purpose="national_load_gap_check", normalized_mw_sha256="b" * 64)

    row = dict(capture(FULL, "c"), overlap_check=capture(short, "d"), **SCOPE)
    assert row["native_intervals"] == 332 and row["missing_quarters"] == 16
    assert row["overlap_check"]["native_intervals"] == 44
    assert summarize([row])["records"] == 1
    for changes in ({"usage": "historical_reconstruction"}, {"native_intervals": 336}, {"window": "august"},
                    {"plan_sha256": "f" * 64}, {"retrieved_utc": "2026-03-01T00:00Z"},
                    {"gaps_utc": row["gaps_utc"] * 2}, {"missing_utc": []}, {"forecast_eligible": True},
                    {"overlap_check": {**row["overlap_check"], "areas": ["DK2"]}},
                    {"overlap_check": {**row["overlap_check"], "forecast_eligible": True}},
                    {"overlap_check": {**row["overlap_check"], "gaps_utc": []}}):
        with pytest.raises(ValueError):
            summarize([row | changes])
    with pytest.raises(ValueError, match="whole hours"):
        record(hourly, "A65", ["DK1"], FULL, FULL.delete([0, 1, 2, 4]), "validation_only", "terms", "b"*64)
    with pytest.raises(ValueError, match="Incomplete"):
        record(ENTRY, "A65", ["SE1"], WEEK, WEEK[:-1], "historical_reconstruction", "terms", "b"*64)


def test_realized_load_and_day_ahead_forecast_cannot_swap_process_or_usage():
    query = {"documentType": "A65", "processType": "A01"}
    forecast = dict(ENTRY, request=query)
    args = (["IT-North"], FULL, FULL, "validation_only", "terms", "e"*64)
    row = dict(record(forecast, "A65/A01", *args), purpose="italian_clock_check",
               normalized_mw_sha256="b"*64, **SCOPE)
    assert summarize([row])["records_by_field"] == {"day_ahead_load_forecast": 1}
    with pytest.raises(ValueError, match="realized"):
        record(forecast, "A65", *args)
    with pytest.raises(ValueError, match="day-ahead"):
        record(ENTRY, "A65/A01", *args)
    for changes in ({"process_type": "A16"}, {"usage": "historical_reconstruction"},
                    {"basis": "observed"}, {"native_minutes": 60}, {"window": "august"}):
        with pytest.raises(ValueError):
            summarize([row | changes])


def test_transit_legs_do_not_create_a_price_zone_and_calibration_stops_before_evaluation():
    def market(kind, areas, purpose):
        row = record(ENTRY, kind, areas, FULL, FULL, "validation_only", "terms", "c"*64)
        return dict(row, purpose=purpose, **SCOPE)

    leg = dict(market("A31", ["IT-Sardinia", "IT-SACODC"], "offered_capacity"), registry_sha256="f"*64)
    price = dict(market("A44", ["IT-Sardinia"], "preceding_week_calibration_and_validation"),
                 calibration_end_exclusive_utc=WEEK[0].isoformat())
    assert summarize([leg, price])["forecast_eligible_records"] == 0
    with pytest.raises(ValueError):
        summarize([dict(price, calibration_end_exclusive_utc=WEEK[1].isoformat())])
    with pytest.raises(ValueError):
        summarize([market("A44", ["IT-SACODC"], price["purpose"]) | {
            "calibration_end_exclusive_utc": WEEK[0].isoformat()}])
    with pytest.raises(ValueError):
        summarize([dict(market("A31", ["IT-Sardinia", "IT-Centre-North"], "offered_capacity"),
                        registry_sha256="f"*64)])


def test_settlement_identifiers_signs_and_unreported_fuels_are_preserved():
    common = dict(minutes=15, receipt="b"*64, raw="c"*64, retrieved=ENTRY["retrieved_utc"], provider=API,
                  terms="archived terms", mba=BIDDING_ZONE_EIC["DK1"], options_sha256="d"*64,
                  registry_sha256="e"*64)
    load = _native("october", FULL, "esett_load", ["DK1"], "EXP15-DK1", pd.DataFrame({"load": 4.}, index=FULL),
                   dataset="EXP15/Consumption", factor=-4, unreported_components=["flex"],
                   usage="historical_reconstruction", **common)
    missing = [k for k in COMPONENTS["EXP16"] if k != "other"]
    generation = _native("october", FULL, "esett_generation", ["DK1"], "EXP16-DK1",
                         pd.DataFrame({"other": 8.}, index=FULL), dataset="EXP16/Volumes", factor=4,
                         unreported_components=missing, **common)
    assert summarize([load, generation])["records"] == 2
    for changes in ({"mba": BIDDING_ZONE_EIC["DK2"]}, {"multiplier_to_mw": 4}, {"options_sha256": ""},
                    {"provider": ENDPOINT}, {"available_at_utc": ENTRY["retrieved_utc"]}):
        with pytest.raises(ValueError):
            summarize([load | changes])
    with pytest.raises(ValueError):
        summarize([generation | {"usage": "historical_reconstruction"}])
    with pytest.raises(ValueError):
        summarize([generation | {"components": ["wind", "other"],
                                 "unreported_components": [k for k in missing if k != "wind"]}])


def test_great_belt_counts_native_hours_and_keeps_both_end_signs():
    hours = WEEK[::4]
    rows = []
    for area, name, sign in (("DK1", "west_mw", -1), ("DK2", "east_mw", 1)):
        values = pd.DataFrame({name: np.arange(168.)}, index=hours)
        rows.append(_native("october", WEEK, "energinet_end_flow", ["DK1", "DK2"], area, values,
                            minutes=60, factor=sign, receipt="b"*64, raw="c"*64, retrieved=ENTRY["retrieved_utc"],
                            provider=ENDPOINT, dataset=DANISH, terms="review_provider_terms", part="week"))
    assert summarize(rows)["records"] == 2
    assert all(r["native_intervals"] == 168 for r in rows)
    for changes in ({"multiplier_to_mw": 1}, {"series_id": "DK2"}, {"part": "calibration"},
                    {"areas": ["DK2", "DK1"]}, {"usage": "historical_reconstruction"}, {"native_unit": "MW"}):
        with pytest.raises(ValueError):
            summarize([rows[0] | changes])
    with pytest.raises(ValueError, match="Duplicate"):
        summarize(rows + [rows[0]])


def test_load_comparison_preserves_gaps_and_counts_reallocation_once():
    index = WEEK[:4]
    national = pd.Series(40., index=index)
    actual = pd.DataFrame({"SE1": 14., "SE2": 26.}, index=index)
    shares = pd.DataFrame({"SE2": 18., "SE1": 18.}, index=index)
    assert swedish_displacement(national, shares, actual) == 6.
    with pytest.raises(ValueError, match="national demand"):
        swedish_displacement(national, shares, actual + 1.)
    with pytest.raises(ValueError, match="national demand"):
        swedish_displacement(national[::2], shares.iloc[::2], actual.iloc[::2])
    missing = national.copy()
    missing.iloc[2] = np.nan
    summary = difference(missing, national + 1)
    assert summary["common_intervals"] == 3 and summary["mean_absolute_difference_mw"] == 1
    with pytest.raises(ValueError):
        difference(national, missing)
    with pytest.raises(ValueError):
        difference(missing, national.iloc[::-1])


def test_checked_inventory_preserves_prior_evidence_and_native_support():
    def report(name):
        return json.loads((Path("docs/benchmarks") / (name + ".json")).read_bytes())

    previous = report("source-inventory-france-nuclear-2026")
    current = report("source-inventory-nordic-2026")
    info = current["extension"]
    assert current["schema"] == VERSION and info["plan_sha256"] == NORDIC_SHA256
    assert current["unchanged_records"] == previous["records"] == 7748
    assert info["preceding_records_sha256"] == previous["records_sha256"]
    assert current["records"] == previous["records"] + info["additional"]["records"] == 8119
    assert current["forecast_eligible_records"] == 0
    assert current["entsoe"]["documents"] == 555 and current["entsoe"]["unique_delivery_scopes"] == 531
    for key in ("gfs_receipts_sha256", "planning_files_sha256"):
        assert current[key] == previous[key]
    controls = report("nordic-national-controls-2026")["windows"]
    for window, span in read_nordic_plan()["windows"].items():
        item = info["windows"][window]
        assert all(item[k] == v for k, v in span.items())
        assert sum(a["network_buses"] for a in item["grid"].values()) == 1161
        for country in item["grid"].values():
            assert country["network_buses"] == sum(country["buses_per_zone"].values()) == sum(
                country[k] for k in ("geographic_candidates", "inferred_from_domestic_connectivity",
                                     "electrical_terminals", "zero_injection_reporting_cuts")
            )
        entsoe = item["entsoe"]["delivery"]
        counts = entsoe["by_dataset"]
        assert entsoe["documents"] - entsoe["unique_delivery_scopes"] == 8
        assert counts["A09"]["source_cadences_minutes"] == {"15": 36, "60": 12}
        assert counts["A09"]["native_intervals"] == 36*1344 + 12*336
        assert counts["A11"]["native_intervals"] == 24*672
        assert counts["A31"]["native_intervals"] == 16*1344
        assert counts["A44"]["native_intervals"] == 38*1344
        assert item["national"]["base_manifest_sha256"] == controls[window]["base_manifest_sha256"]
        assert item["national"]["unavailable_inputs"] == controls[window]["unavailable_inputs"]
        demand = item["national"]["evaluation_demand"]
        assert demand["NO"]["entsoe_a65"]["max_absolute_difference_mw"] <= .05
        assert demand["SE"]["entsoe_a65"]["max_absolute_difference_mw"] == 0
        if window == "august":
            swedish = report("august-2026-nordic-replay")["swedish_demand"]
            assert demand["SE"]["reallocated_mwh"] == pytest.approx(swedish["reallocated_mwh"], abs=1e-6)
            assert all(d["observed_quarters"] == 672 for d in demand.values())
            assert item["entsoe"]["norwegian_retry"]["discarded_batch_size"] == 38
        else:
            assert counts["A65"]["missing_quarters"] == 56
            assert counts["A65/A01"]["native_intervals"] == 7*1344
            assert demand["DK"]["energinet_gross_hourly"]["common_intervals"] == 164
            assert demand["BG"]["native_intervals"] == 162
            assert sum(len(d["missing_utc"]) for d in demand.values()) == 40
            checks = item["entsoe"]["load_checks"]
            assert checks["overlapping_subsets"] == 3 and len(checks["unresolved_italian_quarters_utc"]) == 8
            assert controls[window]["all"] is None
