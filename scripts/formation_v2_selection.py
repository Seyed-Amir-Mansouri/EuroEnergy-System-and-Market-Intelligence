"""Evaluate the predeclared engineering screens. No production or trial authority."""

from math import isclose, isfinite

from scripts.formation_calendar import scope
from scripts.formation_inputs import WEEKS
from scripts.formation_plan import digest
from scripts.formation_regression import extract
from scripts.formation_scorecard import summarize_group, weekly_loss
from scripts.formation_selection import SEASONS
from scripts.formation_v2_cases import EXCLUDED
from scripts.register_validation import design
from scripts.verify_foundation import require


def compare_losses(models, policy):
    c, j, n = (models[k] for k in ("candidate", "joint", "national"))
    base = j["prices"]["mae"]
    require(base > 1e-8, "Historical baseline does not support a relative price screen")
    reduction = 1-c["prices"]["mae"]/base
    checks = dict(price_effect=reduction >= policy["price_reduction_vs_joint"],
                  beats_national=c["prices"]["mae"] < n["prices"]["mae"],
                  spread=c["spreads"]["mae"] <= min(j["spreads"]["mae"], n["spreads"]["mae"]))
    deltas = {}
    for field, gate in (("generation_mw", "max_generation_increase"), ("exchange_mw", "max_exchange_increase")):
        old, new = (role[field]["mae_mw"] for role in (j, c))
        require(all(isfinite(v) and v >= 0 for v in (old, new)), "Missing native dispatch loss")
        deltas[field] = dict(absolute=new-old, relative=(new-old)/old if old > 1e-8 else None)
        checks[field] = new <= old*(1+policy[gate]) if old > 1e-8 else new <= old
    return dict(price_reduction=reduction, provisional_es_gain=c["target_zone_mae"] < j["target_zone_mae"],
                dispatch_change=deltas, checks=checks)


def physical_checks(weeks, tol):
    names = ("artificial_supply_mwh", "artificial_absorption_mwh", "unexplained_mwh")
    violations, total = {}, dict.fromkeys(names, 0.)
    for key, block in weeks.items():
        joint, model = (block["physical"][k] for k in ("joint", "candidate"))
        new = set(model["unexplained_utc"])-set(joint["unexplained_utc"])
        failures = ["new_unexplained_quarter"] if new else []
        for field in names:
            def value(row):
                return row[field] if field == "unexplained_mwh" else row["total"][field]

            delta = value(model)-value(joint)
            require(isfinite(delta), "Invalid physical input")
            total[field] += delta
            if delta > tol:
                failures.append(field)
        if failures:
            violations[key] = failures
    failed = [name for name, value in total.items() if value > tol]
    if failed:
        violations["total"] = failed
    return violations


def choose(results, plan, hashes):
    expected = set(plan["experiments"])-set(EXCLUDED)
    require(set(results) == expected and set(hashes) == set(plan["experiments"]), "Incomplete experiment set")
    order = []
    for key, result in results.items():
        gate = result["screen"]
        if key not in plan["eligible"] or not all(gate["checks"].values()):
            continue
        model = result["groups"]["regression"]["models"]["candidate"]
        rank = (model["prices"]["mae"], model["spreads"]["mae"], model["physical"]["solve_seconds"])
        require(all(isfinite(v) and v >= 0 for v in rank), "Invalid ranking")
        order.append((*rank, hashes[key], key))
    ranking = [v[-1] for v in sorted(order)]
    return dict(production="retain_joint", eligible_order=ranking,
                advance_for_separate_review=ranking[0] if ranking else None,
                configuration_sha256=hashes[ranking[0]] if ranking else None,
                qualified_regions=[], trial_access=False, fresh_observations=0, confidence_interval=None,
                qualification="withheld", prior_nomination="water_median")


