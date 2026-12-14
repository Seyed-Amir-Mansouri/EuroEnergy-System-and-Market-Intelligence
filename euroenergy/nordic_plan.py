"""Validate the independent Nordic comparison before opening any observations."""

import hashlib
import json
from pathlib import Path

import pandas as pd

from euroenergy.validation_plan import PLAN_SHA256, _windows, read_plan


NORDIC_PLAN = Path("data/nordic-independent-2026.json")
INHERITED_PLAN = Path("data/independent-replay-2026.json")
NORDIC_SHA256 = "5f8dd39e42bd1034ede58273d93295c4c2ae7dd98e4bb16ce34d3f097fd3a057"


def _validate_windows(study, inherited):
    protected = {name: (first, end) for name, first, _, end in _windows(inherited)}
    # The embargo is defined by German delivery days, including the first evening in UTC.
    protected["DE-LU holdout"] = tuple(
        pd.Timestamp(day, tz="Europe/Berlin").tz_convert("UTC") for day in ("2026-04-13", "2026-05-11")
    )
    week = pd.Timedelta(days=7)
    for name, first, start, end in _windows(study):
        for other, (left, right) in protected.items():
            if first < right and left < end:
                raise ValueError(f"{name} overlaps {other}, including calibration")
        if (study["windows"][name]["role"] != "independent" or first.weekday() != 0
                or first != first.normalize() or first.utcoffset() != pd.Timedelta(0)
                or start-first != week or end-start != week):
            raise ValueError("Require consecutive full UTC calibration and replay weeks starting Monday")
        protected[name] = first, end


def read_nordic_plan(path=NORDIC_PLAN, inherited_path=INHERITED_PLAN):
    """Expand only the two prespecified controls, keeping the prior study immutable."""
    raw = Path(path).read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != NORDIC_SHA256:
        raise ValueError("Nordic design differs from the frozen 2026 plan")
    study = json.loads(raw)
    inherited = read_plan(inherited_path)
    if study["inherited_replay_sha256"] != PLAN_SHA256:
        raise ValueError("Incompatible underlying replay design")
    _validate_windows(study, inherited)
    controls = study["controls"]
    study["cases"] = {inherited_key: inherited["cases"][inherited_key]
                      for inherited_key in (controls["national"], controls["geography"])}
    study["reference"] = controls["geography"]
    for key in ("model", "observed_zones", "internal_spreads", "commercial_corridors"):
        study[key] = inherited[key]
    return study


def configurations(plan):
    design = plan["design"]
    return tuple(
        f"{demand}/{'' if offer == 'fixed' else offer + '_'}{transfer}"
        for demand in design["swedish_demand"]
        for offer in design["norwegian_offer"]
        for transfer in design["transfer"]
    )
