import numpy as np
import pandas as pd
import pytest

from euroenergy.sources import _sha256
from scripts.price_formation_diagnostics import OBSERVED, SIMULATED, describe, panel, price_errors


def test_strict_price_thresholds_hit_rates_and_penalty_are_separate():
    actual = np.array([-20., -1., 0., 160., 161., 300., 200.])
    model = np.array([-10., 0., -1., 170., 160., 4000., 250.])
    result = price_errors(actual, model)
    negative = result["negative"]
    high = result["above_160"]
    assert negative["observed"] == 2 and negative["hits"] == negative["misses"] == negative["false_alarms"] == 1
    assert high["observed"] == 3 and high["hits"] == 2 and high["false_alarms"] == high["misses"] == 1
    assert high["at_shortage_penalty"] == high["hits_below_penalty"] == 1
    assert high["absolute_error_share"] == pytest.approx((1+3700+50)/np.abs(actual-model).sum())
    assert result["zero_to_160_inclusive"]["count"] == 2


def test_empty_tail_is_distinct_from_zero_error_and_missing_prices_fail():
    same = np.array([0., 160.])
    result = price_errors(same, same)
    assert result["mae"] == 0 and result["negative"]["conditional"] is None
    assert result["above_160"]["absolute_error_share"] is None
    for bad in (np.array([np.nan, 160.]), np.array([0.]), np.array([0., np.inf])):
        with pytest.raises(ValueError):
            price_errors(same, bad)


def test_danish_spread_sign_is_first_zone_minus_second():
    actual = np.array([[8., 10.], [12., 13.]])
    model = np.array([[7., 13.], [13., 14.]])
    row = describe(["DK2", "DK1"], [["DK1", "DK2"]], actual, model)
    assert row["by_border"]["DK1--DK2"] == dict(count=2, mae=2., bias=2.)
    assert row["by_zone"]["DK2"]["bias"] == 0.


def test_native_exact_labels_and_integrity_are_required(tmp_path):
    times = pd.date_range("2026-03-23", periods=2, freq="15min", tz="UTC")
    frame = pd.DataFrame({"utc_start": times, "observed_zone": "ES", "native_minutes": 15,
                          "diagnostic_interval": False, OBSERVED: [-.01, 160.], SIMULATED: [0., 160.]})
    file = tmp_path/"price_comparison.csv"
    frame.iloc[::-1].to_csv(file, index=False)
    actual, modeled, flags = panel(tmp_path, _sha256(file), ["ES"], times)
    assert actual[:, 0].tolist() == [-.01, 160.] and modeled[0, 0] == 0. and not flags.any()
    with pytest.raises(ValueError):
        panel(tmp_path, "0"*64, ["ES"], times)
    for bad in [frame.iloc[:1], frame.assign(native_minutes=60), pd.concat([frame, frame])]:
        bad.to_csv(file, index=False)
        with pytest.raises(ValueError):
            panel(tmp_path, _sha256(file), ["ES"], times)
