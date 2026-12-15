"""Swiss recovery timing and the economic independence of fixed schedules."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from euroenergy import swiss_restart_replay as replay
from euroenergy.swiss_restart_audit import isolate


def test_recovery_is_gated_to_the_first_eligible_local_delivery_day():
    data = replay.additions()
    replay.verify_additions(data)
    assert data.reference.eq(0.).all()
    assert data.notice.gt(0.).idxmax() == pd.Timestamp("2026-03-24T23Z")
    assert data.fixed_ramp.gt(0.).idxmax() == pd.Timestamp("2026-03-23T12Z")
    assert data.monthly_energy.sum()/4 == pytest.approx(127060.)
    data.loc["2026-03-24T21:00Z", "notice"] = 1.
    with pytest.raises(ValueError, match="timing"):
        replay.verify_additions(data)


def test_native_hourly_price_requires_four_finite_quarters():
    q = pd.Series(np.arange(672, dtype=float), index=replay.CLOCK)
    result = replay.hourly(q)
    assert len(result) == 168 and result.iloc[0] == 1.5 and result.iloc[-1] == 669.5
    with pytest.raises(ValueError, match="finite"):
        replay.hourly(q.iloc[:-1])
    q.iloc[1] = np.nan
    with pytest.raises(ValueError, match="finite"):
        replay.hourly(q)


def tiny_market():
    index = replay.CLOCK[:1]
    demand = pd.DataFrame([[3., 4., 8.]], columns=["CH", "FR", "DE-LU"], index=index)
    offers = pd.DataFrame({"area": ["CH", "FR", "DE-LU"], "price": [4., 30., 30.]}, index=["a", "b", "c"])
    levels = pd.DataFrame([[5., 20., 20.]], columns=offers.index, index=index)
    borders = pd.DataFrame({"origin": ["CH", "FR"], "destination": ["FR", "DE-LU"], "fixed_trade": [True, False]},
                           index=["one", "two"])
    lower = pd.DataFrame([[1., -10.]], columns=borders.index, index=index)
    upper = pd.DataFrame([[1., 10.]], columns=borders.index, index=index)

    def solution(flow):
        prices = pd.DataFrame({"area": demand.columns, "utc_start": index[0], "simulated_price_eur_per_mwh": [4., 30., 30.],
                               "unserved_mw": 0., "unmodelled_generation_mw": 0., "unmodelled_absorption_mw": 0.})
        dispatch = pd.DataFrame([[4., 3.+flow, 8.-flow]], columns=offers.index, index=index)
        trades = pd.DataFrame([[1., flow]], columns=borders.index, index=index)
        return {"balance": prices, "dispatch": dispatch, "transfers": trades}

    return (demand, offers, levels, borders, lower, upper), solution


def test_retain_non_swiss_dispatch_when_other_market_has_multiple_optima():
    market, solution = tiny_market()
    base, changed = solution(0.), solution(6.)
    paired, result = isolate(base, changed, market, market[2])
    assert result["alternative_quarters"] == 1 and result["changed_foreign_offer_quarters"] == 2
    assert result["max_abs_objective_difference_eur"] == 0.
    assert result["max_abs_trade_difference_mw"] == 6.
    pd.testing.assert_frame_equal(paired["transfers"], base["transfers"])
    pd.testing.assert_frame_equal(paired["dispatch"], base["dispatch"])
    assert changed["transfers"].iloc[0, 1] == 6.
    market[1].loc["b", "price"] = 40.
    with pytest.raises(ValueError, match="objective"):
        isolate(base, changed, market, market[2])


def test_reject_changed_fixed_trade_or_foreign_slack():
    market, solution = tiny_market()
    base, changed = solution(0.), solution(6.)
    changed["transfers"].iloc[0, 0] = 2.
    with pytest.raises(ValueError, match="Swiss trades"):
        isolate(base, changed, market, market[2])
    changed = solution(6.)
    changed["balance"].loc[1, "unserved_mw"] = 2.
    with pytest.raises(ValueError, match="unserved"):
        isolate(base, changed, market, market[2])
    market[3].loc["one", "fixed_trade"] = False
    with pytest.raises(ValueError, match="requires fixed"):
        isolate(base, solution(0.), market, market[2])


def test_swiss_report_retains_the_original_european_panels():
    report = json.loads(Path("docs/benchmarks/march-2026-swiss-restart.json").read_bytes())
    inventory = json.loads(Path("docs/benchmarks/source-inventory-swiss-units-2026.json").read_bytes())
    assert report["unit_inventory"] == inventory["extension"]["additional"]
    assert report["unit_receipt_sha256"] == inventory["extension"]["receipt_sha256"]
    assert report["identical_files_and_scores"] and report["forecast_eligible"] is False
    assert report["quarters"] == 672 and tuple(report["cases"]) == replay.CASES
    base = report["cases"]["reference"]
    for row in report["cases"].values():
        assert row["price_eur_per_mwh"] == base["price_eur_per_mwh"]
        assert row["swiss"]["price_eur_per_mwh"]["count"] == 168
        assert row["swiss"]["nuclear_mw"]["count"] == 168
        assert row["isolation"]["free_exchanges"] == base["free_exchanges"]
        assert row["isolation"]["max_abs_objective_difference_eur"] < 1e-6
        assert row["isolation"]["paired_max_residual_mw"] < 1e-6
        assert row["unserved_mwh"]-row["swiss"]["unserved_mwh"] == pytest.approx(
            base["unserved_mwh"]-base["swiss"]["unserved_mwh"])
    monthly = report["cases"]["monthly_energy"]
    assert monthly["isolation"]["alternative_quarters"] == 24
    assert monthly["swiss"]["unserved_quarters"] == 35
