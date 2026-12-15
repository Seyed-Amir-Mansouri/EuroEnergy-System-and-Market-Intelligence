"""Prespecified commercial routing comparison for two new independent UTC weeks."""

import hashlib
import json
from pathlib import Path

from euroenergy.nordic_plan import NORDIC_SHA256, _validate_windows, read_nordic_plan
from euroenergy.validation_plan import PLAN_SHA256, read_plan


PLAN = Path("data/routing-independent-2026.json")
PLAN_DIGEST = "661f820cf607134deb199bec2baa72b17bdd2b0ccc3d173e893c5c0c6286b32b"
GEOGRAPHY = "routing-independent-2026"


def read_routing_plan(path=PLAN):
    raw = Path(path).read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != PLAN_DIGEST:
        raise ValueError("Routing study differs from the frozen design")
    study = json.loads(raw)
    if (study["inherited_replay_sha256"] != PLAN_SHA256 or study["nordic_plan_sha256"] != NORDIC_SHA256
            or study["forecast_eligible"] is not False):
        raise ValueError("Incompatible underlying plans or forecast usage")
    earlier = read_plan("data/independent-replay-2026.json")
    nordic = read_nordic_plan()
    _validate_windows(study, {"windows": {**earlier["windows"], **nordic["windows"]}})
    study["reference"] = study["controls"]["geography"]
    study["cases"] = {earlier_key: earlier["cases"][earlier_key] for earlier_key in
                      (study["controls"]["national"], study["reference"])}
    for key in ("model", "observed_zones", "internal_spreads", "commercial_corridors"):
        study[key] = earlier[key]
    return study
