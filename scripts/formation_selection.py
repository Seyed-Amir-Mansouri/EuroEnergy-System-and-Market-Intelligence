"""Rank only the prespecified G02 development cases and disclose out-of-sample limits."""

import argparse
import json
from pathlib import Path
from statistics import mean

import numpy as np

from euroenergy.routing_inventory import verified
from euroenergy.validation_archive import write
from scripts.formation_development import feasibility, file_digest, implementation
from scripts.formation_inputs import WEEKS
from scripts.formation_plan import SHA, registered
from scripts.register_validation import design
from scripts.verify_foundation import BENCH, require


NONPROXY = "generation_excluding_realised_output_proxies"
EXCHANGE = "free_commercial_exchange"
NATIONAL = "national-eur"
SEASONS = {"winter": (), "spring": ("may",), "summer": ("july", "summer_trade", "august"),
           "autumn": ("november",)}


def verify_week(row, week, plan, frozen, controls):
    require(row["week"] == week and row["quarters"] == 672 and row["comparison_sha256"] == frozen["comparison_sha256"]
            and set(row["cases"]) == set(plan["configuration_sha256"]) | {NATIONAL}, "Unmatched week or cases")
    joint = row["cases"]["joint"]
    for name, result in row["cases"].items():
        require(result["seconds"] > 0 and np.isfinite(result["seconds"])
                and result["dispatch"]["comparison_sha256"] == row["comparison_sha256"], "Run identity changed")
        if name in ("joint", NATIONAL):
            control = controls[name]
            require(control["comparison_sha256"] == row["comparison_sha256"], "Different control source")
            for key, metrics in (("prices", ("mae", "bias", "count")), ("spreads", ("mae", "bias", "count")),
                                 ("generation", ("mae_mw", "bias_mw", "count", "missing")),
                                 (NONPROXY, ("mae_mw", "bias_mw", "count", "missing")),
                                 (EXCHANGE, ("mae_mw", "bias_mw", "count", "missing"))):
                require(all(abs(result["all"][key][k]-control["all"][key][k]) < 1e-8 for k in metrics),
                        f"Different {key} versus independent panel")
            eligible = name == "joint"
        else:
            require(result["settings"]["configuration_sha256"] == plan["configuration_sha256"][name],
                    "Configuration differs from the registration")
            eligible = all(plan["alternatives"][k]["purpose"] == "selection" for k in name.split("+"))
        require(eligible == result["eligible_for_ranking"] and
                result["infeasible"] == feasibility(joint["dispatch"], result["dispatch"]), "Different feasibility")
        for sample in ("all", "common_without_diagnostics"):
            summary = result[sample]
            quarters = 672 if sample == "all" else 672-len(row["excluded_utc"])
            require(summary["prices"]["count"] == 38*quarters and summary["spreads"]["count"] == 17*quarters
                    and len(summary["by_zone"]) == 38 and len(summary["by_border"]) == 17,
                    "Incomplete price or spread panel")
            for group in ("by_zone", "by_border"):
                require(set(summary[group]) == set(joint[sample][group])
                        and all(v["count"] == quarters for v in summary[group].values()), "Unmatched zones or pairs")
            for key in ("generation", NONPROXY, EXCHANGE):
                require(all(summary[key][k] == joint[sample][key][k] for k in ("count", "missing", "expected"))
                        and summary[key]["count"]+summary[key]["missing"] == summary[key]["expected"],
                        "Different dispatch observations")
            require(summary[EXCHANGE]["count"] == quarters*27, "Incomplete commercial panel")


def read(folder, panel):
    plan = registered()
    check = json.loads((folder/"completed.json").read_bytes())
    manifest = verified(folder/"run.json", check["manifest_sha256"])
    require(set(check["weeks"]) == set(WEEKS) and manifest["implementation_sha256"] == implementation()
            and manifest["purpose"] == "development_only" and manifest["forecast_and_trial_eligible"] is False
            and manifest["plan_sha256"] == SHA, "Different study code or scope")
    require(file_digest(folder/"inputs.json") == check["inputs_sha256"] == plan["historical_input_audit_sha256"],
            "Different historical cost inputs")
    baseline = verified(BENCH/"validation-baseline-v1.json", plan["baseline_sha256"])
    controls = verified(panel, plan["control_panel_sha256"])
    weeks = {}
    for week in WEEKS:
        row = verified(folder/f"{week}.json", check["weeks"][week])
        verify_week(row, week, plan, baseline["windows"][week], controls["weeks"][week])
        weeks[week] = row["cases"]
    return plan, weeks, check


def rank(plan, weeks):
    """Use a full-case comparison with a common incumbent and no post-hoc interactions."""
    order, excluded = [], {}
    for name, fingerprint in plan["configuration_sha256"].items():
        rows = [weeks[k][name] for k in plan["weeks"]]
        issues = {k: weeks[k][name]["infeasible"] for k in plan["weeks"] if weeks[k][name]["infeasible"]}
        if not all(row["eligible_for_ranking"] for row in rows) or issues:
            excluded[name] = dict(diagnostic=not rows[0]["eligible_for_ranking"], failed_weeks=issues)
            continue
        prices = mean(r["all"]["prices"]["mae"] for r in rows)
        spreads = mean(r["all"]["spreads"]["mae"] for r in rows)
        seconds = sum(r["seconds"] for r in rows)
        require(np.isfinite([prices, spreads, seconds]).all(), "Nonfinite ranking metric")
        order.append((prices, spreads, seconds, fingerprint, name))
    require(any(x[-1] == "joint" for x in order), "Missing joint control")
    ordered = [t[-1] for t in sorted(order)]
    return dict(order=ordered, excluded=excluded, development_choice=ordered[0],
                configuration_sha256=plan["configuration_sha256"][ordered[0]])


