"""A reported auction time or a late gas snapshot never certifies day-ahead eligibility."""

from datetime import datetime
import json
from pathlib import Path

import pytest

from euroenergy import commodity_inventory as inventory
from euroenergy.source_contract import source, summarize


def gas_day():
    return source("gas_day_index", "THE/PricesEnergyImbalance", "historical_reconstruction", ["THE"],
                  inventory.XML, inventory.TERMS, receipt_sha256=inventory.GAS, table_receipt_sha256=inventory.TABLE,
                  series_id="the_vtp_daily_average", gas_day="2026-03-28", native_minutes=1380,
                  delivery_start_utc="2026-03-28T05:00Z", delivery_end_exclusive_utc="2026-03-29T04:00Z",
                  native_unit="EUR/MWh", availability_basis="documented_snapshot",
                  available_at_utc=inventory.CAPTURE, source_ref=inventory.GAS_LINK, value_sha256="b"*64)


def test_dst_and_late_capture_cannot_be_relabelled():
    item = gas_day()
    assert summarize([item])["forecast_eligible_records"] == 0
    for changes in ({"areas": ["TTF"]}, {"usage": "development"}, {"native_minutes": 1440},
                    {"unit": "EUR/GJ"}, {"available_at_utc": "2026-04-12T09:00Z"}, {"forecast_eligible": True},
                    {"series_id": "day_ahead"}, {"delivery_end_exclusive_utc": "2026-03-29T05:00Z"},
                    {"original_publication_utc": inventory.CAPTURE}, {"source_ref": "another-hub"}):
        with pytest.raises(ValueError):
            summarize([{**item, **changes}])


def test_eua_clearing_event_is_neither_a_delivery_day_nor_a_publication():
    row = [datetime(2026, 3, 5), datetime(2026, 3, 5, 11, 1, 23), "Auction 4. Period CAP3 EU",
           "T3PA", "successful", 72., 64., 74., 70., 71., 1000.]
    item = inventory.auction(row, 2026, inventory.BOOKS[2026], inventory.EEX_LINKS[2026])
    assert summarize([gas_day(), item])["records"] == 2
    assert item["reported_timezone"] is None and item["available_at_utc"] is None
    with pytest.raises(ValueError, match="Duplicate"):
        summarize([item, item])
    for changes in ({"status": "cancelled"}, {"reported_timezone": "Europe/Berlin"}, {"native_minutes": 15},
                    {"reported_time": item["reported_time"]+"+00:00"}, {"contract": "future"},
                    {"available_at_utc": "2026-03-06T00:00Z"}, {"delivery_start_utc": "2026-03-05T00:00Z"},
                    {"volume_tco2": -1}, {"areas": ["DE-LU"]}, {"revision_history_verified": True}):
        with pytest.raises(ValueError):
            summarize([{**item, **changes}])
    for index, value in ((1, datetime(2026, 3, 6, 11)), (5, 75.), (6, float("nan")), (10, 0.)):
        bad = row.copy()
        bad[index] = value
        with pytest.raises(ValueError):
            inventory.auction(bad, 2026, inventory.BOOKS[2026], inventory.EEX_LINKS[2026])


def test_historical_products_preserve_the_prior_inventory_and_exclude_ttf():
    root = Path("docs/benchmarks")
    earlier = inventory.verified(root/"source-inventory-routing-2026.json", inventory.PARENT)
    current = json.loads((root/"source-inventory-commodities-2026.json").read_bytes())
    extension = current["extension"]
    assert current["unchanged_records"] == earlier["records"] == 12757
    assert current["records"] == 12980 and current["forecast_eligible_records"] == 0
    assert extension["preceding_records_sha256"] == earlier["records_sha256"]
    assert extension["additional"]["records_by_field"] == {"eua_primary_auction_price": 86, "gas_day_index": 137}
    assert current["entsoe"] == earlier["entsoe"]
    assert extension["gas"]["native_day_minutes"] == {"1380": 1, "1440": 136}
    assert extension["gas"]["gas_days_available_at_cutoff"] == 0
    assert extension["carbon"]["excluded_ttf_ngp"]["overlap_with_gas_days"] == 0
