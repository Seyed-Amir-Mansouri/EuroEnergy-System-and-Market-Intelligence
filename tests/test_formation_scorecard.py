from copy import deepcopy
from pathlib import Path

import pandas as pd
import pytest

from scripts.formation_calendar import scope
from scripts.formation_matched import PROFILES, price_slices
from scripts.formation_native import NativeBlock, ROLES, SAMPLES, native_errors, summarize
from scripts.formation_regression import BENCH, FROZEN, MATCHED, file_digest, flagged, report, verified
from scripts.formation_scorecard import (average, numerical_review, pooled_capture, summarize_group,
                                         summarize_prices, weekly_loss)
from scripts.register_validation import design


def fixture_week():
    market = scope()
    clock = pd.date_range("2020-01-06", periods=672, freq="15min", tz="UTC")
    actual = pd.DataFrame(10., index=clock, columns=list(market["price_eic"]))
    flags = pd.Series(False, index=clock)
    flags.iloc[0] = True
    models = {k: actual+v for k, v in dict(national=90., joint=100., candidate=80.).items()}
    views = price_slices(actual, models, dict.fromkeys(PROFILES, actual), flags, market)
    for product, pairs, step in (("generation", [("DE", "Example")], 4),
                                 ("free_exchange", list(map(tuple, market["commercial_corridors"])), 1)):
        truth = pd.DataFrame(3., index=clock, columns=pd.MultiIndex.from_tuples(pairs))
        native = truth.iloc[::step]
        data = native_errors([NativeBlock(step*15, native, native.isna())],
                             {k: truth+1 for k in ROLES}, flags, generation=product == "generation")
        for sample in SAMPLES:
            views[sample][product] = summarize(data, sample)
    energy = {k: dict(total=dict(unserved_mwh=0., artificial_supply_mwh=0., artificial_absorption_mwh=0.),
                      unexplained_mwh=0., unexplained_utc=[], max_abs_balance_mw=0., solve_seconds=1.) for k in ROLES}
    return dict(start_utc=clock[0].isoformat(), samples=views, physical=energy)


@pytest.fixture(scope="module")
def template():
    return fixture_week()


def panel(row):
    # Synthetic arithmetic only. Every date precedes the reserved and sealed intervals.
    return [dict(row, start_utc=t.isoformat())
            for t in pd.date_range("2020-01-06", periods=12, freq="WOM-1MON", tz="UTC")]


def test_numerical_screen_requires_independent_complete_four_season_panel(template):
    rows = panel(template)
    summary = numerical_review(rows, independent_blocks=True)
    assert summary["price_reduction_vs_joint"] == .2
    assert summary["status"] == "conditions_met" and summary["uncertainty"]["interval"] == [.2, .2]
    assert not summary["qualified_regions"] and not summary["release_authority"]
    assert numerical_review(rows, independent_blocks=False)["status"] == "inconclusive"
    assert numerical_review(rows[:-1], independent_blocks=True)["status"] == "inconclusive"
    with pytest.raises(ValueError, match="Duplicate"):
        numerical_review(rows+[rows[0]], independent_blocks=True)


def test_one_missing_hour_prevents_numerical_acceptance(template):
    rows = panel(template)
    rows[2] = deepcopy(rows[2])
    sample = rows[2]["samples"]["all"]["generation"]
    sample.update(paired=sample["paired"]-1, missing_timestamps=1, complete=False)
    result = numerical_review(rows, independent_blocks=True)
    assert result["status"] == "inconclusive" and result["incomplete_utc"] == [rows[2]["start_utc"]]
    sample["complete"] = True
    with pytest.raises(ValueError, match="coverage"):
        numerical_review(rows, independent_blocks=True)


def test_reject_unsafe_clocks_before_arithmetic():
    for when in ("2026-04-06T00:00Z", "2026-05-04T00:00Z", "2027-01-04T00:00Z", "2027-01-18T00:00Z"):
        with pytest.raises(ValueError, match="holdout|Reserved"):
            numerical_review([dict(start_utc=when)], independent_blocks=True)


@pytest.mark.parametrize("change", ["weight", "event", "spread", "runtime", "balance", "denominator", "shortage"])
def test_summary_mismatch_rejected(template, change):
    row = deepcopy(template)
    sample = row["samples"]["all"]
    case = sample["models"]["candidate"]
    energy = row["physical"]["joint"]
    if change == "weight":
        case["capture_eur_per_mwh"]["Solar"]["ES"]["profile_mwh"] += 1
    elif change == "event":
        case["by_zone"]["ES"]["above_160"]["observed"] += 1
    elif change == "spread":
        case["by_border"]["DK2--DK1"] = case["by_border"].pop("DK1--DK2")
    elif change == "runtime":
        energy["solve_seconds"] = float("nan")
    elif change == "balance":
        energy["max_abs_balance_mw"] = 1
    elif change == "denominator":
        sample["free_exchange"]["paired"] -= 1
    elif change == "shortage":
        energy.update(unexplained_mwh=1., unexplained_utc=["2020-01-06T00:05Z"])
    with pytest.raises(ValueError):
        weekly_loss(row, scope())


