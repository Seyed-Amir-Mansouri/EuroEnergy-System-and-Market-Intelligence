"""Score only G02 v2 historical replays. Preserve joint weights and paired native intervals."""

from dataclasses import replace
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from scripts.formation_balance import TOL, belt_errors, belt_frame, reconcile, tails
from scripts.formation_calendar import scope
from scripts.formation_clearing import clear, compare
from scripts.formation_development import diagnostics
from scripts.formation_inputs import BASE, WEEKS
from scripts.formation_matched import check_products, price_slices
from scripts.formation_native import SAMPLES, native_errors, summarize, validate_clock
from scripts.formation_native_labels import recover
from scripts.formation_panel import aggregate_dispatch, score
from scripts.formation_scorecard import weekly_loss
from scripts.formation_shortage import incidence, minimum, schedule_bounds
from scripts.verify_foundation import require


def dynamics(block, dispatch):
    """Use one change per pair of consecutive valid native readings within a single week."""
    labels = block.labels
    validate_clock(dispatch.index)
    require(block.minutes in (15, 30, 60), "Invalid cadence")
    n = block.minutes//15
    require(labels.index.equals(dispatch.index[::n]) and block.missing_starts.index.equals(labels.index)
            and block.missing_starts.columns.equals(labels.columns), "Different native clock")
    actual = labels.to_numpy(float)
    native = dispatch.loc[:, labels.columns].to_numpy().reshape(len(labels), n, -1).mean(axis=1)
    require(np.isfinite(native).all() and not np.isinf(actual).any(), "Nonfinite MW")
    valid = ~block.missing_starts.to_numpy() & np.isfinite(actual) & (actual >= 0)
    pairs = valid[:-1] & valid[1:]
    delta = (np.diff(native, axis=0)-np.diff(actual, axis=0))[pairs]
    observed = ((actual[:-1] == 0) & (actual[1:] > 0))[pairs]
    predicted = ((native[:-1] <= TOL) & (native[1:] > TOL))[pairs]
    return dict(possible=int(pairs.size), paired=int(pairs.sum()), absolute_change_error_mw=float(abs(delta).sum()),
                signed_change_error_mw=float(delta.sum()), observed_starts=int(observed.sum()),
                modeled_starts=int(predicted.sum()), hits=int((observed & predicted).sum()),
                misses=int((observed & ~predicted).sum()), false_alarms=int((predicted & ~observed).sum()))


def bounds(replay):
    """Certify unavoidable deficit with mandatory schedules and with optional forward delivery."""
    matrix = incidence(replay.areas, replay.links)
    values = replay.values
    fixed = replay.links.fixed_trade.to_numpy()
    net = values["demand_mw"]-replay.aggregate("available_mw")
    mandatory, optional, gaps = [], [], []
    for i, row in enumerate(net):
        low, high = values["lower_mw"][i], values["upper_mw"][i]
        required, gap, _ = minimum(row, matrix, low, high)
        relaxed, other_gap, _ = minimum(row, matrix, *schedule_bounds(low, high, fixed))
        require(relaxed <= required+TOL, "Optional schedules increase minimum deficit")
        mandatory.append(required)
        optional.append(relaxed)
        gaps.append(max(gap, other_gap))
    return dict(minimum_mw=mandatory, optional_minimum_mw=optional, maximum_certificate_gap_mw=max(gaps))


def same_geometry(a, b):
    return (a.areas.equals(b.areas) and a.links.equals(b.links) and a.clock.equals(b.clock)
            and all(np.array_equal(a.values[k], b.values[k]) for k in ("lower_mw", "upper_mw", "demand_mw"))
            and np.allclose(a.aggregate("available_mw"), b.aggregate("available_mw"), rtol=0, atol=1e-8))


def shortage_audit(replay, proof, seconds):
    audit = reconcile(replay, check_control=False)
    mandatory = np.asarray(proof["minimum_mw"])
    optional = np.asarray(proof["optional_minimum_mw"])
    served_gap = (replay.values["unserved_mw"]+replay.values["unmodelled_generation_mw"]).sum(axis=1)
    require(mandatory.shape == optional.shape == served_gap.shape and
            np.all(mandatory+TOL >= optional) and np.all(served_gap >= mandatory-TOL)
            and np.all(optional >= 0) and proof["maximum_certificate_gap_mw"] <= TOL,
            "Unverified shortfall certificate")
    excess = served_gap-mandatory
    unexplained = excess > TOL
    return dict(**audit, solve_seconds=seconds,
                max_abs_balance_mw=max(v["max_abs_balance_mw"] for v in audit["by_area"].values()),
                unexplained_mwh=float(excess[unexplained].sum()/4),
                unexplained_utc=[t.isoformat() for t in replay.clock[unexplained]],
                certified_minimum_mwh=float(mandatory.sum()/4), optional_minimum_mwh=float(optional.sum()/4),
                fixed_schedule_relief_mwh=float((mandatory-optional).sum()/4),
                maximum_certificate_gap_mw=proof["maximum_certificate_gap_mw"])


