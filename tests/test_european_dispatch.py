import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.verify_european_dispatch import GRID_SHA, MARKET_SHA, group, paired, pool, reconcile, verified


def test_identical_observations_and_native_clock_are_required():
    times = pd.date_range("2026-07-06", periods=3, freq="15min", tz="UTC")
    observed = pd.DataFrame({"first": [2., np.nan, 3.], "second": [3., 1., 5.]}, index=times)
    models = [observed.fillna(0)+2, observed.fillna(0)-1]
    clean = pd.Series([True, True, False], index=times)
    rows = paired(observed, models, ["wind", "gas"], clean)
    assert rows["wind"]["count"] == 1
    assert rows["gas"]["count"] == 2
    merged = pool(rows.values())
    assert merged["count"] == 3 and merged["mae_change_mw"] == -1.
    assert merged["joint"] == {"mae_mw": 1., "bias_mw": -1.}
    assert paired(observed, models, ["gas", "gas"], clean)["gas"]["count"] == 3
    for wrong in (models[0].iloc[::-1], models[0].iloc[:, ::-1],
                  models[0].assign(first=np.nan), models[0].assign(second=np.inf)):
        with pytest.raises(ValueError):
            paired(observed, [wrong, models[1]], ["wind", "gas"], clean)
    with pytest.raises(ValueError):
        paired(observed, models, ["wind", "gas"], clean.iloc[::-1])


def test_dispatch_grouping_weights_observations_and_preserves_signed_bias():
    def row(n, x):
        return dict(count=n, national=dict(mae_mw=abs(x), bias_mw=x), joint=dict(mae_mw=0., bias_mw=0.))
    by_key = group([{"a": row(2, 4), "b": row(1, 0)}, {"a": row(1, -2)}])
    assert by_key["a"]["national"] == {"mae_mw": 10/3, "bias_mw": 2.}
    assert pool(by_key.values())["national"]["mae_mw"] == 2.5
    with pytest.raises(ValueError):
        reconcile(by_key["a"], [dict(count=3, mae=10/3, bias=-2.), dict(count=3, mae=0., bias=0.)])
    with pytest.raises(ValueError):
        pool([row(0, 0)])


def test_native_meter_periods_are_distinct_from_the_five_commercial_weeks():
    root = Path("docs/benchmarks")
    report = json.loads((root/"european-dispatch-2026.json").read_bytes())
    original = verified(root/"european-evidence-2026.json", MARKET_SHA)
    grid = verified(root/"independent-replay-2026.json", GRID_SHA)
    assert report["forecast_eligible"] is False
    assert set(report["market_weeks"]) == set(original["windows"])-{"march"}
    assert set(report["physical_weeks"]) == set(grid["independent_windows"]) == {"july", "november"}
    for sample, periods, clean in [("all", 3360, 1344), ("common_without_diagnostics", 3312, 1308)]:
        scores = report["independent"][sample]
        assert len(scores["free_commercial_exchange"]["by_group"]) == 27
        assert scores["free_commercial_exchange"]["count"] == 27*periods
        for key, row in scores.items():
            previous = original["independent"][sample][key]
            assert row["count"] == previous["count"]
            assert pool(row["by_group"].values())["count"] == row["count"]
            for model in ["national", "joint"]:
                assert row[model]["mae_mw"] == pytest.approx(previous[model], abs=1e-7)
        physical = report["physical_meters"][sample]
        for country, cuts in [("NO", 1), ("IT", 7), ("SE", 3)]:
            region = physical[country]
            assert region["native_minutes"] == 15
            assert region["all_cuts"]["count"] == clean*cuts
        dk = physical["DK"]
        assert dk["native_minutes"] == 60 and "all_cuts" not in dk
        assert [x["count"] for x in dk["by_cut"].values()] == [clean//4]*2
