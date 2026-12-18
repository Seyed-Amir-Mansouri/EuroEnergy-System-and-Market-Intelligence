"""Synthetic gap checks. No external records or evaluation labels."""

import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from scripts.formation_v2_gaps import ZONES, hourly_comparison, public_power, settlement, trace_gaps


def clock():
    return pd.date_range("2026-03-23", periods=12, freq="15min", tz="UTC")


def test_only_four_observed_quarters_make_one_comparable_mwh_total():
    raw = pd.Series([0., 4, 8, 12, 4, None, 1, None, None, None, None, None], index=clock())
    area = pd.DataFrame([[2, 5], [800, 700], [100, 30]], index=clock()[::4], columns=ZONES)
    row = hourly_comparison(raw, area)
    assert row["complete_hours"] == row["partial_hours"] == row["missing_hours"] == 1
    assert row["zero_quarters"] == 1
    assert row["partial_missing_quarters"] == 2 and row["missing_quarters"] == 6
    assert row["national_mwh_complete_hours"] == 6
    assert row["complete_bias_mwh"] == row["complete_mae_mwh"] == 1
    assert row["settlement_mwh_missing_hours"] == {"DK1": 100, "DK2": 30}
    assert row["settlement_mwh_complete_hours"] == {"DK1": 2, "DK2": 5}
    assert raw.isna().sum() == 6


def test_truncated_source_is_neither_a_zero_reading_nor_a_zero_error():
    raw = pd.Series(np.nan, index=clock())
    area = pd.DataFrame(1., index=clock()[::4], columns=ZONES)
    row = hourly_comparison(raw, area)
    assert row["zero_quarters"] == row["complete_hours"] == 0
    assert row["national_mwh_complete_hours"] is row["complete_mae_mwh"] is row["complete_bias_mwh"] is None
    assert row["missing_hours"] == 3 and row["missing_quarters"] == 12


@pytest.mark.parametrize("defect", ["offset", "gap", "duplicate", "area", "nan", "negative"])
def test_mismatched_clocks_or_areas_and_invalid_volumes_cannot_be_substituted(defect):
    raw = pd.Series(1., index=clock())
    area = pd.DataFrame(1., index=clock()[::4], columns=ZONES)
    if defect == "offset":
        area.index += pd.Timedelta(minutes=15)
    elif defect == "gap":
        raw = raw.drop(raw.index[2])
    elif defect == "duplicate":
        area.index = [area.index[0], area.index[0], area.index[2]]
    elif defect == "area":
        area.columns = ["DK1", "NO1"]
    else:
        area.iloc[1, 0] = np.nan if defect == "nan" else -1.
    with pytest.raises(ValueError):
        hourly_comparison(raw, area)


def test_wrong_request_is_rejected_before_provider_payload_access(tmp_path):
    name = "ProductionConsumptionSettlement-week-limit500"
    (tmp_path/f"{name}.receipt.json").write_text(json.dumps({"url": "https://example.org?start=2026-04-15"}))
    with pytest.raises(ValueError, match="settlement period"):
        settlement(tmp_path, "week", clock(), {})
    record = dict(path="archive/public_power/DK.json", status="available",
                  url="https://api.energy-charts.info/public_power", parameters={"country": "dk"})
    with pytest.raises(ValueError, match="public_power request"):
        public_power(tmp_path, [record], "DK", clock(), {"Solar"})


def test_demand_interpolation_verified_across_both_areas_without_replacing_raw_gaps():
    raw = pd.DataFrame({"Load": np.arange(12, dtype=float), "Solar": np.zeros(12)}, index=clock())
    raw.iloc[2:4, 0] = np.nan
    raw.iloc[5, 1] = np.nan
    national = SimpleNamespace(clock=clock(), areas=pd.Index(["DK"]),
                               offers=pd.DataFrame(index=["DK/Solar"]),
                               values=dict(available_mw=np.zeros((12, 1)), demand_mw=np.arange(12.)[:, None]))
    joint = SimpleNamespace(areas=pd.Index(ZONES), values=dict(demand_mw=np.outer(np.arange(12.), [.4, .6])))
    evidence = dict(national_gaps={"proxy": {"DK/Solar": {"missing": 1, "negative": 0}}},
                    national={"interpolated_by_area": {"DK": 2}})
    missing, demand = trace_gaps({"DK": raw}, evidence, national, joint)
    assert missing == {"DK/Solar": [clock()[5].isoformat()]}
    assert demand["DK"][0]["left_utc"] == clock()[1].isoformat()
    assert demand["DK"][1]["right_utc"] == clock()[4].isoformat()
    assert raw.isna().sum().sum() == 3
    joint.values["demand_mw"][2, 1] += 1
    with pytest.raises(ValueError, match="interpolated load"):
        trace_gaps({"DK": raw}, evidence, national, joint)
