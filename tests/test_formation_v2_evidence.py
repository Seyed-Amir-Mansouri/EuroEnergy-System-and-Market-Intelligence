"""Audit the fixed development panel and the reporting transformations without provider files."""

from statistics import mean

import pytest

from euroenergy.routing_inventory import verified
from scripts.formation_v2_cases import EXCLUDED
from scripts.formation_v2_evidence import belt_summary, dynamics_summary
from scripts.formation_v2_plan import WEEKS, registered
from scripts.formation_v2_run import LOCK
from scripts.verify_foundation import BENCH


def test_source_and_software_lock_covers_each_registered_comparison():
    plan, proof = registered()
    lock = verified(LOCK, "4bf99b68ddcbf75a7da5f7d22a011fabe25aa727378f2fce042e072bbcd44adc")
    assert all(proof[k] == lock[k] for k in proof)
    assert lock["sources"] == plan["evidence"]
    assert lock["excluded"] == EXCLUDED
    assert lock["purpose"] == "historical_development_only" and lock["trial_access"] is False
    assert set(lock["cases"]) == set(WEEKS)
    for row in lock["cases"].values():
        assert set(row["inputs"]) == (set(plan["experiments"])-set(EXCLUDED)) | {"national", "joint"}
        assert len(set(row["inputs"].values())) == 11
        assert row["gas_offers"] == 38


def test_belt_statistics_are_weighted_by_actual_quarter_counts():
    def segment(n, value):
        return dict(quarters=n, joint_dk2_mae=value, joint_dk2_bias=-value, joint_mae=value, joint_bias=-value)

    rows = [dict(at_lower=segment(100, 8), interior=segment(572, 6), at_upper={"quarters": 0}),
            dict(at_lower=segment(300, 4), interior=segment(372, 9), at_upper={"quarters": 0})]
    result = belt_summary(rows)
    assert result["at_lower"]["spread_mae"] == 5
    assert result["at_lower"]["dk2_bias"] == -5
    assert result["at_upper"]["dk2_mae"] is None
    rows[1]["at_lower"]["quarters"] = 200
    with pytest.raises(ValueError, match="grouping"):
        belt_summary(rows)


def test_changes_use_only_paired_intervals_and_keep_cadences_separate():
    def data(n, error):
        return dict(possible=6, paired=n, absolute_change_error_mw=error, signed_change_error_mw=-error,
                    observed_starts=0, modeled_starts=0, hits=0, misses=0, false_alarms=0)

    result = dynamics_summary([{"15": data(1, 8), "30": data(0, 0)}, {"15": data(3, 12)}])
    assert result["15"]["paired"] == 4 and result["15"]["possible"] == 12
    assert result["15"]["paired_change_mae_mw"] == 5
    assert result["15"]["paired_change_bias_mw"] == -5
    assert result["30"]["paired_change_mae_mw"] is None
    with pytest.raises(ValueError, match="Inconsistent"):
        dynamics_summary([{"15": dict(data(1, 0), observed_starts=2)}])


def test_historical_evidence_recovers_the_decision_from_complete_matched_samples():
    plan, proof = registered()
    score = verified(BENCH/"formation-evidence-v2.json",
                     "d2c032bbd5cb5bb2060bbbe9989e735ed25ac97b74e5f0018f8924bffbbbba92")
    assert score["plan_sha256"] == proof["plan_sha256"]
    assert score["run"]["freeze_sha256"] == "4bf99b68ddcbf75a7da5f7d22a011fabe25aa727378f2fce042e072bbcd44adc"
    assert score["total_solves"] == 44352 and set(score["run"]["weeks"]) == set(WEEKS)
    assert score["primary"] == list(WEEKS[1:]) and score["coverage"]["winter"] is None
    coverage = score["coverage"]["regression"]
    assert coverage["per_zone_quarters"] == dict(all=3360, clean=3312, flagged=48)
    assert coverage["native"]["generation"]["paired"] == 485432
    assert coverage["native"]["free_exchange"]["paired"] == 90720
    rows = score["cases"]
    assert set(rows) == (set(plan["experiments"])-set(EXCLUDED)) | {"national", "joint"}
    for row in rows.values():
        assert len(row["by_zone"]) == 38 and len(row["by_spread"]) == 17
        assert all(m["count"] == 3360 for m in [*row["by_zone"].values(), *row["by_spread"].values()])
        assert set(row["weekly"]) == set(WEEKS)
        for field, regions in (("prices", "by_zone"), ("spreads", "by_spread")):
            mae = row["regression"][field]["mae"]
            metric = "price_mae" if field == "prices" else "spread_mae"
            assert mean(row["weekly"][w][metric] for w in WEEKS[1:]) == pytest.approx(mae)
            assert mean(v["mae"] for v in row[regions].values()) == pytest.approx(mae)
        physical = row["energy"]
        assert physical["max_abs_balance_mw"] < 1e-5 and physical["unexplained_mwh"] == 0
        assert physical["generation_mwh"]+physical["unserved_mwh"]+physical["artificial_supply_mwh"] == (
            pytest.approx(physical["demand_mwh"]+physical["artificial_absorption_mwh"], abs=1e-5))
    joint = rows["joint"]["regression"]
    assert {k for k, v in rows.items() if v.get("selection_scope")} == {"low_tranche", "reservoir_low"}
    for key in ("low_tranche", "reservoir_low"):
        assert rows[key]["regression"]["prices"]["mae"] > 0.85*joint["prices"]["mae"]
    assert rows["gas_old"]["regression"]["generation_mw"]["mae_mw"] > 1.02*joint["generation_mw"]["mae_mw"]
    decision = score["decision"]
    assert decision["production"] == "retain_joint" and decision["advance_for_separate_review"] is None
    assert not decision["trial_access"] and not decision["qualified_regions"]
