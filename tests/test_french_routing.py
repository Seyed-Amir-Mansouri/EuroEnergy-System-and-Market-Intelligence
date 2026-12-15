import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from euroenergy.french_balance import CASES as MARKETS, common_hours
from euroenergy.french_independent import CASES
from euroenergy.french_routing import _score
from euroenergy.french_solvers import METHODS, adjustment, check_actions, scheduled
from euroenergy.french_windows import BORDERS, FINGERPRINT


BENCHMARKS = Path("docs/benchmarks")


def test_common_hour_preserves_energy_and_never_upsamples_or_skips_missing_values():
    hours = pd.date_range("2026-07-06", periods=2, freq="h", tz="UTC")
    quarters = pd.Series(np.arange(8.), index=pd.date_range(hours[0], periods=8, freq="15min"))
    result = common_hours(quarters, hours)
    assert list(result) == [1.5, 5.5] and result.sum() == quarters.sum() / 4
    assert common_hours(result, hours).equals(result)
    for wrong in (quarters.shift(1), quarters.iloc[1:], quarters.shift(1, freq="15min"),
                  quarters.iloc[::2], quarters.iloc[::-1], pd.concat([quarters, quarters.iloc[:1]])):
        with pytest.raises(ValueError):
            common_hours(wrong, hours)


def test_solver_actions_preserve_generation_demand_and_slack_signs():
    powers = tuple(np.array([x]) for x in (20., 12., 3., 1., 2.))
    actions = np.array([[3.], [1.], [2.], [4.], [5.]])
    assert scheduled(powers).item() == -9 and adjustment(actions).item() == 3
    assert check_actions(powers, actions)["objective"] == 920004
    for i, bad in [(0, 3.1), (1, 13.), (2, 20.1), (3, -1.), (4, np.inf)]:
        altered = actions.copy()
        altered[i, 0] = bad
        with pytest.raises(ValueError):
            check_actions(powers, altered)


def test_marginal_bound_cannot_be_substituted_for_meter_score():
    row = {"exports_mw": {"BE": 5.}, "ranges_mw": {"BE": [1., 10.]}, "used": "highs-ipm",
           "seconds": .1, "redispatch_mw": 20., "unserved_mw": 0., "artificial_mw": 0.}
    scores = _score([row] * 7, {"BE": [15., 4., 0., 1., 10., 5., 5.]})
    assert scores["marginal_lower_bound_mae_mw"] == pytest.approx(6 / 7)
    assert scores["mae_mw"] == pytest.approx(25 / 7) and scores["outside_by_over_1mw"] == 1
    assert scores["redispatch_mwh"] == 35.
    with pytest.raises(ValueError):
        _score([row] * 7, {"BE": [0.] * 6})
    with pytest.raises(ValueError):
        _score([dict(row, ranges_mw={"BE": [6., 10.]})] * 7, {"BE": [5.] * 7})


def test_july_route_coverage_and_original_flows_match_full_equations():
    report = json.loads((BENCHMARKS / "france-routing-2026.json").read_bytes())
    original = json.loads((BENCHMARKS / "france-independent-2026.json").read_bytes())
    assert report["forecast_eligible"] is False
    assert report["endpoints_checked"] == 336
    comparison = report["full_comparison"]
    assert comparison["endpoints"] == 56 and comparison["max_error_mw"] < 1e-4
    assert (comparison["full"]["variables"], comparison["reduced"]["variables"]) == (16711, 30)
    assert len(report["solutions"]) == 28 and len(report["decomposition"]) == 14
    assert sum(r["used"] != r["requested"] for r in report["solutions"]) == 1
    assert report["summary"]["max_reconstruction_error_mw"] < 1e-4
    for row in report["solutions"]:
        assert set(row["ranges_mw"]) == set(BORDERS)
        assert max(row["endpoint_errors_mw"].values()) < 1e-4
        if row["requested"] == METHODS[0]:
            assert row["max_original_gap_mw"] == 0.
        for key, (a, b) in row["ranges_mw"].items():
            assert a - 1e-5 <= row["exports_mw"][key] <= b + 1e-5
    for method in METHODS:
        result = report["summary"]["by_requested_method"][method]
        control, candidate = [result["cases"][k] for k in CASES[:2]]
        assert candidate["marginal_lower_bound_mae_mw"] > control["mae_mw"]
        assert candidate["outside_by_over_1mw"] == control["outside_by_over_1mw"] == 28
        assert result["snapshots_with_direct_overload"] == 7
        de = result["mean_export_change_mw"]["DE-LU"]
        assert de["location"] == pytest.approx(612.962665)
        assert de["net"] == pytest.approx(de["location"] + de["redispatch_and_controls"], abs=1e-4)
        if method == METHODS[0]:
            assert de["net"] == pytest.approx(original["mean_export_shift_mw"]["july"]["DE-LU"])


def test_metered_net_position_reconciliation_and_signed_contributions():
    study = json.loads((BENCHMARKS / "france-net-position-2026.json").read_bytes())
    assert study["plan_sha256"] == FINGERPRINT and study["forecast_eligible"] is False
    assert study["common_hours"] == 168 and study["quarters"] == 672
    assert list(study["cases"]) == list(MARKETS) and set(study["borders"]) == set(BORDERS)
    for case in study["cases"].values():
        contributions = case["mean_hourly_components_mw"]
        assert case["max_hourly_accounting_difference_mw"] < 1e-6
        assert sum(contributions.values()) == pytest.approx(case["mean_export_mw"] - study["measured_exports_mw"])
        assert case["nuclear_quarters_above_reported"] == 672
        assert contributions["nuclear"] == pytest.approx(case["generation_minus_reported_mw"]["Nuclear"]["mean_mw"])
        assert case["six_border_mae_floor_at_fixed_net_mw"] * 6 == pytest.approx(case["net_position_minus_meter"]["mae_mw"])
