"""Join the pinned historical G02 comparisons on exact clocks, products, roles and source hashes."""

import argparse
from math import isfinite
from pathlib import Path
import platform

import numpy as np
import pandas as pd
import scipy

from euroenergy.routing_inventory import verified
from euroenergy.validation_archive import write
from scripts.formation_balance import TOL, reconcile
from scripts.formation_calendar import scope
from scripts.formation_clearing import clear, compare
from scripts.formation_development import diagnostics, signature
from scripts.formation_inputs import BASE, WEEKS, load
from scripts.formation_native import ROLES, SAMPLES, summarize, validate_clock
from scripts.formation_native_replay import NAMES
from scripts.formation_panel import capture
from scripts.formation_plan import digest
from scripts.formation_reproduction import CHOICE, FROZEN, historical_inputs, nomination, verify_trees
from scripts.formation_selection import NATIONAL, read
from scripts.price_formation_diagnostics import describe
from scripts.register_validation import design
from scripts.validation_controls import development_window
from scripts.verify_foundation import BENCH, require


NATIVE = "657353c6f0f71170234e0dfaafa8c4510f309582e60ebdd38d1913d744324772"
SHORTAGE = "200777f418b90d814df203a91f562d5f673d35f1d95e67b045461f43f497521a"
DETAILS = "156eea2dc9e1231583384a2d6ecc7d7f2a5e1af1eef1aa01bda92e6949590832"
EVENTS = "9efa58d26fb6a8b8b036cd3baa0b2c2465f67129d7478572e50ea12198b28695"
PROFILES = ("Solar", "Wind onshore", "Wind offshore")


def check_products(summary, market):
    evidence = summary["price_panel"]["zones"]
    for zone, eic in market["price_eic"].items():
        row = evidence[zone]
        sequence = "1" if zone in ("DE-LU", "AT") else "unnumbered"
        require(row["eic"] == eic and row["sequence"] == sequence and row["native_minutes"] == 15,
                "Unmatched EIC, auction sequence or cadence")


def price_slices(actual, models, profiles, flagged, market):
    """One common reference frame and profile set. No region-specific dropping or filling."""
    zones, pairs = list(market["price_eic"]), market["domestic_spreads"]
    clock = actual.index
    validate_clock(clock)
    development_window(clock[0].isoformat(), (clock[0]+pd.Timedelta(days=7)).isoformat(), design())
    require(set(models) == set(ROLES) and set(profiles) == set(PROFILES), "Missing model or capture profile")
    require(flagged.index.equals(clock) and flagged.dtype == bool, "Invalid common diagnostic union")
    for frame in (actual, *models.values(), *profiles.values()):
        require(frame.index.equals(clock) and list(frame.columns) == zones and frame.columns.is_unique
                and np.isfinite(frame.to_numpy()).all(), "Mismatched or missing price or capture cells")
    require(all((p.to_numpy() >= 0).all() for p in profiles.values()), "Negative capture weights")
    groups = {}
    for key, keep in zip(SAMPLES, (np.ones(len(clock), bool), ~flagged.to_numpy(), flagged.to_numpy()), strict=True):
        truth = actual.to_numpy()[keep]
        weights = {k: v.to_numpy()[keep] for k, v in profiles.items()}
        group = {}
        for role, frame in models.items():
            prices = frame.to_numpy()[keep]
            group[role] = (dict(**describe(zones, pairs, truth, prices),
                                capture_eur_per_mwh=capture(zones, weights, truth, prices))
                           if len(truth) else None)
        groups[key] = dict(quarters=len(truth), models=group)
    return groups


def physical(replay, certificate, seconds, expected):
    require(type(seconds) in (float, int) and isfinite(seconds) and seconds > 0, "Invalid frozen runtime")
    audit = reconcile(replay, check_control=False)
    require(audit == expected, "Unmatched dispatch reconciliation")
    by_time = {}
    for event in certificate:
        t = pd.Timestamp(event["utc"])
        require(t in replay.clock and t not in by_time and 0 <= event["minimum_mw"] <= event["recorded_mw"]+TOL,
                "Mismatched or duplicate shortage certificate")
        by_time[t] = event["minimum_mw"]
    total = replay.values["unserved_mw"]+replay.values["unmodelled_generation_mw"]
    gap = total.sum(axis=1)-np.array([by_time.get(t, 0.) for t in replay.clock])
    require(np.min(gap) >= -TOL, "Shortfall below independently certified minimum")
    unexplained = [t.isoformat() for t in replay.clock[gap > TOL]]
    return dict(solve_seconds=seconds, total=audit["total"], by_area=audit["by_area"],
                unexplained_mwh=float(gap[gap > TOL].sum()/4), unexplained_utc=unexplained,
                max_abs_balance_mw=max(x["max_abs_balance_mw"] for x in audit["by_area"].values()))


