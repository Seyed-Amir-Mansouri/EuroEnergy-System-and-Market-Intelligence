"""Reconcile the published short study and the G04 one-policy full study registration."""

import json
from math import fsum

import pytest

from scripts.hydro_episode_report import REPORT, STUDY
from scripts.hydro_episodes import LOCK as EPISODE_LOCK, PLAN as EPISODE_PLAN, SHA, fingerprint
from scripts.hydro_replay import LOCK, PLAN, VALUES
from scripts.verify_hydro_reference import reference


def test_replay_is_the_registered_terminal_adjusted_selection():
    plan = json.loads(PLAN.read_bytes())
    seal = json.loads(LOCK.read_bytes())
    earlier = json.loads(EPISODE_PLAN.read_bytes())
    assert fingerprint(PLAN) == seal["plan"]
    assert fingerprint(EPISODE_PLAN) == SHA
    assert fingerprint(EPISODE_LOCK) == STUDY == seal["inherited_code_and_environment"]
    assert fingerprint(REPORT) == plan["episodes"]
    report = json.loads(REPORT.read_bytes())
    raw = report["results"]
    selection = raw["selection"]
    assert raw["selection_sha256"] == seal["selection"]
    assert set(raw["order"]) == set(earlier["windows"]) == set(raw["cases"]) == set(report["costs"])
    assert all(v["completed"] for v in report["costs"].values())
    assert len(raw["order"]) == 6 and all(len(row["elapsed_by_day"]) == 14 for row in report["costs"].values())
    ranks = {}
    for role, result in selection["roles"].items():
        cases = [raw["cases"][k]["roles"][role] for k in raw["order"]]
        assert result["quarters"] == 8064 and len(raw["totals"][role]["areas"]) == 120
        for key in ("unserved_mwh", "system_hours", "terminal_draw_mwh", "adjusted_mwh"):
            assert fsum(row[key] for row in cases) == pytest.approx(result[key], rel=0, abs=1e-5)
        assert fsum(row["unmet_mwh"] for row in raw["totals"][role]["areas"].values()) == pytest.approx(
            result["unserved_mwh"], rel=0, abs=1e-5)
        assert result["adjusted_mwh"] == pytest.approx(
            result["unserved_mwh"]+result["terminal_draw_mwh"], rel=0, abs=1e-5)
        assert max(max(case["errors"].values()) for case in cases) <= 1e-5
        ranks[role] = tuple(round(result[k], 5) for k in ("adjusted_mwh", "unserved_mwh", "system_hours"))
    assert min(ranks, key=ranks.get) == "control"
    assert min(("water_value", "soft_stock"), key=ranks.get) == selection["challenger"] == plan["policy"]
    assert seal["objective_keys"] == [VALUES] and selection["qualification"] == "pending"
    assert plan["reserve_sha256"] == earlier["reserve_sha256"]
    baseline = reference()
    assert baseline["hard_inputs_sha256"] == seal["hard_inputs_sha256"]
    assert baseline["unserved_mwh"] == plan["baseline_mwh"] == 2*plan["threshold_mwh"]
    assert plan["quarters"] == baseline["quarters"] == 844224


def test_incomplete_episodes_are_traceable_but_excluded_from_comparison():
    old = json.loads(REPORT.with_name("hydro-episodes-incomplete-v1.json").read_bytes())
    assert "selection" not in old and old["correction"]["retry"] == STUDY
    assert old["correction"]["archive_windows_reproduced"] == 84
    assert {k for k, item in old["cases"].items() if not item["cost"]["completed"]} == {"no5_spring", "se1_autumn"}
