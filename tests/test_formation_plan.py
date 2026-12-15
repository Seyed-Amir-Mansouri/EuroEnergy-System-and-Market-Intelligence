from copy import deepcopy

import pytest

from scripts.formation_plan import registered, validate


def test_registration_includes_both_pure_and_combined_configurations():
    plan = registered()
    assert len(plan["experiments"]) == len(plan["configuration_sha256"]) == 9
    for name in ("belt", "renewable", "gas_single", "gas_blocks"):
        assert plan["alternatives"][name]["purpose"] == "diagnostic"
    plan["alternatives"]["water_blocks"]["first_ceiling"] = 2.
    with pytest.raises(ValueError, match="Altered configuration"):
        validate(plan)


def test_changes_to_the_development_sample_or_extra_variants_are_rejected():
    plan = registered()
    plan["weeks"][0] = "march"
    with pytest.raises(ValueError, match="controls or dates"):
        validate(plan)
    plan = registered()
    for name in ("third", "fourth"):
        plan["alternatives"][name] = deepcopy(plan["alternatives"]["gas_single"])
    with pytest.raises(ValueError, match="Unbounded"):
        validate(plan)


def test_cannot_repeat_a_module_or_omit_a_prespecified_case():
    plan = registered()
    plan["experiments"].append(["water_median", "water_blocks"])
    with pytest.raises(ValueError, match="Invalid experiment"):
        validate(plan)
    plan = registered()
    plan["experiments"].remove(["belt"])
    with pytest.raises(ValueError, match="missing isolated"):
        validate(plan)
