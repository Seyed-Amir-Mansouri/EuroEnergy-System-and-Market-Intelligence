"""Offline checks for the historical G02 engineering registration."""

from copy import deepcopy

import pytest

from scripts.formation_v2_plan import check_controls, clocks, configurations, registered
from scripts.formation_inputs import WEEKS
from scripts.formation_reproduction import nomination


def test_registration_has_six_historical_clocks_and_distinct_contrasts():
    plan, proof = registered()
    assert tuple(proof["windows"]) == WEEKS
    assert plan["weeks"] == list(WEEKS[1:]) and plan["separate_check"] == "march"
    assert len(set(proof["configuration_sha256"].values())) == len(plan["experiments"]) == 13
    assert not set(plan["eligible"]) & {"reservoir", "gas", "gas_old", "gas_coal", "westbound"}
    assert plan["denominators"]["native_generation_paired"] == 485432
    assert not plan["trial_access"] and not plan["production_change"]


@pytest.mark.parametrize("case", ["gas", "reservoir", "reservoir_westbound"])
def test_reference_and_sensitivities_cannot_be_promoted(case):
    plan, _ = registered()
    plan["eligible"].append(case)
    with pytest.raises(ValueError, match="Ineligible"):
        configurations(plan)


def test_configurations_cover_the_full_protocol_and_each_mechanism():
    plan, proof = registered()
    plan["screen"]["price_reduction_vs_joint"] = 0.01
    updated = configurations(plan)
    assert all(value != proof["configuration_sha256"][key] for key, value in updated.items())
    plan["experiments"]["extra"] = ["low_tranche", "low_tranche"]
    with pytest.raises(ValueError, match="Invalid experiment"):
        configurations(plan)


@pytest.mark.parametrize(("column", "value", "reason"), [
    ("calibration_start", "2026-05-10T21:45:00Z", "holdout"),
    ("end_exclusive", "2027-01-11T00:00:00Z", "Reserved"),
    ("start", "2026-05-18T00:15:00Z", "clock"),
    ("manifest_sha256", "0"*64, "mismatch"),
])
def test_unapproved_clocks_and_sources_fail_before_loading_observations(column, value, reason):
    plan, proof = registered()
    windows = proof["windows"]
    audit = {k: dict(start_utc=w["start"], source_manifest_sha256=w["manifest_sha256"],
                     comparison_sha256=w["comparison_sha256"]) for k, w in windows.items()}
    windows["may"][column] = value
    with pytest.raises(ValueError, match=reason):
        clocks(plan, windows, audit, nomination()["windows"])


def test_pairing_includes_march_and_all_outputs_but_allows_independent_solve_times():
    plan, proof = registered()
    windows = proof["windows"]
    expected = {"weeks": {key: {role: dict(clearing_seconds=1., areas=areas, quarters=672,
                                          comparison_sha256=row["comparison_sha256"],
                                          maximum_absolute_differences={"generation_mw": 1e-10},
                                          energy={"unserved_mwh": 0.})
                                for role, areas in plan["controls"].items()} for key, row in windows.items()}}
    result = deepcopy(expected)
    case = result["weeks"]["march"]["joint"]
    case["clearing_seconds"] = 10.
    assert check_controls(result, expected, plan, windows)["solves"] == 8064
    case["energy"]["unserved_mwh"] = 1.
    with pytest.raises(ValueError, match="evidence changed"):
        check_controls(result, expected, plan, windows)
    case["maximum_absolute_differences"]["generation_mw"] = 1.
    with pytest.raises(ValueError, match="tolerance"):
        check_controls(result, expected, plan, windows)
    del result["weeks"]["march"]
    with pytest.raises(ValueError, match="Incomplete"):
        check_controls(result, expected, plan, windows)
