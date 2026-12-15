import pytest

from euroenergy import entsoe_evidence as api
from euroenergy.external_trade_inventory import MARKET, MARKET_SHA, delivery, trade_series
from euroenergy.nordic_archive import CLOCK
from euroenergy.routing_inventory import verified
from euroenergy.source_contract import summarize


REPORT = verified(MARKET, MARKET_SHA)
SOURCES = REPORT["validation_sources"]
DOCS = SOURCES["documents"]


def test_repeated_country_file_keeps_distinct_market_geography_and_retrospective_role():
    row = trade_series(("IT-Sicily", "MT"), REPORT["boundary_trade"])
    assert row["reporting_countries"] == ["IT", "MT"] and row["areas"] == ["IT-Sicily", "MT"]
    assert row["receipt_sha256"] != row["prior_manifest_sha256"]
    assert summarize([row])["forecast_eligible_records"] == 0
    for changes in ({"areas": ["IT", "MT"]}, {"usage": "validation_only"}, {"native_unit": "MW"},
                    {"positive": "export"}, {"forecast_eligible": True}, {"normalized_quarter_mw_sha256": "f"*64},
                    {"local_file_time_utc": "2026-03-16T00:00Z"}, {"receipt_sha256": row["prior_manifest_sha256"]}):
        with pytest.raises(ValueError):
            summarize([row | changes])


def test_native_meter_hours_cannot_be_counted_as_quarters_or_used_in_clearing():
    key = "A11-UA-IPS-to-RO"
    entry = DOCS[key]
    row = delivery(key, entry, SOURCES["terms"])
    assert row["native_intervals"] == 168 and row["covered_quarters"] == 672
    assert summarize([row])["records"] == 1
    for changes in ({"areas": row["areas"][::-1]}, {"native_intervals": 672}, {"native_minutes": 15},
                    {"purpose": "other"}, {"receipt_sha256": "c"*64}, {"usage": "historical_reconstruction"}):
        with pytest.raises(ValueError):
            summarize([row | changes])
    for times, role in [(CLOCK[1:], "validation_only"), (CLOCK, "historical_reconstruction")]:
        with pytest.raises(ValueError):
            api.record(entry, "A11", row["areas"], CLOCK, times, role, SOURCES["terms"], row["receipt_sha256"])


def test_failed_directions_are_not_complete_schedules():
    for key in ("A09-BG-to-TR", "A09-TR-to-BG"):
        with pytest.raises(ValueError, match="Incomplete"):
            delivery(key, DOCS[key], SOURCES["terms"])
    key = "A09-UA-IPS-to-MD"
    row = delivery(key, DOCS[key], SOURCES["terms"])
    assert summarize([row])["records"] == 1
    with pytest.raises(ValueError):
        summarize([{**row, "usage": "historical_reconstruction"}])
    entry = {**DOCS[key], "request": {**row["request"], "contract_MarketAgreement.Type": "A02"}}
    with pytest.raises(ValueError):
        delivery(key, entry, SOURCES["terms"])
