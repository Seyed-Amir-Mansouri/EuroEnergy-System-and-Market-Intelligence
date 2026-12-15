"""Preserve the winter and summer external trade validation design before accessing observations."""

from pathlib import Path

from euroenergy.italian_validation_plan import read_italian_plan
from euroenergy.nordic_plan import INHERITED_PLAN, _validate_windows, read_nordic_plan
from euroenergy.routing_inventory import verified
from euroenergy.routing_plan import read_routing_plan
from euroenergy.validation_plan import PLAN_SHA256, read_plan


STUDY = "external-independent-2026"
PLAN = Path("data")/(STUDY+".json")
PIN = "81881d18aa86cd14038e8fbd75f960c26348963b5c2228259a0a8f20d002822b"
ARCHIVE = Path("raw/entsoe")/STUDY
BENCHMARKS = Path("docs/benchmarks")


def read_external_plan(path=PLAN):
    study = verified(path, PIN)
    original = read_plan(INHERITED_PLAN)
    previous = {**original["windows"], **read_nordic_plan()["windows"], **read_routing_plan()["windows"],
                **read_italian_plan()["windows"]}
    _validate_windows(study, {"windows": previous})
    for key, suffix in (("market", ""), ("grid", "-grid")):
        evidence = verified(BENCHMARKS/("march-2026-external-trade"+suffix+".json"),
                            study["development_"+key+"_sha256"])
        if (evidence["forecast_eligible"] or not set(study["design"][key+"_cases"]).issubset(evidence["cases"])):
            raise ValueError("Unexpected external trade benchmark or eligibility")
    if study["inherited_replay_sha256"] != PLAN_SHA256 or study["forecast_eligible"] or study["cadence_minutes"] != 15:
        raise ValueError("Unexpected inherited protocol")
    study["reference"] = study["controls"]["geography"]
    study["cases"] = {name: original["cases"][name] for name in (study["controls"]["national"], study["reference"])}
    for key in ("model", "observed_zones", "internal_spreads", "commercial_corridors"):
        study[key] = original[key]
    return study
