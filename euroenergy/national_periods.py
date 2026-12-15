"""National clocks for the frozen market, routing, Italian and external trade studies."""

from functools import lru_cache

import pandas as pd

from euroenergy.nordic_plan import INHERITED_PLAN, read_nordic_plan
from euroenergy.validation_plan import read_plan


def periods(*, chronological=True, routing=False):
    spans = {"march": {"calibration_start": "2026-03-16T00:00Z", "start": "2026-03-23T00:00Z",
                       "end_exclusive": "2026-03-30T00:00Z"}}
    spans.update({k: v for k, v in read_plan(INHERITED_PLAN)["windows"].items() if v["role"] == "independent"})
    spans.update(read_nordic_plan()["windows"])
    if routing:
        from euroenergy.routing_plan import read_routing_plan

        spans.update(read_routing_plan()["windows"])
    return dict(sorted(spans.items(), key=lambda item: item[1]["start"])) if chronological else spans


def additional_periods():
    from euroenergy.external_validation_plan import read_external_plan
    from euroenergy.italian_validation_plan import read_italian_plan

    return {**read_italian_plan()["windows"], **read_external_plan()["windows"]}


def period(window):
    frozen = periods(routing=True)
    if window not in frozen:
        frozen.update(additional_periods())
    if window not in frozen:
        raise ValueError("Unknown frozen national comparison")
    return frozen[window]


@lru_cache(maxsize=11)
def clock(window):
    span = period(window)
    full = pd.date_range(span["calibration_start"], span["end_exclusive"], freq="15min", inclusive="left")
    if len(full) != 1344 or full[672] != pd.Timestamp(span["start"]):
        raise ValueError("Need contiguous calibration and evaluation weeks")
    return full
