"""Verify duplicate March runs and test whether a reported optimum is feasible under both offer sets."""

import argparse
import json
from pathlib import Path

import numpy as np

from euroenergy.clearing import UNMODELLED_BALANCE_COST, VALUE_OF_LOST_LOAD
from euroenergy.french_nuclear_replay import audit
from euroenergy.italian_generation_replay import ROOT, observations, variants
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE, inputs
from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256
from euroenergy.swiss_restart_replay import read_tables
from euroenergy.zonal_outage_replay import (
    BASE, BASE_PIN, LIMITS_PIN, PLAN, actuals, adjust, corrections, read_profiles,
)


def cost(solution, price):
    """No conversion or directed transmission charges are present in this historical LP."""
    totals = solution["balance"].groupby("utc_start")[
        ["unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw"]].sum()
    penalty = totals.unserved_mw*VALUE_OF_LOST_LOAD + UNMODELLED_BALANCE_COST*(
        totals.unmodelled_generation_mw+totals.unmodelled_absorption_mw)
    result = (solution["dispatch"]@price + penalty)/4
    if not result.index.equals(CLOCK) or not np.isfinite(result).all():
        raise ValueError("Incomplete market objective")
    return result


def compare(first, second, base, candidate, measured, offers):
    """Only feasibility of the two observed endpoints is certified. Other optima may exist."""
    if any(not base[i].equals(candidate[i]) for i in (0, 1, 3, 4, 5)):
        raise ValueError("Price, load or network differs between cases")
    a, b = first["dispatch"], second["dispatch"]
    objective = cost(second, base[1].price)-cost(first, base[1].price)
    changed = (a[offers]-b[offers]).abs().max(axis=1).gt(1e-5)
    same_cost = objective.abs().le(1e-4)
    old_valid = (a-candidate[2]).max(axis=1).le(1e-5)
    new_valid = (b-base[2]).max(axis=1).le(1e-5)
    shared = changed & same_cost & (old_valid | new_valid)
    actual = measured.loc[CLOCK, offers]
    errors = (b[offers]-actual).abs()-(a[offers]-actual).abs()
    if not errors.index.equals(CLOCK) or not np.isfinite(errors).all().all():
        raise ValueError("Incomplete dispatch comparison")
    return {"changed_quarters": int(changed.sum()), "equal_cost_changes": int((changed & same_cost).sum()),
            "control_also_optimal": int((changed & same_cost & old_valid).sum()),
            "candidate_also_optimal": int((changed & same_cost & new_valid).sum()),
            "shared_optimum_demonstrated": int(shared.sum()),
            "both_dispatches_feasible_and_equal_cost": int((shared & old_valid & new_valid).sum()),
            "objective_difference_eur": float(objective.sum()),
            "dispatch_mae_change_mw": float(errors.to_numpy().mean()),
            "shared_optimum_contribution_mw": float(errors.loc[shared].to_numpy().sum()/errors.size)}


def verify(first, second, folder, output, data=Path("data"), reference=REFERENCE):
    if first.resolve() == second.resolve() or output.exists():
        raise ValueError("Require two distinct outage market runs and a new verification path")
    reports = [json.loads((root/"scores.json").read_bytes()) for root in (first, second)]
    times = {key: [r["cases"][key].pop("solve_seconds") for r in reports] for key in PLAN}
    primary, repeat = reports
    if (primary != repeat or tuple(primary["cases"]) != tuple(PLAN) or primary["forecast_eligible"] is not False
            or primary["reference_sha256"] != BASE_PIN or primary["restriction_sha256"] != LIMITS_PIN
            or any(t <= 0 or not np.isfinite(t) for pair in times.values() for t in pair)):
        raise ValueError("Different market report or invalid timing")
    evidence = verified(BASE, BASE_PIN)
    if _sha256(reference/"comparison.json") != evidence["march_comparison_sha256"]:
        raise ValueError("European market changed")
    generation, load = observations(ROOT)
    markets = variants(inputs(reference), generation, load)
    measured, _ = actuals(reference, data, generation)
    changes, records = corrections(read_profiles(folder), measured, markets["zonal_peak"])
    if primary["corrections"] != records:
        raise ValueError("Different inferred ceilings")
    solutions, models = {}, {}
    for key, (base, regions) in PLAN.items():
        entry = primary["cases"][key]
        solutions[key] = read_tables(first/key, entry["files"])
        read_tables(second/key, entry["files"])
        models[key] = adjust(markets[base], regions, changes, markets["zonal_peak"][2])
        audit(solutions[key], models[key], models[key][2])
    diagnostics = {}
    for key, (base, regions) in PLAN.items():
        if not regions:
            continue
        diagnostics[key] = {}
        for region in regions:
            details = compare(solutions[base], solutions[key], models[base], models[key], measured, sorted(changes[region]))
            before, after = [primary["cases"][s]["affected_offers"][region]["dispatch"]["mae_mw"]
                             for s in (base, key)]
            if abs(after-before-details["dispatch_mae_change_mw"]) > 1e-6:
                raise ValueError("Different paired dispatch scores")
            diagnostics[key][region] = details
    primary.update(solve_seconds=times, matched_files=len(PLAN)*3, overlap=diagnostics)
    with output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(primary, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first", type=Path, required=True)
    parser.add_argument("--second", type=Path, required=True)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    verify(**vars(parser.parse_args()))
