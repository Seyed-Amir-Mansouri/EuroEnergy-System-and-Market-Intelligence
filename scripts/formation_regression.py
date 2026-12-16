"""Build local aggregate G02 regression evidence from the exact pinned development reconstruction."""

import argparse
from math import isclose
from pathlib import Path

from euroenergy.routing_inventory import verified
from euroenergy.validation_archive import write
from scripts.formation_calendar import scope
from scripts.formation_development import file_digest
from scripts.formation_inputs import WEEKS
from scripts.formation_matched import NATIVE, SHORTAGE
from scripts.formation_native import ROLES, SAMPLES
from scripts.formation_native_replay import NAMES
from scripts.formation_plan import digest
from scripts.formation_reproduction import CHOICE, FROZEN, nomination
from scripts.formation_scorecard import TAILS, numerical_review, summarize_group
from scripts.formation_selection import SEASONS
from scripts.register_validation import design
from scripts.verify_foundation import BENCH, require


MATCHED = "52cbad4fe4375887e6a540a792ad3935ff97ca10d9cf81170195859a90988345"


def equal(a, b):
    return isclose(a, b, rel_tol=0, abs_tol=1e-8)


def compare_frozen(summary, frozen):
    """The historical mean on the old grid is retained separately from the native calculation."""
    primary = summary["samples"]["all"]
    native = verified(BENCH/"formation-native-v1.json", NATIVE)["regression"]
    for role, name in NAMES.items():
        current = primary["models"][role]
        old = frozen["summary"][name]
        require(all(equal(old[k], value) for k, value in {
            "price_mae": current["prices"]["mae"], "spread_mae": current["spreads"]["mae"],
            "price_bias": current["prices"]["bias"], "es_mae": current["by_zone"]["ES"]["mae"],
            "free_exchange_mae": primary["free_exchange"]["weekly_mean"][role]["mae_mw"],
            "solve_seconds": summary["physical"][role]["solve_seconds"],
            "clean_price_mae": summary["samples"]["clean"]["models"][role]["prices"]["mae"],
        }.items()), "Historical paired metrics changed")
        for tail in TAILS:
            require(all(current["prices"][tail][k] == v for k, v in old["tails"][tail].items()),
                    "Different tail counts")
    for product in ("generation", "free_exchange"):
        for sample in SAMPLES:
            require(summary["samples"][sample][product] == native[product][sample], "Different native comparison")


def flagged(summary, key):
    if any(v["flagged"] is None for v in summary[key].values()):
        return None
    return sorted(k for k, row in summary[key].items() if row["flagged"])


def extract(group, target):
    """Omit per-quarter details from the aggregate record kept with the code."""
    all_rows = group["samples"]["all"]
    models = {}
    for key in ROLES:
        model = all_rows["models"][key]
        models[key] = dict(prices=model["prices"], spreads=model["spreads"],
                           generation_mw=all_rows["generation"]["weekly_mean"][key],
                           exchange_mw=all_rows["free_exchange"]["weekly_mean"][key],
                           target_zone_mae=model["by_zone"][target]["mae"],
                           target_capture={k: v[target] for k, v in model["capture"].items()},
                           dk2_mae=model["by_zone"]["DK2"]["mae"],
                           dk1_minus_dk2=model["by_border"]["DK1--DK2"],
                           physical=group["physical"][key])
    diagnostics = {}
    for sample, rows in group["samples"].items():
        diagnostics[sample] = dict(quarters=rows["quarters"], weeks_with_observations=rows["weeks_with_observations"],
                                   price_mae={k: v["prices"]["mae"] for k, v in rows["models"].items()},
                                   spread_mae={k: v["spreads"]["mae"] for k, v in rows["models"].items()},
                                   pooled_price_mae={k: v["prices"]["pooled_mae"] for k, v in rows["models"].items()},
                                   pooled_spread_mae={k: v["spreads"]["pooled_mae"] for k, v in rows["models"].items()},
                                   flagged_zones=flagged(rows, "zone_change"),
                                   flagged_spreads=flagged(rows, "spread_change"))
    return dict(weeks=group["weeks"], models=models, samples=diagnostics,
                zones_above_threshold={z: all_rows["zone_change"][z] for z in flagged(all_rows, "zone_change")},
                spreads_above_threshold={z: all_rows["spread_change"][z] for z in flagged(all_rows, "spread_change")},
                coverage={k: {field: value for field, value in all_rows[k].items() if field != "weekly_mean"}
                          for k in ("generation", "free_exchange")})


def report(path):
    archive = verified(path, MATCHED)
    spec, frozen, market = design(), nomination(), scope()
    weeks = archive["weeks"]
    require(archive["nomination_sha256"] == FROZEN and archive["candidate"] == CHOICE
            and archive["design_sha256"] == frozen["design_sha256"] and archive["native_sha256"] == NATIVE
            and archive["shortage_sha256"] == SHORTAGE and not archive["trial_access"]
            and archive["use"] == "development_rehearsal_only" and set(weeks) == set(WEEKS), "Wrong evidence")
    keys = list(WEEKS[1:])
    require(sorted(k for blocks in SEASONS.values() for k in blocks) == sorted(keys),
            "Wrong historical season membership")
    five = [weeks[k] for k in keys]
    arithmetic = numerical_review(five, independent_blocks=False)
    require(arithmetic["status"] == "inconclusive", "No historical qualification")
    panels = dict(regression=keys, separate_march=["march"], **SEASONS)
    groups = {k: summarize_group([weeks[w] for w in names], spec, market) if names else None
              for k, names in panels.items()}
    compare_frozen(groups["regression"], frozen)
    target = spec["provisional_site_zone"]
    compact = {key: extract(row, target) if row else None for key, row in groups.items()}
    weekly_flags = {}
    for name in WEEKS:
        week = weeks[name]
        view = summarize_group([week], spec, market)["samples"]["all"]
        weekly_flags[name] = dict(start_utc=week["start_utc"], zones=flagged(view, "zone_change"),
                                  spreads=flagged(view, "spread_change"))
    require(compact["regression"]["samples"]["all"]["flagged_zones"] ==
            frozen["summary"][CHOICE]["flagged_above_five_percent"], "Wrong full-sample flags")
    files = ("matched", "scorecard", "regression", "criteria", "native", "native_replay", "shortage")
    versions = {name: file_digest(Path("scripts")/f"formation_{name}.py") for name in files}
    evidence = dict(schema_version=1, use="development_only", nomination_sha256=FROZEN,
                    design_sha256=frozen["design_sha256"], native_sha256=NATIVE, shortage_sha256=SHORTAGE,
                    matched_sha256=MATCHED, groups_sha256=digest(groups), code_sha256=versions,
                    role_names=NAMES, environment=archive["environment"], sample_membership=panels,
                    target_provisional=target, price_and_spread_units="EUR/MWh", model_bias="simulated minus observed",
                    weights="Equal weekly MAEs. Event rates by cell. Capture by positive profile MWh.",
                    decisions=dict(production="retain_incumbent", eligible_to_score_fresh=False, qualified_regions=[],
                                   fresh_blocks=0, relative_interval_95=None, historical_review=arithmetic,
                                   reason="Incomplete native labels, known samples, no winter and unverified independence."),
                    weekly_flags=weekly_flags, groups=compact)
    return groups, evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matched", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    require(not args.output.exists(), "Use a new report directory")
    result, summary = report(args.matched)
    args.output.mkdir(exist_ok=False, parents=True)
    write(args.output/"groups.json", result)
    write(args.output/"report.json", summary)
    print(summary["decisions"])
