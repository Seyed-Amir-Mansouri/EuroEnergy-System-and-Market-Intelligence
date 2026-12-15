"""Validate the bounded G02 development plan without reading any market outcomes."""

from collections import Counter
import hashlib
import json
from pathlib import Path

from euroenergy.routing_inventory import verified
from scripts.formation_inputs import WEEKS
from scripts.register_validation import design
from scripts.verify_foundation import require


PLAN = Path("data/validation/formation-development-v1.json")
SHA = "89aa59595e014d520147bbf1d07152dcbd7a612a99e5662a0d899ba9809ee096"


def digest(config):
    return hashlib.sha256(json.dumps(config, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def validate(plan):
    controls = design()
    require(plan["baseline_sha256"] == controls["baseline_sha256"] and plan["weeks"] == list(WEEKS[1:])
            and plan["separate_check"] == WEEKS[0] and plan["purpose"] == "development_and_regression_only",
            "Different historical controls or dates")
    variants = plan["alternatives"]
    families = Counter(v["module"] for v in variants.values())
    require(0 < max(families.values()) <= controls["selection"]["max_alternatives_per_module"]
            and all(v["reason"].strip() and v["method"].strip() and v["purpose"] in {"selection", "diagnostic"}
                    for v in variants.values()), "Unbounded or unjustified alternatives")
    configurations = {}
    for trial in plan["experiments"]:
        name = "+".join(trial) or "joint"
        require(name not in configurations and set(trial) <= set(variants)
                and len({variants[k]["module"] for k in trial}) == len(trial), "Invalid experiment")
        configurations[name] = digest([[k, variants[k]] for k in trial])
    require(configurations == plan["configuration_sha256"] and set(variants) < set(configurations)
            and "joint" in configurations, "Altered configuration or missing isolated experiment")


def registered():
    plan = verified(PLAN, SHA)
    validate(plan)
    return plan


if __name__ == "__main__":
    print(registered()["configuration_sha256"])
