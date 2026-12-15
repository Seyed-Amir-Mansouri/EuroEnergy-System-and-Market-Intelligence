"""Preserve non-Greek inputs, clocks, energy and evaluation boundaries in the March comparison."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from euroenergy.greek_load_replay import CLOCK, HOUR, MISSING, alternatives, check_trade, with_load
from euroenergy.greek_load_sources import header, requests
from euroenergy.history import _interpolate_load


def fixture():
    x = pd.Series(4000. + np.arange(672, dtype=float), index=CLOCK)
    x[MISSING] = np.nan
    original = _interpolate_load(x.iloc[::4].reindex(CLOCK, method="ffill"))
    return original, x


def test_replay_demand_changes_only_greece_and_preserves_every_native_hour():
    original, raw = fixture()
    cases = alternatives(original, raw)
    assert cases["reference"].equals(original)
    assert cases["native"].loc[raw.notna()].equals(raw.dropna())
    assert cases["native"][MISSING] == (raw[MISSING-pd.Timedelta("15min")]+raw[MISSING+pd.Timedelta("15min")])/2
    assert cases["hourly_mean"].resample("h").nunique().eq(1).all()
    assert cases["native"].resample("h").sum().equals(cases["hourly_mean"].resample("h").sum())
    demand = pd.DataFrame({"GR": original, "BG": 1000.})
    fixed = (object(), object(), object(), object(), object())
    changes = with_load((demand, *fixed), cases["native"])
    assert changes[1:] == fixed and changes[0].BG.equals(demand.BG)
    assert demand.GR.equals(original) and raw.isna().sum() == 1
    for bad in (raw.iloc[:-1], raw.fillna(0.), raw.mask(raw.eq(4000.)), -raw):
        with pytest.raises(ValueError):
            alternatives(original, bad)
    with pytest.raises(ValueError, match="sampled"):
        alternatives(original+1., raw)


def test_separate_native_border_clocks_and_missing_hour():
    actual = pd.Series(np.arange(len(CLOCK), dtype=float), index=CLOCK)
    evidence = {"A09": actual+3, "A11": actual.resample("h").mean()-4}
    measurements = check_trade(actual, evidence, pd.Series(~HOUR, index=CLOCK))
    assert measurements["exchange_vs_schedule_mw"]["count"] == 668
    assert measurements["exchange_vs_schedule_mw"]["bias"] == -3.
    assert measurements["hourly_exchange_vs_meter_mw"]["count"] == 167
    assert measurements["hourly_exchange_vs_meter_mw"]["bias"] == 4.
    with pytest.raises(ValueError, match="complete hours"):
        check_trade(actual, evidence, pd.Series(CLOCK != MISSING, index=CLOCK))


def test_greek_archives_only_request_march_development_inputs():
    assert header()["usage"] == {"A65": "historical_reconstruction", "A09": "validation_only", "A11": "validation_only"}
    queries = requests()
    assert len(queries) == 5 and queries["A65-GR"]["processType"] == "A16"
    assert all(v["periodStart"] == "202603230000" and v["periodEnd"] == "202603300000" for v in queries.values())
    assert all((v.get("contract_MarketAgreement.Type") == "A01") == k.startswith("A09") for k, v in queries.items())


def test_direction_metrics_distinguish_zero_and_opposite_flow():
    from euroenergy.greek_load_verify import direction

    x = pd.Series(0., index=CLOCK)
    x.iloc[:5] = [50., -50., 20., -20., 1e-10]
    schedule = pd.Series(-20., index=CLOCK)
    low, high = x*0-50., x*0+50.
    result = direction(x, schedule, low, high)
    assert result["opposite_quarters"] == 2 and result["upper_binding"] == result["lower_binding"] == 1
    for bad in (x.iloc[1:], x*2., x.replace(0., np.inf)):
        with pytest.raises(ValueError):
            direction(bad, schedule, low, high)


def test_archived_greek_comparison_preserves_scores_and_regressions():
    report = json.loads((Path(__file__).resolve().parents[1] / "docs" / "benchmarks" /
                         "march-2026-greek-load.json").read_bytes())
    assert report["load"]["matching_native_values"] == 671 and report["verified_export_pairs"] == 9
    assert max(report["control_differences"].values()) < 1e-8
    assert report["bg_gr_direction"]["schedules_outside_bounds"] == 0
    assert report["bg_gr_direction"]["cases"]["reference"]["opposite_quarters"] == 314
    cases = report["cases"]
    assert cases["native"]["greek_demand_mwh"] == cases["hourly_mean"]["greek_demand_mwh"]
    assert not report["forecast_eligible"] and all(r["max_balance_difference_mw"] < 1e-6 for r in cases.values())
    for name, n in (("all", 672), ("complete_hours", 668)):
        reference, native = cases["reference"][name], cases["native"][name]
        for case in cases.values():
            assert case[name]["price_eur_per_mwh"]["count"] == 38*n
            assert case[name]["spread_eur_per_mwh"]["count"] == 17*n
            assert case[name]["free_exchanges"]["count"] == 27*n
            assert case[name]["bg_gr_official"]["hourly_exchange_vs_meter_mw"]["count"] == n//4
        assert native["price_eur_per_mwh"]["mae"] < reference["price_eur_per_mwh"]["mae"]
        assert native["generation"]["mae_mw"] > reference["generation"]["mae_mw"]
        assert native["free_exchanges"]["mae_mw"] > reference["free_exchanges"]["mae_mw"]