def rebuild(week, record, cases, native, certificates, base):
    require(week in WEEKS, "Unregistered development dates")
    market = scope()
    joint = load(week, "joint", base)
    national = load(week, NATIONAL, base)
    candidate, meta = historical_inputs(joint, base)
    ref = record["windows"][week]
    require(ref["comparison_sha256"] == joint.fingerprint == national.fingerprint == native["comparison_sha256"]
            and ref["selected_input_sha256"] == meta["aggregate_input_sha256"]
            and joint.clock.equals(national.clock) and np.array_equal(national.actual, joint.actual)
            and np.array_equal(joint.clean, national.clean)
            and ref["excluded_quarters"] == int((~joint.clean).sum()) == native["diagnostic_quarters"],
            "Mismatched controls, timestamps, labels or union")
    zones = list(market["price_eic"])
    panel = joint.comparison["dispatch_panel"]
    require(joint.comparison["observed_zones"] == zones and joint.comparison["domestic_spreads"] ==
            market["domestic_spreads"] and panel["commercial_corridors"] == market["commercial_corridors"]
            and panel["excluded_country_fuels"] == native["outside_historical_panel"], "Different geography or scope")
    for ref_case in (national, joint):
        check_products(ref_case.summary, market)
    indexes = joint.areas.get_indexer(zones)
    require((indexes >= 0).all(), "Missing capture profile area")

    def frame(matrix):
        return pd.DataFrame(matrix, index=joint.clock, columns=zones)

    profiles = {fuel: frame(joint.aggregate("available_mw", [fuel])[:, indexes]) for fuel in PROFILES}
    predicted, balance, inputs = {}, {}, {}
    for role, obj in (("joint", joint), ("national", national), ("candidate", candidate)):
        previous = cases[NAMES[role]]
        inputs[role] = signature(obj)
        require(inputs[role] == previous["input_sha256"], "Changed model inputs")
        solved, _ = clear(obj)
        if role != "candidate":
            compare(obj, solved)
        else:
            require(all(np.array_equal(obj.values[k], joint.values[k]) for k in (
                "available_mw", "demand_mw", "lower_mw", "upper_mw")) and obj.areas.equals(joint.areas)
                and obj.links.equals(joint.links) and obj.offers.equals(joint.offers), "Candidate geometry differs")
        require(not (diagnostics(solved) & joint.clean).any(), "Unmatched diagnostic clock")
        predicted[role] = frame(solved.simulated)
        proof = certificates[NATIONAL if role == "national" else "joint"]
        balance[role] = physical(solved, proof, previous["seconds"], previous["dispatch"])
    flags = pd.Series(~joint.clean, index=joint.clock)
    views = price_slices(frame(joint.actual), predicted, profiles, flags, market)
    for sample, view in views.items():
        for product in ("generation", "free_exchange"):
            view[product] = summarize(native[product], sample)
        require(view["free_exchange"]["paired"] == 27*view["quarters"], "Missing exchange observations")
        if sample == "flagged":
            continue
        key = "all" if sample == "all" else "common_without_diagnostics"
        for role, summary in view["models"].items():
            old = cases[NAMES[role]][key]
            require(summary == {k: old[k] for k in summary}, "Mismatch with frozen prices, tails or capture")
    return dict(start_utc=joint.clock[0].isoformat(), comparison_sha256=joint.fingerprint,
                input_sha256=inputs, diagnostic_utc=[t.isoformat() for t in joint.clock[flags]],
                physical=balance, samples=views, excluded_country_fuels=panel["excluded_country_fuels"])


def assemble(folder, base):
    record = nomination()
    trees = verify_trees(record)
    _, cases, run = read(folder/"development-02", folder/"panel-01.json")
    require(record["source"] == run, "Different frozen run")
    native = verified(BENCH/"formation-native-v1.json", NATIVE)
    shortage = verified(BENCH/"formation-shortage-v1.json", SHORTAGE)
    labels = verified(folder/"native-02/details.json", DETAILS)
    events = verified(folder/"shortage-02/events.json", EVENTS)
    require(digest(labels) == native["detail_sha256"] and digest(events) == shortage["events_sha256"]
            and native["nomination_sha256"] == FROZEN and set(labels) == set(events) == set(WEEKS),
            "Wrong historical evidence")
    weeks = {}
    for week in WEEKS:
        weeks[week] = rebuild(week, record, cases[week], labels[week], events[week], base)
        print(week, "three cases matched", flush=True)
    require(verify_trees(record) == trees, "Frozen code changed")
    return dict(schema_version=1, use="development_rehearsal_only", trial_access=False,
                nomination_sha256=FROZEN, candidate=CHOICE, design_sha256=record["design_sha256"],
                native_sha256=NATIVE, shortage_sha256=SHORTAGE, calibration=scope()["calibration_by_model"],
                environment=dict(python=platform.python_version(), numpy=np.__version__, pandas=pd.__version__,
                                 scipy=scipy.__version__), weeks=weeks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=BASE)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    require(not args.output.exists(), "Use a fresh output file")
    result = assemble(args.folder, args.base)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    write(args.output, result)
    print(digest(result))
