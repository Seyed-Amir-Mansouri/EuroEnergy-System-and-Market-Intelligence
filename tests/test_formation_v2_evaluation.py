from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from scripts.formation_native import NativeBlock
from scripts.formation_v2_cases import EXCLUDED
from scripts.formation_v2_evaluation import bounds, dynamics
from scripts.formation_v2_plan import registered
from scripts.formation_v2_selection import choose, compare_losses, physical_checks


def test_native_changes_never_cross_missing_or_negative_intervals():
    clock = pd.date_range("2026-03-23", periods=672, freq="15min", tz="UTC")
    raw = pd.DataFrame({("ES", "Gas"): np.nan}, index=clock[::4])
    raw.iloc[:8, 0] = [0, 40, np.nan, 0, 50, -20, 0, 0]
    absent = raw.isna() & False
    model = pd.DataFrame(0., index=clock, columns=raw.columns)
    model.iloc[4:8, 0] = [0, 80, 40, 40]
    model.iloc[28:32, 0] = 5
    output = dynamics(NativeBlock(60, raw, absent), model)
    assert output == dict(possible=167, paired=3, absolute_change_error_mw=55., signed_change_error_mw=-45.,
                          observed_starts=2, modeled_starts=2, hits=1, misses=1, false_alarms=1)
    with pytest.raises(ValueError, match="clock"):
        dynamics(NativeBlock(30, raw, absent), model)


def test_fixed_export_relief_accounts_for_both_sides():
    case = SimpleNamespace(areas=pd.Index(["A", "B"]),
                           links=pd.DataFrame(dict(origin=["A"], destination=["B"], fixed_trade=[True])),
                           aggregate=lambda name: np.array([[8., 7.], [8., 0.]]),
                           values=dict(demand_mw=np.array([[10., 7.], [10., 4.]]),
                                       lower_mw=np.full((2, 1), 4.), upper_mw=np.full((2, 1), 4.)))
    proof = bounds(case)
    assert proof["minimum_mw"] == pytest.approx([6, 6])
    assert proof["optional_minimum_mw"] == pytest.approx([2, 6])


def test_price_gains_do_not_offset_excess_free_exchange_error():
    plan, _ = registered()

    def model(price, spread, trade):
        return dict(prices=dict(mae=price), spreads=dict(mae=spread), target_zone_mae=price,
                    generation_mw=dict(mae_mw=100), exchange_mw=dict(mae_mw=trade))

    controls = dict(joint=model(100, 25, 100), national=model(102, 24, 110))
    exact = compare_losses(dict(controls, candidate=model(85, 24, 102)), plan["screen"])
    assert all(exact["checks"].values())
    excess = compare_losses(dict(controls, candidate=model(60, 25, 102.001)), plan["screen"])
    assert excess["checks"]["price_effect"] and not excess["checks"]["exchange_mw"]
    assert not excess["checks"]["spread"]


def test_a_new_unexplained_quarter_or_small_cumulative_energy_increase_fails():
    baseline = dict(total=dict(artificial_supply_mwh=0., artificial_absorption_mwh=2.),
                    unexplained_utc=["old"], unexplained_mwh=3.)
    rows = {k: dict(physical=dict(joint=baseline, candidate=deepcopy(baseline))) for k in ("july", "may")}
    assert not physical_checks(rows, 1e-5)
    for entry in rows.values():
        entry["physical"]["candidate"]["total"]["artificial_supply_mwh"] += 6e-6
    rows["may"]["physical"]["candidate"]["unexplained_utc"] = ["new"]
    assert physical_checks(rows, 1e-5) == {"may": ["new_unexplained_quarter"], "total": ["artificial_supply_mwh"]}


def test_only_permitted_survivors_can_advance_and_ties_use_hashes():
    plan, proof = registered()
    hashes = proof["configuration_sha256"]
    scores = {}
    for key in set(plan["experiments"])-set(EXCLUDED):
        model = dict(prices=dict(mae=5 if key == "gas" else 60), spreads=dict(mae=14),
                     physical=dict(solve_seconds=1))
        scores[key] = dict(screen=dict(checks=dict(physical=True)),
                           groups=dict(regression=dict(models=dict(candidate=model))))
    rank = choose(scores, plan, hashes)
    assert rank["eligible_order"] == sorted(["low_tranche", "reservoir_low"], key=hashes.get)
    assert rank["production"] == "retain_joint" and not rank["trial_access"]
    for key in rank["eligible_order"]:
        scores[key]["screen"]["checks"]["physical"] = False
    assert choose(scores, plan, hashes)["advance_for_separate_review"] is None
    del scores["gas"]
    with pytest.raises(ValueError, match="Incomplete"):
        choose(scores, plan, hashes)
