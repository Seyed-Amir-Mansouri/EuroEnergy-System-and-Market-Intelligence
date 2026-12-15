"""Synthetic whole-week inputs only. No observation file is used."""

from dataclasses import replace

import pytest

from scripts.formation_calendar import scope
from scripts.formation_criteria import MatchedWeek, WeeklyLoss, screen
from scripts.register_validation import SEASONS


def fixture():
    market = scope()
    areas = list(market["price_eic"])
    borders = ["--".join(pair) for pair in market["domestic_spreads"]]

    def model(price, spread, dispatch):
        return WeeklyLoss(dict.fromkeys(areas, price), dict.fromkeys(borders, spread),
                          dispatch, dispatch, 0., 0., 0.)

    week = MatchedWeek(model(92., 8., 99.), model(100., 10., 100.), model(85., 8., 102.), 0)
    return {s: [week]*3 for s in SEASONS}


def modified(blocks, role, **kwargs):
    def edit(w):
        return replace(w, **{role: replace(getattr(w, role), **kwargs)})
    return {k: [edit(w) for w in rows] for k, rows in blocks.items()}


def test_inclusive_effect_dispatch_and_spread_limits_are_distinct_from_release():
    row = screen(fixture(), independent_blocks=True)
    assert row["price_reduction_vs_joint"] == .15
    assert row["status"] == "conditions_met" and all(row["tests"].values())
    assert row["dispatch_change"]["free_exchange_mae_mw"]["relative"] == .02
    assert row["uncertainty"]["interval"] == [.15, .15]
    assert not row["qualified_regions"] and not row["release_authority"]


@pytest.mark.parametrize("key,value", [
    ("nonproxy_mae_mw", 102.0001), ("free_exchange_mae_mw", 102.0001),
    ("artificial_supply_mwh", .01), ("artificial_absorption_mwh", .01), ("unexplained_mwh", .01),
])
def test_one_failed_gate_cannot_be_offset_by_other_gains(key, value):
    blocks = modified(fixture(), "candidate", **{key: value})
    row = screen(blocks, independent_blocks=True)
    assert row["status"] == "conditions_failed" and not row["tests"][key]
    assert row["tests"]["price_effect"]


def test_new_shortfall_cannot_be_hidden_by_lower_total():
    blocks = modified(fixture(), "joint", unexplained_mwh=100.)
    blocks["winter"][0] = replace(blocks["winter"][0], new_unexplained_shortfalls=1)
    row = screen(blocks, independent_blocks=True)
    assert row["tests"]["unexplained_mwh"] and not row["tests"]["no_new_shortfalls"]


def test_positive_interval_is_required_even_above_15_percent():
    blocks = fixture()
    for season in SEASONS:
        for i, price in enumerate((30., 30., 180.)):
            w = blocks[season][i]
            model = replace(w.candidate, zone_mae=dict.fromkeys(w.candidate.zone_mae, price))
            blocks[season][i] = replace(w, candidate=model)
    row = screen(blocks, independent_blocks=True)
    assert row["price_reduction_vs_joint"] == .2
    assert row["uncertainty"]["interval"][0] < 0 and not row["tests"]["positive_interval"]
    assert row["status"] == "conditions_failed"


def test_reject_incomplete_or_dependent_or_unpaired_weeks():
    blocks = fixture()
    row = screen(blocks, independent_blocks=False)
    assert row["status"] == "inconclusive" and row["tests"]["positive_interval"] is None
    blocks["autumn"].pop()
    assert screen(blocks, independent_blocks=True)["status"] == "inconclusive"
    blocks = fixture()
    spreads = blocks["spring"][0].candidate.spread_mae.copy()
    spreads["DK2--DK1"] = spreads.pop("DK1--DK2")
    with pytest.raises(ValueError, match="spread signs"):
        screen(modified(blocks, "candidate", spread_mae=spreads), independent_blocks=True)
    with pytest.raises(ValueError, match="nonfinite"):
        screen(modified(blocks, "joint", free_exchange_mae_mw=float("nan")), independent_blocks=True)


def test_target_must_improve_and_five_percent_regional_threshold_is_strict():
    blocks = fixture()
    zones = dict.fromkeys(blocks["winter"][0].candidate.zone_mae, 70.)
    zones.update(ES=100., DK1=105., DK2=105.01)
    result = screen(modified(blocks, "candidate", zone_mae=zones), independent_blocks=True)
    assert result["tests"]["price_effect"] and not result["tests"]["provisional_zone_gain"]
    assert result["flagged_regions"] == ["DK2"] and result["status"] == "conditions_failed"


def test_national_tie_fails_and_spread_uses_the_better_control():
    blocks = fixture()
    w = blocks["summer"][0]
    blocks = modified(blocks, "national", zone_mae=w.candidate.zone_mae,
                      spread_mae=dict.fromkeys(w.national.spread_mae, 7.99))
    row = screen(blocks, independent_blocks=True)
    assert not row["tests"]["beats_national"] and not row["tests"]["spread"]


def test_near_zero_control_suppresses_relative_claims_and_uses_absolute_tolerance():
    blocks = fixture()
    zero = dict.fromkeys(blocks["winter"][0].joint.zone_mae, 0.)
    blocks = modified(blocks, "joint", zone_mae=zero, nonproxy_mae_mw=0., free_exchange_mae_mw=0.)
    blocks = modified(blocks, "candidate", zone_mae=zero, nonproxy_mae_mw=1e-8, free_exchange_mae_mw=2e-8)
    row = screen(blocks, independent_blocks=True)
    assert row["status"] == "inconclusive" and row["price_reduction_vs_joint"] is None
    assert row["tests"]["nonproxy_mae_mw"] and not row["tests"]["free_exchange_mae_mw"]
    assert row["dispatch_change"]["nonproxy_mae_mw"]["relative"] is None
