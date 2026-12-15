"""Audit predeclared panels and historical exposure from plans and metadata, never fresh labels."""

import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path

from euroenergy.routing_inventory import verified
from euroenergy.validation_archive import plan, write
from scripts.rebuild_validation_baseline import WEEK, overlaps
from scripts.verify_foundation import BENCH, require


DESIGN = Path("data/validation/design-v1.json")
UTC = timezone.utc
STUDIES = ("independent-replay", "independent-meter", "external-independent", "italian-independent",
           "nordic-independent", "routing-independent", "france-independent", "planning-replay-windows")
SEASONS = ("winter", "spring", "summer", "autumn")


def stamp(s):
    require(isinstance(s, str) and s.endswith(("Z", "+00:00")), "Missing or ambiguous UTC timestamp")
    t = datetime.fromisoformat(s)
    require(t.utcoffset() == timedelta(0), "Expected explicit UTC bounds")
    return t


def design():
    return verified(DESIGN, plan()["registration_sha256"])


def registered(spec):
    """Lock the entire calendar, including arm assignment, independently of any realized errors."""
    first_allowed = stamp(spec["pre_registration_quarantine_end_exclusive_utc"])
    deadline = stamp(spec["lock"]["before_utc"])
    annual = spec["annual"]
    annual_start = stamp(annual["start_utc"])
    require(stamp(annual["end_exclusive_utc"]) > annual_start and deadline == first_allowed,
            "Inconsistent lock or annual bounds")
    rows = {}
    counts = Counter()
    for item in spec["weeks"]:
        key, arm = item["start_utc"], item["panel"]
        day = date.fromisoformat(key)
        start = datetime.combine(day, datetime.min.time(), UTC)
        season = SEASONS[day.month % 12 // 3]
        require(key == day.isoformat() and key not in rows and first_allowed <= start < start+WEEK <= annual_start,
                "Repeated, previously exposed or annual dates")
        require(day.weekday() == 0 and item["season"] == season and day.year == 2027
                and (day.day-1)//7 in (0, 2), "Wrong week or season")
        expected = ("components", "integrated")[(day.month-1+(day.day-1)//14) % 2]
        require(arm == expected, "Changed panel assignment")
        for other in rows.values():
            require(not overlaps(start, start+WEEK, *other), "Reused quarter")
        rows[key] = (start, start+WEEK)
        counts[arm, season] += 1
    require(counts == {(k, s): 3 for k in ("components", "integrated") for s in SEASONS},
            "Incomplete four-season design")
    return rows


def inventory(spec):
    hashes, episodes = {}, {}

    def record(path):
        raw = path.read_bytes().replace(b"\r\n", b"\n")
        hashes[path.as_posix()] = sha256(raw).hexdigest()
        return json.loads(raw) if path.suffix == ".json" else None

    def add(key, a, b, use, source):
        require(key not in episodes and stamp(a) < stamp(b), "Invalid exposure")
        episodes[key] = dict(start_utc=stamp(a).isoformat(), end_exclusive_utc=stamp(b).isoformat(),
                             prior_use=use, source=source, fresh_eligible=False)

    pilot = "docs/pilot-validation.md"
    swiss = "docs/swiss-price-forecast.md"
    for doc in (pilot, swiss, "docs/data-foundation-readiness.md", "docs/european-evidence.md",
                "docs/site-comparison.md", "docs/source-inventory.md", "docs/swiss-grid-validation.md"):
        record(Path(doc))
    pre = record(BENCH/"de-lu-input-readiness-2026-12-14.json")
    criteria = pre["pre_holdout_model_selection"]
    split, protected = criteria["selection_start_utc"], criteria["holdout_start_utc"]
    require([stamp(protected), stamp(pre["end_exclusive_utc"])] == list(map(stamp, spec["sealed_everywhere_utc"]))
            and pre["ready"] is False and pre["evaluation_price_intervals"] is None, "Holdout status changed")
    add("de-lu-lag", "2025-12-24T23:00Z", pre["start_utc"], "historical_label_lags", pilot)
    add("de-lu-fit", pre["start_utc"], split, "training_and_proxy_fits_partial_coverage", pilot)
    add("de-lu-select", split, protected, "selection_scoring_and_rolling_refits", pilot)
    add("de-lu-sealed", protected, pre["end_exclusive_utc"], "sealed_prior_coverage_checks_only", pilot)
    add("ch-fit", "2026-03-23T00:00Z", "2026-03-27T00:00Z", "hourly_training", swiss)
    add("ch-check", "2026-03-27T00:00Z", "2026-03-30T00:00Z", "hourly_development", swiss)
    add("ch-incomplete", "2026-03-30T00:00Z", "2026-04-06T00:00Z", "partial_unscored", swiss)
    add("prospective", "2026-12-14T23:00Z", "2026-12-16T23:00Z", "capture_quality_only",
        "data/validation/capture-v1.json")
    record(Path("data/validation/capture-v1.json"))
    base = verified(BENCH/"validation-baseline-v1.json", spec["baseline_sha256"])
    replay = {}
    for study in STUDIES:
        path = Path("data")/(study+"-2026.json")
        data = record(path)
        if study == "independent-meter":
            require(hashes["data/independent-replay-2026.json"] == data["replay_plan_sha256"],
                    "Changed meter comparison")
            for key in data["windows"]:
                w = replay[key]
                add("meters/"+key, w["start"], w["end_exclusive"], "meter_validation", path.as_posix())
            continue
        if study == "independent-replay":
            replay = data["windows"]
        for key, w in data["windows"].items():
            role = w.get("role", "planning_join")
            if study != "planning-replay-windows":
                add(study+"/"+key+"/fit", w["calibration_start"], w["start"],
                    "prior_inputs_and_calibration", path.as_posix())
            if key in {"late_november", "winter_trade", "september", "october"} or (
                    key == "june" and study == "routing-independent"):
                role = "partial_or_unscored"
            elif study == "planning-replay-windows":
                role = "planning_crosswalk"
            elif role in {"independent", "fresh"}:
                role = "previous_comparison"
            add(study+"/"+key, w["start"], w["end_exclusive"], role, path.as_posix())
    for name, row in base["windows"].items():
        add("regression/"+name, row["start"], row["end_exclusive"], "regression", "docs/validation-baseline.md")
    record(Path("docs/validation-baseline.md"))
    intervals = {k: (stamp(v["start_utc"]), stamp(v["end_exclusive_utc"])) for k, v in episodes.items()}
    for key, bounds in intervals.items():
        require(bounds[1] <= stamp(spec["pre_registration_quarantine_end_exclusive_utc"]), "Future evidence reused")
        if key != "de-lu-sealed":
            require(not overlaps(*bounds, *intervals["de-lu-sealed"]), "Protected input overlap")
    shared = {key: [k for k in sorted(intervals) if k != key and overlaps(*bounds, *intervals[k])]
              for key, bounds in intervals.items()}
    return dict(episodes=episodes, overlapping_episodes=shared, source_sha256=hashes,
                unknown_history="Exclude all pre-2027 dates, including old archives, undocumented access, partial "
                                "national studies, broad commodity and weather archives and unverified label history.",
                sealed_history="Prior SMARD coverage validation is documented. Historical access to individual values "
                               "is not certified absent. No score, inspection or downstream use is authorized.",
                scenario_history="Previous simulated 2026-2050 trajectories and planning references are development "
                                 "only. Calendar overlap with simulations does not supply observed labels.")


def report():
    spec = design()
    rows = registered(spec)
    return dict(schema_version=1, design_sha256=plan()["registration_sha256"], **inventory(spec),
                weeks=len(rows), quarters_per_panel=12*672, fresh_labels_read=0,
                status="registered_only", candidate_lock_complete=False, scoring_enabled=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = report()
    write(args.output, result)
    print(len(result["episodes"]), "exposure records,", result["weeks"], "reserved weeks")
