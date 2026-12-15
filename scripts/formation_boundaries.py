"""Count whole-day boundary risks for G02 without any trial archive reads or API calls."""

import argparse
from collections import Counter
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from euroenergy.routing_inventory import verified
from euroenergy.validation_archive import plan, write
from scripts.formation_calendar import DAY, UTC, WINDOWS, cells, component_calendar, iso, overlap, scope
from scripts.formation_sources import CLOCK, instruments, whole_days
from scripts.register_validation import design, registered, stamp
from scripts.verify_foundation import BENCH, require


HISTORICAL = "b4741c551d623760562d050b90144362f8abca81702c5c6882c5e8539e9f721f"
TIMES = {"price": ((-1, 12, 30), (-1, 17, 45), (1, 12, 0)),
         "capacity": ((-1, 9, 0), (1, 12, 0))}


def checkpoints(day, stream):
    return [datetime.combine(day+shift*DAY, time(hour, minute), UTC) for shift, hour, minute in TIMES[stream]]


def delivery_days(start, stop, reserved, label):
    """Expand only calendar coordinates. Omit a week from the exclusions only for its own evaluation."""
    require(start.tzinfo == UTC and stop.tzinfo == UTC and stop-start == 7*DAY, "One UTC week required")
    if label is not None:
        require(reserved.get(label) == (start, stop), "Wrong trial week")
    days = {}
    for a, b in whole_days(start, stop):
        day = a.astimezone(ZoneInfo(CLOCK)).date()
        hits = {}
        for key, interval in reserved.items():
            if key == label:
                continue
            require(overlap(start, stop, interval) == 0, "Requested slice crosses an excluded week")
            covered = overlap(a, b, interval)
            if covered:
                require(key != "sealed", "Expanded day touches the forecast holdout")
                hits[key] = covered
        days[day] = dict(start=a, end=b, use=(max(a, start), min(b, stop)),
                         quarters=cells(max(a, start), min(b, stop)),
                         extra_before=cells(a, max(a, start)), extra_after=cells(min(b, stop), b), hits=hits)
    require(sum(d["quarters"] for d in days.values()) == 672, "Incomplete UTC coverage")
    return days


def count_stream(days, series, stream):
    slots = [slot for day in days for slot in checkpoints(day, stream)]
    return dict(instruments=series, series_days=len(days)*series, checkpoint_cells=len(slots)*series,
                first_checkpoint_utc=iso(min(slots)), last_checkpoint_utc=iso(max(slots)),
                required_quarters=sum(d["quarters"] for d in days.values())*series,
                additional_whole_day_quarters=sum(d["extra_before"]+d["extra_after"] for d in days.values())*series)


def analyze():
    spec = design()
    history = verified(BENCH/"formation-sources-v1.json", HISTORICAL)
    require(history["clock_tested"] == CLOCK and history["baseline_sha256"] == spec["baseline_sha256"],
            "Wrong historical clock evidence")
    sources = verified(Path("data/validation/source-windows-v1.json"), WINDOWS)
    rules = {s["key"]: s for s in sources["scopes"]}
    require(rules["price"]["checkpoints_utc"] == "D-1 12:30 and 17:45, then D+1 12:00"
            and rules["capacity"]["checkpoints_utc"] == "D-1 09:00 and D+1 12:00"
            and rules["price"]["eligibility"].startswith("Labels only."), "Changed source roles or times")
    groups = scope()["calibration_by_model"]
    n_prior = len(groups["candidate"])
    products = instruments()
    calendar = component_calendar(spec)
    protected = dict(registered(spec), sealed=tuple(map(stamp, spec["sealed_everywhere_utc"])))
    panels = {r["start_utc"]: r["panel"] for r in spec["weeks"]}
    trial, prior, weeks, hits = {}, {}, {}, Counter()
    for key, info in calendar["weeks"].items():
        start, stop = protected[key]
        dates = delivery_days(start, stop, protected, key)
        lag = delivery_days(start-7*DAY, start, protected, None)
        require(not any(d["hits"] for d in dates.values()), "Outcome envelope crosses another panel")
        require(trial.keys().isdisjoint(dates) and prior.keys().isdisjoint(lag), "Repeated source day")
        require([d["quarters"] for d in lag.values()] ==
                [d["calibration_quarters"] for d in info["nordic_calibration_slices"]],
                "Prior delivery clock differs from historical assumption")
        risky = {}
        for day, detail in lag.items():
            if detail["hits"]:
                risky[day.isoformat()] = detail["hits"]
                for other, count in detail["hits"].items():
                    hits[panels[other]] += count
        shared, = dates.keys() & lag.keys()
        weeks[key] = dict(prior_first_date=min(lag).isoformat(), shared_date=shared.isoformat(),
                          trial_last_date=max(dates).isoformat(), prior_on_shared_day=lag[shared]["quarters"],
                          trial_on_shared_day=dates[shared]["quarters"], whole_prior_day_conflicts_per_zone=risky,
                          first_capacity_checkpoint_utc=iso(min(checkpoints(min(dates), "capacity"))),
                          first_price_checkpoint_utc=iso(min(checkpoints(min(dates), "price"))),
                          last_checkpoint_utc=iso(max(checkpoints(max(dates), "price"))),
                          evidence_deadline_utc=info["evidence_deadline_utc"])
        trial.update(dates)
        prior.update(lag)
    require(hits == calendar["reserved_in_whole_day_requests_per_zone"], "Different reserved intersections")
    shared = prior.keys() & trial.keys()
    require(shared == {day for day, d in prior.items() if any(panels[k] == "components" for k in d["hits"])},
            "Component series and reserved date intersections disagree")
    # Also check a prior window's first day when the preceding week was a component week.
    for day in shared:
        a, b = sorted([trial[day]["use"], prior[day]["use"]])
        require(a[0] == trial[day]["start"] and a[1] == b[0] and b[1] == trial[day]["end"],
                "Incomplete partition of shared local day")
    conflicts = sum(bool(d["hits"]) for d in prior.values())
    lock = stamp(spec["lock"]["before_utc"])
    before_lock = sum(cells(d["use"][0], min(lock, d["use"][1])) for d in prior.values() if d["use"][0] < lock)
    adjacent = sorted(d.isoformat() for d in shared if d.isoformat() not in weeks)
    return dict(schema_version=1, mode="calendar_only", access_authorized=False, trial_scores=0,
                clock_assumption=CLOCK, historical_metadata_sha256=HISTORICAL,
                design_sha256=plan()["registration_sha256"], source_windows_sha256=WINDOWS,
                lock_before_utc=iso(lock), weeks=weeks,
                component_labels_A44=count_stream(trial, len(products["A44"]), "price"),
                component_limits_A31=count_stream(trial, len(products["A31"]), "capacity"),
                prior_A44=dict(role_approved=False, checkpoints_registered=False, instruments_by_role=groups,
                               required_quarters=n_prior*sum(d["quarters"] for d in prior.values()),
                               series_days=n_prior*len(prior), reserved_conflict_series_days=conflicts*n_prior,
                               shared_with_component_labels_series_days=n_prior*len(shared),
                               shared_with_earlier_component_dates=adjacent,
                               reserved_quarters_on_full_days={k: v*n_prior for k, v in hits.items()},
                               delivery_quarters_before_lock=n_prior*before_lock))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = analyze()
    args.output.parent.mkdir(exist_ok=True, parents=True)
    write(args.output, result)
    print({k: v for k, v in result.items() if k != "weeks"})