def tail_audit(replay):
    detail = tails(replay)
    # No individual bid or implied commodity quote enters the public scorecard.
    detail.pop("above_160_offers")
    negative_capacity = np.zeros((len(replay.areas), len(replay.clock)))
    v = replay.values
    np.add.at(negative_capacity, replay.areas.get_indexer(replay.offers.area),
              np.where(v["price"] < 0, v["available_mw"], 0).T)
    columns = replay.areas.get_indexer(replay.comparison["observed_zones"])
    require((columns >= 0).all(), "Expected distinct joint price areas")
    available = negative_capacity.T[:, columns]
    missed = (replay.actual < 0) & (replay.simulated >= 0)
    local_need = replay.aggregate("generation_mw")[:, columns] > available+TOL
    ceiling = np.max(np.where(v["available_mw"] > 0, v["price"], -np.inf), axis=1)
    high_miss = (replay.actual > 160) & (replay.simulated <= 160)
    detail.update(negative_misses=int(missed.sum()),
                  negative_misses_exceeding_local_negative_mw=int((missed & local_need).sum()),
                  high_misses=int(high_miss.sum()),
                  high_misses_without_offer_over_160=int((high_miss & (ceiling[:, None] <= 160)).sum()))
    return detail


def paired(labels, models, key, flags, generation):
    chosen = dict(national=models["national"], joint=models["joint"], candidate=models[key])
    blocks = native_errors(labels, chosen, flags, generation=generation)
    return {sample: summarize(blocks, sample) for sample in SAMPLES}


def evaluate(key, models, obs, original):
    require(key in WEEKS and all(r.week == key for r in models.values()), "Unregistered development inputs")
    start = perf_counter()
    market = scope()
    joint = models["joint"]
    zones = list(market["price_eic"])
    for name in ("joint", "national"):
        ref = models[name]
        check_products(ref.summary, market)
        require(ref.comparison["observed_zones"] == zones and
                ref.comparison["domestic_spreads"] == market["domestic_spreads"] and
                ref.comparison["dispatch_panel"]["commercial_corridors"] == market["commercial_corridors"],
                "Unexpected market products")
    generation, transfer, pairs = recover(joint, obs, Path("data"), BASE)
    geometry, solutions, audits, differences = {}, {}, {}, {}
    labels = pd.DataFrame(joint.actual, index=joint.clock, columns=zones)
    profiles = {fuel: pd.DataFrame(values, index=joint.clock, columns=zones) for fuel, values in obs.profiles.items()}
    predictions, dispatch, trades = {}, {}, {}
    controls = {"national": "national-eur", "joint": "joint", "gas": "gas_single", "reservoir": "water_median"}
    for name, inputs in models.items():
        solved, elapsed = clear(inputs)
        if name in ("national", "joint"):
            compare(inputs, solved)
        solved = replace(solved, actual=joint.actual)
        if name in controls:
            old = original[key][controls[name]]
            require(score(solved, obs, np.ones(672, bool)) == old["all"], f"Different {name} full comparison")
        source = next((role for role in geometry if same_geometry(inputs, models[role])), None)
        if source is None:
            source = name
            geometry[name] = bounds(solved)
        audits[name] = shortage_audit(solved, geometry[source], elapsed)
        audits[name]["geometry"] = source
        solutions[name] = solved
        predictions[name] = pd.DataFrame(solved.simulated, index=joint.clock, columns=zones)
        power, flow = aggregate_dispatch(solved, obs)
        dispatch[name] = pd.DataFrame(power, index=joint.clock, columns=obs.generation.columns).loc[:, pairs]
        trades[name] = pd.DataFrame(flow, index=joint.clock, columns=obs.trade.columns)
        differences[name] = {str(b.minutes): dynamics(b, dispatch[name]) for b in generation}
        print(key, name, round(elapsed, 2), "solver seconds", flush=True)

    # Every contrast shares one diagnostic union. No case can drop its own worst quarters.
    flags = pd.Series(~joint.clean | np.logical_or.reduce([diagnostics(v) for v in solutions.values()]),
                      index=joint.clock)
    require((~flags).any(), "No common unflagged sample")
    cases, belt, events = {}, {}, {}
    for name, solved in solutions.items():
        if name != "national":
            belt[name] = belt_errors(belt_frame(solutions["national"], solved))
            events[name] = tail_audit(solved)
        if name in ("national", "joint"):
            continue
        selected = dict(national=predictions["national"], joint=predictions["joint"], candidate=predictions[name])
        slices = price_slices(labels, selected, profiles, flags, market)
        gen = paired(generation, dispatch, name, flags, True)
        trade = paired(transfer, trades, name, flags, False)
        for sample, view in slices.items():
            view.update(generation=gen[sample], free_exchange=trade[sample])
        physical = dict(national=audits["national"], joint=audits["joint"], candidate=audits[name])
        weekly_loss(dict(samples=slices, physical=physical, start_utc=joint.clock[0].isoformat()), market)
        cases[name] = slices
    return dict(week=key, start_utc=joint.clock[0].isoformat(), comparison_sha256=joint.fingerprint,
                quarters=len(joint.clock), excluded_utc=[t.isoformat() for t in joint.clock[flags]],
                cases=cases, physical=audits, geometry=geometry, belt=belt, events=events, dynamics=differences,
                outside_generation_panel=joint.comparison["dispatch_panel"]["excluded_country_fuels"],
                evaluation_seconds=perf_counter()-start)