def summarize(rows, sample):
    data = [r[sample] for r in rows]
    prices = [v["prices"] for v in data]
    tails = {k: {field: sum(p[k][field] for p in prices) for field in
                 ("observed", "predicted", "hits", "misses", "false_alarms")} for k in ("negative", "above_160")}
    tails["above_160"]["hits_below_penalty"] = sum(p["above_160"]["hits_below_penalty"] for p in prices)
    summary = dict(tails=tails, price_mae=mean(p["mae"] for p in prices),
                   price_bias=mean(p["bias"] for p in prices), price_count=sum(p["count"] for p in prices),
                   spread_mae=mean(v["spreads"]["mae"] for v in data),
                   spread_bias=mean(v["spreads"]["bias"] for v in data),
                   spread_count=sum(v["spreads"]["count"] for v in data))
    for group in ("by_zone", "by_border"):
        summary[group] = {area: {k: mean(v[group][area][k] for v in data) for k in ("mae", "bias")}
                          for area in data[0][group]}
    for key in ("generation", NONPROXY, EXCHANGE):
        summary[key] = dict(count=sum(v[key]["count"] for v in data), missing=sum(v[key]["missing"] for v in data),
                            mae_mw=mean(v[key]["mae_mw"] for v in data), bias_mw=mean(v[key]["bias_mw"] for v in data))
    return summary


def describe(rows):
    totals = {key: sum(r["dispatch"]["total"][key] for r in rows)
              for key in ("unserved_mwh", "artificial_supply_mwh", "artificial_absorption_mwh")}
    totals.update(unexplained_shortage_mwh=sum(r["unexplained_shortage_mwh"] for r in rows),
                  max_abs_balance_mw=max(x["max_abs_balance_mw"] for r in rows for x in r["dispatch"]["by_area"].values()))
    return dict(all=summarize(rows, "all"), clean=summarize(rows, "common_without_diagnostics"),
                physical=totals, solve_seconds=sum(r["seconds"] for r in rows))


def compare(full):
    spec = design()
    rules = spec["targets"]
    joint = full["joint"]["all"]
    national = full[NATIONAL]["all"]
    target = spec["provisional_site_zone"]
    results = {}
    for name, row in full.items():
        candidate = row["all"]
        deterioration, improved = [], []
        for area, metrics in candidate["by_zone"].items():
            old = joint["by_zone"][area]["mae"]
            if metrics["mae"] < old:
                improved.append(area)
            allowed = (old*(1+rules["flag_regional_deterioration_above"]) if old > spec["inference"]["near_zero"]
                       else old+spec["inference"]["near_zero"])
            if metrics["mae"] > allowed:
                deterioration.append(area)
        changes = {key: candidate[key]["mae_mw"]/joint[key]["mae_mw"]-1 for key in (NONPROXY, EXCHANGE)}
        results[name] = dict(price_reduction_vs_joint=1-candidate["price_mae"]/joint["price_mae"],
                             beats_national_price=candidate["price_mae"] < national["price_mae"],
                             spread_excess_vs_better=candidate["spread_mae"]-min(joint["spread_mae"], national["spread_mae"]),
                             target_zone=target, target_improved=target in improved,
                             flagged_above_five_percent=sorted(deterioration), improved=sorted(improved),
                             relative_dispatch_change=changes)
    return results


def report(folder, panel):
    plan, weeks, run = read(folder, panel)
    names = list(weeks["march"])
    ranking = rank(plan, weeks)
    control = ranking["development_choice"]
    results = {name: describe([weeks[k][name] for k in plan["weeks"]]) for name in names}
    seasons = {season: {name: describe([weeks[k][name] for k in keys]) for name in names} if keys else None
               for season, keys in SEASONS.items()}
    trend = {k: weeks[k]["joint"]["all"]["prices"]["mae"]-weeks[k][control]["all"]["prices"]["mae"]
             for k in plan["weeks"]}
    proof = dict(schema_version=1, use="historical_development_only", ranking=ranking,
                 historical_comparisons=compare(results), full_results=results, by_season=seasons,
                 separate_march={name: describe([weeks["march"][name]]) for name in names},
                 source=run, registration_sha256=SHA, control_panel_sha256=plan["control_panel_sha256"],
                 selection_script_sha256=file_digest(Path(__file__)),
                 weekly_price_gain_eur_per_mwh=trend,
                 uncertainty=dict(status="inconclusive", independent_trial_blocks=0,
                                  development_weeks={k: len(v) for k, v in SEASONS.items()},
                                  reason="No development winter weeks. Dependent weeks and trial power unverified.",
                                  relative_interval_95=None),
                 production="retain_incumbent", eligible_to_score_fresh=False, qualified_regions=[])
    return proof


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--panel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = report(args.folder, args.panel)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    write(args.output, result)
    print(result["ranking"]["order"])
    print(file_digest(args.output))