def test_offsetting_shortfalls_on_different_quarters_still_fail(template):
    row = deepcopy(template)
    for role, t in (("joint", "00:15"), ("candidate", "00:30")):
        row["physical"][role].update(unexplained_utc=["2020-01-06T"+t+"Z"], unexplained_mwh=5.)
    pair = weekly_loss(row, scope())
    assert pair.new_unexplained_shortfalls == 1
    row["physical"]["candidate"]["unexplained_utc"] = ["2020-01-06T00:15:00+00:00"]
    assert weekly_loss(row, scope()).new_unexplained_shortfalls == 0


def test_separate_pooled_and_equal_week_diagnostic_means(template):
    data = [dict(count=1, mae=2., bias=2.), dict(count=3, mae=10., bias=-10.)]
    result = average(data)
    assert (result["mae"], result["pooled_mae"]) == (6., 8.)
    assert (result["bias"], result["pooled_bias"]) == (-4., -7.)
    assert average(data+[None])["mae"] is None
    other = deepcopy(template)
    other["samples"]["flagged"].update(quarters=0, models=dict.fromkeys(ROLES))
    result = summarize_group([template, other], design(), scope())["samples"]["flagged"]
    assert result["models"]["joint"]["prices"]["pooled_mae"] == 100
    assert flagged(result, "zone_change") is None


def test_zero_volume_and_unobserved_events_have_no_rate(template):
    first = dict(profile_mwh=2., positive_quarters=1, observed=8., simulated=7.)
    last = dict(profile_mwh=6., positive_quarters=1, observed=4., simulated=3.)
    none = dict(profile_mwh=0., positive_quarters=0, observed=None, simulated=None)
    assert pooled_capture([first, last, none]) == dict(profile_mwh=8., positive_quarters=2,
                                                      observed=5., simulated=4., bias=-1.)
    assert pooled_capture([none])["observed"] is None
    row = template["samples"]["all"]["models"]["joint"]["prices"]
    result = summarize_prices([row])
    assert result["negative"]["precision"] is None and result["above_160"]["recall"] is None


def test_frozen_regression_and_seasonal_risks_are_visible():
    record = verified(BENCH/"formation-matched-v1.json",
                      "604f23f0e649ea43d4a249a8c60694517e854685f415b57c7d54040c43d94ff5")
    assert record["nomination_sha256"] == FROZEN and record["matched_sha256"] == MATCHED
    for key, expected in record["code_sha256"].items():
        assert file_digest(Path("scripts")/f"formation_{key}.py") == expected
    decision = record["decisions"]
    assert decision["historical_review"]["status"] == "inconclusive"
    assert not decision["eligible_to_score_fresh"] and not decision["qualified_regions"]
    assert decision["relative_interval_95"] is None and decision["fresh_blocks"] == 0
    groups = record["groups"]
    assert groups["winter"] is None
    assert [groups[k]["weeks"] for k in ("regression", "spring", "summer", "autumn")] == [5, 1, 3, 1]
    overall = groups["regression"]
    assert overall["coverage"]["generation"]["paired"] == 485432
    assert overall["models"]["candidate"]["prices"]["count"] == 127680
    assert overall["models"]["joint"]["spreads"]["count"] == 57120
    assert not overall["zones_above_threshold"] and set(groups["summer"]["zones_above_threshold"]) == {"DK2"}
    assert groups["summer"]["zones_above_threshold"]["DK2"]["relative"] == pytest.approx(.14467766)
    assert groups["summer"]["spreads_above_threshold"]["DK1--DK2"]["relative"] > 1.
    assert all("DK1--DK2" in row["spreads"] for row in record["weekly_flags"].values())
    assert overall["samples"]["flagged"]["quarters"] == 48
    assert overall["samples"]["flagged"]["flagged_zones"] is None
    assert overall["samples"]["flagged"]["price_mae"]["candidate"] is None
    assert overall["samples"]["flagged"]["pooled_price_mae"]["candidate"] == pytest.approx(90.9202)


def test_edited_or_unregistered_archive_is_rejected_before_use(tmp_path):
    bad = tmp_path/"unverified.json"
    bad.write_text("invalid", encoding="utf-8")
    with pytest.raises(ValueError, match="Different benchmark"):
        report(bad)
