import json
from pathlib import Path

import pandas as pd
import pytest

from euroenergy.european_evidence import errors, paired, sensitivity
from euroenergy.sources import _sha256


def test_joint_panel_weights_observations_and_requires_matching_counts():
    left = [dict(count=3, mae=24.), dict(count=1, mae=4.)]
    right = [dict(count=3, mae=16.), dict(count=1, mae=8.)]
    assert paired(left, right) == dict(count=4, national=19., joint=14., joint_minus_national=-5.)
    with pytest.raises(ValueError):
        paired(left, right[::-1])
    with pytest.raises(ValueError):
        paired([dict(count=1, mae=0)], [dict(count=1, mae=float("nan"))])
    with pytest.raises(ValueError):
        sensitivity({"only": {}})


def test_native_replay_evidence_rejects_gaps_duplicates_and_mixed_diagnostic_flags(tmp_path):
    times = pd.date_range("2026-03-23", periods=2, freq="15min", tz="UTC")
    zones = ["NO1", "NO2"]
    prices = pd.DataFrame([dict(utc_start=t, observed_zone=z, native_minutes=15, diagnostic_interval=i > 0,
                                simulated_price_eur_per_mwh=50., observed_price_eur_per_mwh=35.)
                           for i, t in enumerate(times) for z in zones])
    file = tmp_path/"price_comparison.csv"
    prices.to_csv(file, index=False)
    _, residual, diagnostic = errors(tmp_path, _sha256(file), times, zones)
    assert (residual == 15.).all() and list(diagnostic) == [False, True]
    for bad in (prices.iloc[:-1], pd.concat([prices, prices.iloc[[0]]]), prices.assign(native_minutes=60),
                prices.assign(diagnostic_interval=[True, False, True, True])):
        bad.to_csv(file, index=False)
        with pytest.raises(ValueError):
            errors(tmp_path, _sha256(file), times, zones)


def test_pooled_european_report_marks_gaps_and_keeps_march_out_of_independent_panel():
    result = json.loads(Path("docs/benchmarks/european-evidence-2026.json").read_bytes())
    assert result["forecast_eligible"] is result["dispatch_eligible"] is False
    assert result["price_catalog_counts"] == {"supported": 38, "approximated": 6, "unsupported": 6}
    assert result["development"]["all"]["price_eur_per_mwh"]["count"] == 38*672
    assert result["independent"]["all"]["price_eur_per_mwh"]["count"] == 38*672*5
    assert result["independent"]["common_without_diagnostics"]["spread_eur_per_mwh"]["count"] == 17*(672*5-48)
    assert set(result["leave_one_week_out"]) == set(result["windows"])-{"march"}
    assert all(v["price_eur_per_mwh"]["count"] == 38*672*4 for v in result["leave_one_week_out"].values())
    assert result["areas"]["AL"]["independent_price_mae_eur_per_mwh"] is None
    assert result["areas"]["NO5"]["split_market"]["planning_reference"] == "NOS3"
    assert result["areas"]["IT-North"]["split_market"]["independent_weeks"]["august"]["screened_register"] is None
    assert result["areas"]["SE2"]["split_market"]["march_reconciled_units"] == 0
    assert result["areas"]["SE2"]["split_market"]["annual_facility_match"]["exact_positive"] == 52
