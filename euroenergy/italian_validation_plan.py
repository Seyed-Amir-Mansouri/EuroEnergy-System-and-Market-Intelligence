"""Lock the two new Italian validation windows before inspecting data or results."""

from pathlib import Path

from euroenergy.nordic_plan import _validate_windows, read_nordic_plan
from euroenergy.routing_inventory import verified
from euroenergy.routing_plan import PLAN_DIGEST as ROUTING, read_routing_plan
from euroenergy.validation_plan import PLAN_SHA256, read_plan


PLAN = Path("data/italian-independent-2026.json")
PIN = "6f778abf4bdb6680fe0fe684fc0f4bd5f637be2eab223f0894d7356eff1a0e7b"
STUDY = "italian-independent-2026"
ARCHIVE = Path("raw/entsoe")/STUDY
INVENTORY = Path("outputs/data-foundation/italian-independent-2026/panel-audit-01/may.json")
INVENTORY_SHA = "4b0d3b6181ca88d37ffc5c4c5ea2c389b93bd997a9056e85bf81d1001d8de94c"
COVERAGE = Path("docs/benchmarks/italian-independent-panel-2026.json")
COVERAGE_SHA = "7a64c8cd9e044fefd0b99d07311a75d4d41f1f0afa84360c0a0bc83f62e0100e"


def read_italian_plan(path=PLAN):
    study = verified(path, PIN)
    original = read_plan("data/independent-replay-2026.json")
    earlier = {**original["windows"], **read_nordic_plan()["windows"], **read_routing_plan()["windows"]}
    _validate_windows(study, {"windows": earlier})
    development = verified(Path("docs/benchmarks/march-2026-italian-generation.json"), study["development_sha256"])
    if (study["inherited_replay_sha256"] != PLAN_SHA256 or study["routing_plan_sha256"] != ROUTING
            or study["forecast_eligible"] is not False or development["forecast_eligible"] is not False
            or not set(study["comparison"]["cases"]).issubset(development["cases"])
            or study["cadence_minutes"] != 15 or development["quarters"] != 672):
        raise ValueError("Incompatible Italian design or use")
    study["reference"] = study["controls"]["geography"]
    study["cases"] = {name: original["cases"][name] for name in (study["controls"]["national"], study["reference"])}
    for key in ("model", "observed_zones", "internal_spreads", "commercial_corridors"):
        study[key] = original[key]
    return study


def may_inputs():
    """Only May has a complete native A44/A31 panel. The paired test remains incomplete."""
    from euroenergy.nordic_panel import _load

    report = verified(COVERAGE, COVERAGE_SHA)
    full = read_italian_plan()
    if (report["periods"] != full["windows"] or report["verified_windows"] != ["may"]
            or report["plan_sha256"] != PIN or report["forecast_eligible"] is not False):
        raise ValueError("Unexpected independent input coverage")
    plan = dict(full, windows={"may": full["windows"]["may"]})
    if report["complete_panel_sha256"]["may"] != INVENTORY_SHA:
        raise ValueError("Inconsistent May price evidence")

    def load(root, timeline, start, *, inventory_path=INVENTORY):
        return _load(root, timeline, start, inventory_path, plan, ARCHIVE, INVENTORY_SHA, PIN)

    return plan, load, PIN


def inventory(path=INVENTORY):
    from euroenergy.nordic_panel import _inventory

    return _inventory(path, INVENTORY_SHA, PIN)
