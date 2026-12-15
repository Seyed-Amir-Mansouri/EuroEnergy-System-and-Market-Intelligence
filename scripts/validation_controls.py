"""Fail-closed G01 checks on development vintages and selection metadata. No fresh score entrypoint."""

from dataclasses import dataclass
from datetime import timedelta
from math import isfinite
import re

import numpy as np

from euroenergy.validation_archive import plan
from scripts.rebuild_validation_baseline import overlaps
from scripts.register_validation import SEASONS, design, registered, stamp
from scripts.verify_foundation import require


@dataclass(frozen=True)
class Sample:
    source: str
    area: str
    field: str
    start_utc: str
    native_minutes: int


@dataclass(frozen=True)
class Vintage:
    sample: Sample
    revision: int
    published_utc: str
    revised_utc: str
    received_utc: str
    available_utc: str
    value: float
    source_sha256: str
    issue_utc: str | None = None
    imputed: bool = False
    # Nonempty for every derived input. References are exact (sample, revision) pairs.
    parents: tuple = ()


def checksum(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def development_window(a, b, spec):
    start, stop = stamp(a), stamp(b)
    require(start < stop <= stamp(spec["pre_registration_quarantine_end_exclusive_utc"]),
            "Reserved or undefined development interval")
    require(not overlaps(start, stop, *map(stamp, spec["sealed_everywhere_utc"])),
            "Direct or upstream holdout exposure")
    return start, stop


def check_lock(lock):
    """Check a proposed future freeze. Passing cannot enable scoring in G01."""
    spec = design()
    rules = spec["lock"]
    expected_design_hash = plan()["registration_sha256"]
    require(checksum(expected_design_hash) and lock["design_sha256"] == expected_design_hash,
            "Different evaluation protocol")
    require(stamp(lock["locked_at_utc"]) < stamp(rules["before_utc"]) and
            lock["outcomes_opened"] is False, "Late lock or previously exposed sample")
    require(set(lock["models"]) == set(rules["roles"]), "Every competitor must be frozen")
    for record in lock["models"].values():
        require(set(record) == set(rules["required_per_candidate"]) and all(map(checksum, record.values())),
                "Missing frozen model or dependency")
    require(lock["training_windows"], "Missing training history")
    for a, b in lock["training_windows"]:
        _, end = development_window(a, b, spec)
        require(end <= stamp(lock["locked_at_utc"]), "Training after freeze")
    registered(spec)


def as_of(vintages, expected, *, decision_utc, closure_utc, approved_sources):
    """Require the exact development cells and their full dependency graph before any comparison.

    approved_sources maps (source, area, field, native_minutes) to the reviewed role and set
    of eligible response hashes. Supply only the decision-time slice. A later receipt in the
    slice is an error, even when an older eligible revision is present.
    """
    spec = design()
    cutoff = min(stamp(decision_utc), stamp(closure_utc)-timedelta(hours=1))
    require(expected and len(set(expected)) == len(expected), "Empty or duplicate expected sample")
    by_key, by_sample = {}, {}
    for v in vintages:
        s = v.sample
        require(type(s.native_minutes) is int and s.native_minutes in (15, 30, 60), "Invalid cadence")
        begin = stamp(s.start_utc)
        require(not begin.second and not begin.microsecond and begin.minute % s.native_minutes == 0,
                "Misaligned delivery")
        end = begin+timedelta(minutes=s.native_minutes)
        development_window(s.start_utc, end.isoformat(), spec)
        identity = (s.source, s.area, s.field, s.native_minutes)
        require(identity in approved_sources, "Unreviewed source, field, area or frequency")
        role, hashes = approved_sources[identity]
        require(role in {"observation", "forecast", "derived"} and checksum(v.source_sha256)
                and v.source_sha256 in hashes, "Unapproved input or fingerprint")
        require(v.imputed is False and type(v.value) in (float, int) and isfinite(v.value),
                "Imputed or invalid data")
        require(type(v.revision) is int and v.revision > 0 and (s, v.revision) not in by_key,
                "Duplicate or invalid revision")
        published, revised, received, available = map(
            stamp, (v.published_utc, v.revised_utc, v.received_utc, v.available_utc))
        require(published <= revised <= received <= available <= cutoff, "Late or inconsistent clocks")
        if role == "forecast":
            require(v.issue_utc is not None and stamp(v.issue_utc) <= published, "Unverified forecast issue")
        if role == "observation" and s.field != "day_ahead_price":
            require(end <= published, "Observation before physical delivery")
        require((role == "derived") == bool(v.parents) and len(set(v.parents)) == len(v.parents),
                "Missing or unexpected lineage")
        by_key[s, v.revision] = v
        by_sample.setdefault(s, []).append(v)
    selected = {}
    for s, group in by_sample.items():
        group.sort(key=lambda v: v.revision)
        for previous, current in zip(group, group[1:]):
            require(stamp(previous.published_utc) == stamp(current.published_utc)
                    and stamp(previous.revised_utc) < stamp(current.revised_utc)
                    and stamp(previous.available_utc) < stamp(current.available_utc),
                    "Conflicting revision order")
        selected[s] = group[-1]
    require(set(expected) <= set(selected), "Missing expected observation")
    checked, pending = set(), set()

    def verify_node(key):
        require(key in by_key and key not in pending, "Missing or cyclic lineage")
        if key in checked:
            return
        pending.add(key)
        child = by_key[key]
        for parent in child.parents:
            verify_node(parent)
            require(stamp(by_key[parent].available_utc) <= stamp(child.revised_utc),
                    "Derived feature predates a dependency")
        pending.remove(key)
        checked.add(key)

    for s in expected:
        for v in by_sample[s]:
            verify_node((s, v.revision))
    require(checked == set(by_key), "Unused or undeclared input")
    return {s: selected[s] for s in expected}


def verify_outcomes(expected, actual, *, authorized_hashes, outcome_deadline_utc):
    """Observed development outcomes only. Missing and duplicate labels fail the whole check."""
    spec = design()
    deadline = stamp(outcome_deadline_utc)
    require(expected and len(set(expected)) == len(expected), "Invalid expected outcomes")
    rows = {}
    for row in actual:
        s = row.sample
        require(s in authorized_hashes and checksum(row.source_sha256)
                and authorized_hashes[s] == row.source_sha256, "Unverified outcome version")
        require(s not in rows and row.imputed is False and not row.parents and row.issue_utc is None
                and type(row.value) in (float, int) and isfinite(row.value), "Invalid or duplicate outcome")
        require(type(s.native_minutes) is int and s.native_minutes in (15, 30, 60), "Invalid frequency")
        start = stamp(s.start_utc)
        require(not start.second and not start.microsecond and start.minute % s.native_minutes == 0,
                "Misaligned outcome")
        require(type(row.revision) is int and row.revision > 0, "Invalid revision")
        published, revised, received, available = map(
            stamp, (row.published_utc, row.revised_utc, row.received_utc, row.available_utc))
        require(published <= revised <= received <= available <= deadline, "Late outcome or inconsistent clocks")
        stop = start+timedelta(minutes=s.native_minutes)
        require(stop <= deadline and (s.field == "day_ahead_price" or stop <= published), "Premature outcome")
        development_window(s.start_utc, stop.isoformat(), spec)
        rows[s] = row.value
    require(set(rows) == set(expected), "Outcome coverage mismatch")
    return [rows[s] for s in expected]


def paired_uncertainty(weekly_losses, *, independent_blocks):
    """Rehearse the locked paired method. Each row is one matched whole-week loss pair.

    Real trial data must remain outside G01. This numerical routine accepts no paths and
    has no release authority. It is exercised with synthetic losses only.
    """
    rule = design()["inference"]
    require(set(weekly_losses) == set(SEASONS), "Require all four seasonal strata")
    combined = []
    for season in SEASONS:
        losses = np.asarray(weekly_losses[season], dtype=float)
        if len(losses) < rule["minimum_blocks_per_season_per_panel"] or independent_blocks is not True:
            return {"status": "inconclusive", "reason": "insufficient independent blocks"}
        require(losses.shape == (len(losses), 2) and np.isfinite(losses).all()
                and (losses >= 0).all(), "Expected finite paired nonnegative weekly losses")
        combined.append(losses)
    control, candidate = np.mean([v.mean(axis=0) for v in combined], axis=0)
    absolute = float(control-candidate)
    if control <= rule["near_zero"]:
        return dict(status="inconclusive", reason="near-zero control", absolute_improvement=absolute)
    rng = np.random.default_rng(rule["seed"])
    # One index selects both competitors, preserving all cross-zone dependence inside a week.
    draw = np.zeros((rule["replicates"], 2))
    for block in combined:
        indexes = rng.integers(len(block), size=(len(draw), len(block)))
        draw += block[indexes].mean(axis=1)/len(SEASONS)
    if (draw[:, 0] <= rule["near_zero"]).any():
        return dict(status="inconclusive", reason="near-zero resampled control", absolute_improvement=absolute)
    reductions = (draw[:, 0]-draw[:, 1])/draw[:, 0]
    alpha = (1-rule["confidence"])/2
    bounds = np.quantile(reductions, [alpha, 1-alpha], method="linear")
    return dict(status="estimated", absolute_improvement=absolute, relative_improvement=float(absolute/control),
                interval=bounds.tolist(), positive_lower_bound=bool(bounds[0] > 0))
