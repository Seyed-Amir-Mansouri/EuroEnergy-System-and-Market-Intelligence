from copy import deepcopy

import pytest

from scripts.formation_selection import EXCHANGE, NONPROXY, compare, rank, registered, verify_week


def results(plan):
    weeks = {}
    for week in [*plan["weeks"], "march"]:
        weeks[week] = {}
        for case in plan["configuration_sha256"]:
            eligible = case in ("joint", "water_median", "water_blocks", "baseload", "water_blocks+baseload")
            weeks[week][case] = dict(eligible_for_ranking=eligible, infeasible=[], seconds=1.,
                                     all=dict(prices=dict(mae=50. if eligible else 1.), spreads=dict(mae=3.)))
    return weeks


def test_rank_ignores_march_and_diagnostic_performance_and_rejects_a_single_failure():
    plan = registered()
    weeks = results(plan)
    weeks["march"]["joint"]["all"]["prices"]["mae"] = 0.
    weeks["may"]["water_median"]["all"]["prices"]["mae"] = 40.
    weeks["july"]["water_blocks"]["all"]["prices"]["mae"] = 20.
    weeks["november"]["water_blocks"]["infeasible"] = ["artificial_supply_mwh"]
    ranked = rank(plan, weeks)
    assert ranked["development_choice"] == "water_median"
    assert ranked["excluded"]["belt"]["diagnostic"]
    assert ranked["excluded"]["water_blocks"]["failed_weeks"] == {"november": ["artificial_supply_mwh"]}


def test_rank_ties_follow_spread_then_runtime_then_digest():
    plan = registered()
    weeks = results(plan)
    chosen = rank(plan, weeks)
    assert chosen["configuration_sha256"] == min(plan["configuration_sha256"][k] for k in chosen["order"])
    weeks["may"]["water_median"]["seconds"] = .001
    assert rank(plan, weeks)["development_choice"] == "water_median"
    weeks["may"]["water_blocks"]["all"]["spreads"]["mae"] = 2.
    assert rank(plan, weeks)["development_choice"] == "water_blocks"
    weeks["may"]["water_blocks"]["all"]["prices"]["mae"] = float("nan")
    with pytest.raises(ValueError, match="Nonfinite"):
        rank(plan, weeks)


def test_partial_or_mislabelled_results_do_not_enter_a_ranking():
    plan = registered()
    row = dict(week="march", quarters=672, comparison_sha256="x", cases=results(plan)["march"])
    with pytest.raises(ValueError, match="week or cases"):
        verify_week(row, "march", plan, {"comparison_sha256": "x"}, {})
    with pytest.raises(ValueError, match="week or cases"):
        verify_week(row, "may", plan, {"comparison_sha256": "x"}, {})


def test_regional_flag_is_strict_and_site_gain_must_be_local():
    source = {"price_mae": 10., "spread_mae": 3., "by_zone": {"ES": {"mae": 4.}, "DK2": {"mae": 10.}},
              NONPROXY: {"mae_mw": 4.}, EXCHANGE: {"mae_mw": 100.}}
    cases = {k: {"all": deepcopy(source)} for k in ("joint", "national-eur", "new")}
    cases["national-eur"]["all"]["spread_mae"] = 2.
    new = cases["new"]["all"]
    new["price_mae"] = 8.
    new["by_zone"]["DK2"]["mae"] = 10.5
    new[EXCHANGE]["mae_mw"] = 102.
    result = compare(cases)["new"]
    assert result["price_reduction_vs_joint"] == pytest.approx(.2)
    assert result["spread_excess_vs_better"] == 1.
    assert result["relative_dispatch_change"][EXCHANGE] == pytest.approx(.02)
    assert not result["target_improved"] and not result["flagged_above_five_percent"]
    new["by_zone"]["DK2"]["mae"] += .001
    new["by_zone"]["ES"]["mae"] -= .1
    result = compare(cases)["new"]
    assert result["target_improved"] and result["flagged_above_five_percent"] == ["DK2"]
