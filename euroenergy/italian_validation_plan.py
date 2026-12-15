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
