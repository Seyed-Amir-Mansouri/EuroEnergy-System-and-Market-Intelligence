"""Recheck G02 dispatch on native observations for the known controls and frozen nominee only."""

import argparse
from dataclasses import replace
from pathlib import Path
from statistics import mean

import numpy as np
import pandas as pd

from euroenergy.validation_archive import write
from scripts.formation_clearing import clear, compare
from scripts.formation_development import diagnostics, signature
from scripts.formation_inputs import BASE, WEEKS, load
from scripts.formation_native import ROLES, SAMPLES, native_errors, summarize
from scripts.formation_native_labels import recover
from scripts.formation_panel import aggregate_dispatch, measurements, score
from scripts.formation_plan import digest
from scripts.formation_reproduction import CHOICE, FROZEN, historical_inputs, nomination, verify_trees
from scripts.formation_selection import EXCHANGE, NATIONAL, NONPROXY, SEASONS, read
from scripts.verify_foundation import require


NAMES = dict(joint="joint", national=NATIONAL, candidate=CHOICE)
COUNTS = ("expected", "paired", "missing_timestamps", "null_values", "negative_net")


def rebuild(week, record, original, root, base):
    joint = load(week, "joint", base)
    national = load(week, NATIONAL, base)
    candidate, lineage = historical_inputs(joint, base)
    ref = record["windows"][week]
    require(ref["comparison_sha256"] == joint.fingerprint == national.fingerprint
            and lineage["aggregate_input_sha256"] == ref["selected_input_sha256"]
            and np.array_equal(national.actual, joint.actual) and np.array_equal(national.clean, joint.clean)
            and ref["excluded_quarters"] == int((~joint.clean).sum()), "Unmatched week")
    obs = measurements(joint, root, base)
    generation, transfer, pairs = recover(joint, obs, root, base)
    flagged = pd.Series(~joint.clean, index=joint.clock)
    models, trades = {}, {}
    for role, inputs in (("joint", joint), ("national", national), ("candidate", candidate)):
        previous = original[NAMES[role]]
        require(signature(inputs) == previous["input_sha256"], "Unexpected clearing inputs")
        solved, _ = clear(inputs)
        if role == "candidate":
            solved = replace(solved, actual=joint.actual)
        else:
            compare(inputs, solved)
        require(not (diagnostics(solved) & joint.clean).any(), "Diagnostic outside frozen union")
        for label, keep in (("all", np.ones_like(joint.clean)), ("common_without_diagnostics", joint.clean)):
            require(score(solved, obs, keep) == previous[label], "Changed historical quarter score")
        generated, exchanged = aggregate_dispatch(solved, obs)
        models[role] = pd.DataFrame(generated, index=joint.clock, columns=obs.generation.columns).loc[:, pairs]
        trades[role] = pd.DataFrame(exchanged, index=joint.clock, columns=obs.trade.columns)
    native = native_errors(generation, models, flagged, generation=True)
    links = native_errors(transfer, trades, flagged, generation=False)
    counts = original["joint"]["all"][NONPROXY]
    for key, old in (("paired", "count"), ("expected", "expected")):
        expanded = sum(b["samples"]["all"][key]*(int(n)//15) for n, b in native.items())
        require(expanded == counts[old], "Different generation denominator")
    for sample, key in (("all", "all"), ("clean", "common_without_diagnostics")):
        trade = summarize(links, sample)
        for role, name in NAMES.items():
            previous = original[name][key][EXCHANGE]
            require(trade["paired"] == previous["count"] and trade["complete"]
                    and all(abs(v-previous[k]) < 1e-8 for k, v in trade["losses"][role].items()),
                    "Different free exchange sample")
    excluded = joint.comparison["dispatch_panel"]["excluded_country_fuels"]
    return dict(generation=native, free_exchange=links, outside_historical_panel=excluded,
                comparison_sha256=joint.fingerprint, diagnostic_quarters=int(flagged.sum()))


def combine(rows):
    """Report one mean per week. An empty weekly sample cannot disappear from a mean."""
    totals = {key: sum(r[key] for r in rows) for key in COUNTS}
    losses = None
    if all(r["paired"] for r in rows):
        losses = {role: {k: mean(r["losses"][role][k] for r in rows) for k in ("mae_mw", "bias_mw")}
                  for role in ROLES}
    return dict(**totals, weekly_mean=losses)


def report(weeks, selection):
    def group(keys):
        return {product: {s: combine([summarize(weeks[w][product], s) for w in keys]) for s in SAMPLES}
                for product in ("generation", "free_exchange")}

    primary = group(selection)
    by_minutes = {}
    for minutes in ("15", "30", "60"):
        blocks = [{minutes: weeks[w]["generation"][minutes]} for w in selection]
        by_minutes[minutes] = combine([summarize(b, "all") for b in blocks])
    details = {}
    for w, row in weeks.items():
        gen = row["generation"]
        details[w] = dict(series_per_cadence={m: b["series"] for m, b in gen.items()},
                          excluded_pairs=row["outside_historical_panel"],
                          diagnostic_quarters=row["diagnostic_quarters"],
                          nonproxy_generation={s: summarize(gen, s) for s in SAMPLES})
    return dict(schema_version=1, use="historical_native_frequency_sensitivity", nomination_sha256=FROZEN,
                candidate=CHOICE, trial_eligible=False, qualified_regions=[], production="retain_incumbent",
                selection_unchanged=True, detail_sha256=digest(weeks),
                regression=primary, regression_by_minutes=by_minutes, weeks=details,
                seasonal={s: group(names) if names else None for s, names in SEASONS.items()},
                separate_march=group(["march"]))


def run(root, base, folder, panel):
    record = nomination()
    trees = verify_trees(record)
    plan, cases, audit = read(folder, panel)
    require(audit == record["source"] and set(plan["weeks"]) == set(WEEKS)-{"march"}, "Wrong development run")
    weeks = {}
    for week in WEEKS:
        weeks[week] = rebuild(week, record, cases[week], root, base)
        print(week, summarize(weeks[week]["generation"], "all")["paired"], "native generation pairs", flush=True)
    require(verify_trees(record) == trees, "Changed source during reconstruction")
    return weeks, report(weeks, plan["weeks"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--base", type=Path, default=BASE)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--panel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    require(not args.output.exists(), "Use a fresh output directory")
    details, result = run(args.root, args.base, args.folder, args.panel)
    args.output.mkdir(parents=True)
    write(args.output/"details.json", details)
    write(args.output/"report.json", result)
    print(result["regression"]["generation"]["all"])
