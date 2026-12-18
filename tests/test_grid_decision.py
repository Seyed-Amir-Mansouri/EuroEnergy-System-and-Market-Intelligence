"""Cross-check G03 aggregates without depending on private Nordic files or reading any new observations."""

import json
from pathlib import Path

import pytest

from scripts.grid_experiments import PRIORITY
from scripts.grid_scorecard import BASELINES, decision
from scripts.grid_study import LOCK, PLAN, WINDOWS, fingerprint
from scripts.reproduce_grid import RELEASE


def test_results_match_frozen_decision_and_required_clocks():
    lock = json.loads(LOCK.read_bytes())
    plan = json.loads(PLAN.read_bytes())
    data = json.loads(RELEASE.read_bytes())
    assert fingerprint(PLAN) == lock["plan_sha256"]
    assert fingerprint(LOCK) == data["lock_sha256"]
    assert len(data["signed_exports"]) == 12
    assert data["decision"] == decision(data["panels"], data["weeks"], plan["thresholds"])
    assert data["decision"]["physical_checks"]
    assert not data["decision"]["month_coverage_pass"]
    assert data["decision"]["action"] == "retain joint"
    for week, days in [("july", 31), ("november", 30)]:
        for country, evidence in data["weeks"][week].items():
            for record in evidence["cuts"].values():
                step = 60 if country == "DK" else 15
                assert record["coverage"]["readings"] == 7*1440//step
                assert record["coverage"]["calendar_expected"] == days*1440//step
                assert record["coverage"]["study_share"] == 1
                assert len(record["daily_gain_mw"]) == 7
    access = json.loads(Path("data/validation/grid-development-access-v1.json").read_bytes())
    assert not access["trial_access"]
    assert [a[:10] for a, _ in access["delivery_windows_utc_half_open"]] == list(WINDOWS.values())


@pytest.mark.parametrize("country,label", PRIORITY.items())
def test_pooled_direction_and_baseline(country, label):
    data = json.loads(RELEASE.read_bytes())
    pooled = data["panels"][label]
    rows = [data["weeks"][week][country]["cuts"][label] for week in WINDOWS]
    for key in (*BASELINES, "candidate"):
        model = pooled["scores"][key]
        assert model["count"] == 1344
        assert model["mae"] == pytest.approx(sum(r["scores"][key]["mae"] for r in rows)/2)
        assert model["bias"] == pytest.approx(model["mean_mw"]-model["mean_meter_mw"])
    assert pooled["best"] == min(BASELINES, key=lambda k: pooled["scores"][k]["mae"])
    assert pooled["gain_mw"] < 0
    assert not any(data["decision"]["priority_pass"][label].values())
    for week in WINDOWS:
        stress = data["weeks"][week][country]["sensitivity"]
        assert stress["ties"]["default"]["count"] == 56
        assert stress["ties"]["max_default_gap_mw"] < 1e-4
        if country == "NO":
            assert stress["hydro"]["mae_change_mw"] < 0 < stress["demand"]["mae_change_mw"]
            lower, upper = stress["possible_hydro_gain_mw"]
            assert lower < 0 < upper