def validate_totals(group, plan, historical):
    s = group["samples"]["all"]
    count = plan["denominators"]
    require(s["quarters"] == count["regression_quarters"] and
            group["coverage"]["generation"]["expected"] == count["native_generation_expected"] and
            group["coverage"]["generation"]["paired"] == count["native_generation_paired"] and
            group["coverage"]["free_exchange"]["paired"] == count["free_exchanges"]
            and group["coverage"] == historical["coverage"], "Native denominator drift")
    for role, model in group["models"].items():
        require(model["prices"]["count"] == count["prices"] and
                model["spreads"]["count"] == count["spread_observations"], "Missing prices or spreads")
        if role == "candidate":
            continue
        for field in ("prices", "spreads", "generation_mw", "exchange_mw", "target_zone_mae",
                      "target_capture", "dk2_mae", "dk1_minus_dk2"):
            require(model[field] == historical["models"][role][field], f"Different {role} {field}")


def analyze(weeks, plan, record, historical):
    spec, market = design(), scope()
    primary = plan["weeks"]
    expected = set(plan["experiments"])-set(EXCLUDED)
    require(set(weeks) == set(WEEKS), "Incomplete historical sample")
    for key, data in weeks.items():
        window = record["windows"][key]
        require(data["week"] == key and data["start_utc"] == window["start"] and
                data["comparison_sha256"] == window["comparison_sha256"] and data["quarters"] == 672 and
                set(data["cases"]) == expected and set(data["physical"]) == expected | {"national", "joint"},
                "Different clock, source or roles")
    cohorts = dict(regression=primary, separate_march=["march"], **SEASONS)
    results, private = {}, {}
    for name in sorted(expected):
        rows = {}
        for key in WEEKS:
            data = weeks[key]
            phys = data["physical"]
            samples = data["cases"][name]
            rows[key] = dict(start_utc=data["start_utc"], samples=samples,
                             physical=dict(joint=phys["joint"], national=phys["national"], candidate=phys[name]))
            weekly_loss(rows[key], market)
            require(samples["flagged"]["quarters"] == len(data["excluded_utc"]) ==
                    672-samples["clean"]["quarters"], "Different diagnostic clocks")
        groups = {k: summarize_group([rows[w] for w in ids], spec, market) if ids else None
                  for k, ids in cohorts.items()}
        compact = {key: extract(group, plan["screen"]["target_provisional"]) if group else None
                   for key, group in groups.items()}
        regression = compact["regression"]
        validate_totals(regression, plan, historical["groups"]["regression"])
        if name == "reservoir":
            prior = historical["groups"]["regression"]["models"]["candidate"]
            current = regression["models"]["candidate"]
            require(all(current[k] == prior[k] for k in current if k != "physical"), "Water reference changed")
        gate = compare_losses(regression["models"], plan["screen"])
        gate["violations"] = physical_checks({k: rows[k] for k in primary}, plan["tolerance"]["energy_mwh"])
        gate["checks"]["physical"] = not gate["violations"]
        gate["march_physical_issues"] = physical_checks({"march": rows["march"]}, plan["tolerance"]["energy_mwh"])
        flags = {}
        for key, row in rows.items():
            single = summarize_group([row], spec, market)["samples"]["all"]
            flags[key] = {field: sorted(k for k, v in single[field].items() if v["flagged"])
                          for field in ("zone_change", "spread_change")}
            check = row["samples"]["all"]["models"]["candidate"]["prices"]
            require(check["negative"]["misses"] == weeks[key]["events"][name]["negative_misses"] and
                    check["above_160"]["misses"] == weeks[key]["events"][name]["high_misses"] and
                    isclose(weeks[key]["belt"][name]["all"]["joint_mae"],
                            single["models"]["candidate"]["by_border"]["DK1--DK2"]["mae"], abs_tol=1e-8),
                    "Different tail or DK spread result")
        results[name] = dict(screen=gate, groups=compact, weekly_warnings=flags,
                             selection_scope=name in plan["eligible"])
        private[name] = groups
    decision = choose(results, plan, record["configuration_sha256"])
    return private, dict(schema_version=2, use="development_only", groups_sha256=digest(private),
                         plan_sha256=record["plan_sha256"], results=results, excluded=EXCLUDED, decision=decision)
