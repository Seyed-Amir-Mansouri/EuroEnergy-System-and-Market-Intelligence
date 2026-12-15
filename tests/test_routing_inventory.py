"""Preserve original inventory scope and independently verify routing-period support and reporter conflicts."""

import json
from pathlib import Path

import pandas as pd
import pytest

from euroenergy import routing_inventory
from euroenergy.german_swedish_exchange import requests_for
from euroenergy.national_contract import identity
from euroenergy.national_periods import clock, periods
from euroenergy.routing_plan import PLAN_DIGEST, read_routing_plan


def test_routing_weeks_are_opt_in_and_never_request_national_prices():
    earlier = periods()
    all_windows = periods(routing=True)
    assert list(earlier) == ["march", "july", "august", "october", "november"]
    assert {k: all_windows[k] for k in earlier} == earlier
    assert set(all_windows)-set(earlier) == {"june", "september"}
    for name, period in read_routing_plan()["windows"].items():
        times = clock(name)
        assert len(times) == 1344 and times[672] == pd.Timestamp(period["start"])
        assert times[0] == pd.Timestamp(period["calibration_start"])
        assert times[-1]+pd.Timedelta(minutes=15) == pd.Timestamp(period["end_exclusive"])
        with pytest.raises(ValueError, match="unsupported"):
            identity(name, "price/DE-LU.json", "price")
        assert identity(name, "public_power/IE.json", "Fossil peat")["usage"] == "validation_only"
        requests = requests_for(name)
        assert len(requests) == 4 and {q["documentType"] for q in requests.values()} == {"A11", "A09"}
        assert all(q["periodStart"] == times[0].strftime("%Y%m%d%H%M") for q in requests.values())
    with pytest.raises(ValueError):
        clock("april")


def test_seven_period_inventory_is_bound_to_both_coverage_reports(tmp_path):
    path = Path("docs/benchmarks")
    earlier = routing_inventory.verified(path/"source-inventory-national-2026.json", routing_inventory.PARENT)
    baseline = routing_inventory.verified(path/"routing-independent-national-2026.json", routing_inventory.COVERAGE)
    result = json.loads((path/"source-inventory-routing-2026.json").read_bytes())
    extension = result["extension"]
    assert result["unchanged_records"] == earlier["records"] == 11556
    assert extension["preceding_records_sha256"] == earlier["records_sha256"]
    assert extension["plan_sha256"] == PLAN_DIGEST and extension["coverage_sha256"] == routing_inventory.COVERAGE
    assert result["records"] == result["unchanged_records"] + extension["additional"]["records"] == 12757
    assert result["forecast_eligible_records"] == 0
    assert result["entsoe"]["documents"] == earlier["entsoe"]["documents"] + 8
    for name, row in extension["windows"].items():
        expected = baseline["windows"][name]
        span = read_routing_plan()["windows"][name]
        routing_inventory.check_coverage(span, expected, row)
        with pytest.raises(ValueError, match="reporters"):
            routing_inventory.check_coverage(span, expected, {**row, "unavailable_inputs": []})
        omitted = {**expected, "public_power_load_gaps": {**expected["public_power_load_gaps"], "LT": {
            **expected["public_power_load_gaps"]["LT"], "missing_utc": []}}}
        with pytest.raises(ValueError, match="coverage"):
            routing_inventory.check_coverage(span, omitted, row)
        assert row["commercial"]["paired"] == 68 and row["commercial"]["importer_series"] == 76
        comparisons = row["commercial"]["de_lu_se4"]
        assert sum(r["disagreeing_quarters"] for r in comparisons.values()) == {"june": 453, "september": 130}[name]
        for week in comparisons.values():
            assert week["reported_zero_when_other_side_nonzero"] == {"DE": 0, "SE": week["disagreeing_quarters"]}
            assert week["A09_minus_A11"]["quarters"] == 672
        assert comparisons["evaluation"]["DE_minus_A09"]["mae_mw"] < comparisons["evaluation"]["SE_minus_A09"]["mae_mw"]
    fake = tmp_path / "fake.json"
    fake.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Different benchmark"):
        routing_inventory.verified(fake, routing_inventory.COVERAGE)
