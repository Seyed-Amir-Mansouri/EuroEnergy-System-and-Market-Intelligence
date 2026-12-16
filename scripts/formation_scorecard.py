"""Summarize already matched G02 development weeks without admitting trial outcomes."""

from math import isclose, isfinite
from statistics import mean

from scripts.formation_balance import TOL
from scripts.formation_calendar import DAY, scope
from scripts.formation_criteria import MatchedWeek, WeeklyLoss, change, no_worse, screen, validate
from scripts.formation_matched import PROFILES
from scripts.formation_native import ROLES, SAMPLES
from scripts.formation_native_replay import combine
from scripts.register_validation import SEASONS, design, stamp
from scripts.validation_controls import development_window
from scripts.verify_foundation import require


TAILS = ("negative", "above_160")
EVENTS = ("observed", "predicted", "hits", "misses", "false_alarms")
ENERGY = ("unserved_mwh", "artificial_supply_mwh", "artificial_absorption_mwh")


def average(rows):
    """Report a weekly mean only when every required week has evidence."""
    count = sum(r["count"] for r in rows if r)
    ok = len(rows) > 0 and all(r and r["count"] > 0 for r in rows)
    return dict(count=count, mae=mean(r["mae"] for r in rows) if ok else None,
                bias=mean(r["bias"] for r in rows) if ok else None,
                pooled_mae=sum(r["mae"]*r["count"] for r in rows if r)/count if count else None,
                pooled_bias=sum(r["bias"]*r["count"] for r in rows if r)/count if count else None)


def summarize_prices(rows):
    result = average(rows)
    present = [v for v in rows if v]
    error = sum(v["mae"]*v["count"] for v in present)
    for tail in TAILS:
        keys = EVENTS+(("hits_below_penalty", "at_shortage_penalty") if tail == "above_160" else ())
        events = {k: sum(v[tail][k] for v in present) for k in keys}
        hits, observed, predicted = (events[k] for k in ("hits", "observed", "predicted"))
        require(observed == hits+events["misses"] and predicted == hits+events["false_alarms"]
                and observed+events["false_alarms"] <= result["count"], "Invalid price event counts")
        subset = [v[tail]["conditional"] for v in present if v[tail]["conditional"]]
        require(sum(p["count"] for p in subset) == observed, "Missing conditional prices")
        mass = sum(p["mae"]*p["count"] for p in subset)
        result[tail] = dict(**events, precision=hits/predicted if predicted else None,
                            recall=hits/observed if observed else None,
                            pooled_conditional_mae=mass/observed if observed else None,
                            pooled_conditional_bias=sum(p["bias"]*p["count"] for p in subset)/observed
                            if observed else None, pooled_error_share=mass/error if error else None)
    return result


def pooled_capture(rows):
    """A descriptive energy-weighted price over all positive profile MWh in this group."""
    volume = sum(r["profile_mwh"] for r in rows)
    result = dict(profile_mwh=volume, positive_quarters=sum(r["positive_quarters"] for r in rows))
    for k in ("observed", "simulated"):
        require(all(isfinite(r["profile_mwh"]) and r["profile_mwh"] >= 0 and
                    (r[k] is None if not r["profile_mwh"] else isfinite(r[k])) for r in rows),
                "Invalid capture price or profile volume")
        result[k] = (sum(r[k]*r["profile_mwh"] for r in rows if r["profile_mwh"])/volume
                     if volume else None)
    return dict(result, bias=result["simulated"]-result["observed"] if volume else None)


def summarize_case(records, market):
    def collect(key, area=None):
        return [(r[key] if area is None else r[key][area]) if r else None for r in records]

    zones = market["price_eic"]
    borders = ["--".join(pair) for pair in market["domestic_spreads"]]
    return dict(prices=summarize_prices(collect("prices")), spreads=average(collect("spreads")),
                by_zone={z: summarize_prices(collect("by_zone", z)) for z in zones},
                by_border={b: average(collect("by_border", b)) for b in borders},
                capture={fuel: {z: pooled_capture([r["capture_eur_per_mwh"][fuel][z] for r in records if r])
                                for z in zones} for fuel in PROFILES})


def compare_regions(models, group, spec):
    small = spec["inference"]["near_zero"]
    threshold = spec["targets"]["flag_regional_deterioration_above"]
    result = {}
    for area, old in models["joint"][group].items():
        baseline, new = old["mae"], models["candidate"][group][area]["mae"]
        if baseline is None or new is None:
            result[area] = dict(absolute=None, relative=None, flagged=None)
        else:
            result[area] = dict(**change(baseline, new, small), flagged=not no_worse(baseline, new, threshold, small))
    return result


def summarize_group(weeks, spec, market):
    require(weeks, "No matched weeks")
    physical = {}
    for role in ROLES:
        rows = [w["physical"][role] for w in weeks]
        physical[role] = dict(**{k: sum(r["total"][k] for r in rows) for k in ENERGY},
                              unexplained_mwh=sum(r["unexplained_mwh"] for r in rows),
                              unexplained_quarters=sum(len(r["unexplained_utc"]) for r in rows),
                              max_abs_balance_mw=max(r["max_abs_balance_mw"] for r in rows),
                              solve_seconds=sum(r["solve_seconds"] for r in rows))
    result = {}
    for s in SAMPLES:
        data = [w["samples"][s] for w in weeks]
        models = {k: summarize_case([r["models"][k] for r in data], market) for k in ROLES}
        result[s] = dict(quarters=sum(r["quarters"] for r in data),
                         weeks_with_observations=sum(r["quarters"] > 0 for r in data), models=models,
                         generation=combine([r["generation"] for r in data]),
                         free_exchange=combine([r["free_exchange"] for r in data]),
                         zone_change=compare_regions(models, "by_zone", spec),
                         spread_change=compare_regions(models, "by_border", spec))
    return dict(weeks=len(weeks), physical=physical, samples=result)


def weekly_loss(week, market):
    """Build the numerical gates from a full, paired, native week. Missing dispatch blocks inference."""
    whole = week["samples"]["all"]
    zones = set(market["price_eic"])
    spreads = {"--".join(p) for p in market["domestic_spreads"]}
    require(whole["quarters"] == 672 and set(whole["models"]) == set(week["physical"]) == set(ROLES),
            "Incomplete comparison week")
    require(whole["free_exchange"]["expected"] == 672*len(market["commercial_corridors"]),
            "Wrong exchange denominator")
    for item in ("generation", "free_exchange"):
        data = whole[item]
        keys = ("missing_timestamps", "null_values", "negative_net")
        require(all(type(data[k]) is int and data[k] >= 0 for k in (*keys, "paired", "expected")),
                "Invalid native denominator")
        missing = sum(data[k] for k in keys)
        require(data["expected"] > 0 and data["expected"] == data["paired"]+missing
                and data["complete"] is (missing == 0) and set(data["losses"]) == set(ROLES),
                "Unverified dispatch coverage")
    reference = whole["models"]["joint"]
    losses = {}
    for role, row in whole["models"].items():
        for key, summary, keys in (("by_zone", "prices", zones), ("by_border", "spreads", spreads)):
            entries = row[key]
            require(set(entries) == keys and all(r["count"] == 672 for r in entries.values())
                    and row[summary]["count"] == len(keys)*672 and all(isclose(
                        mean(r[k] for r in entries.values()), row[summary][k], abs_tol=1e-8, rel_tol=0)
                        for k in ("mae", "bias")), "Incomplete or inconsistent price or spread scope")
        for area in zones:
            require(all(row["by_zone"][area][k]["observed"] == reference["by_zone"][area][k]["observed"]
                        for k in TAILS), "Different observed price events")
            for fuel in PROFILES:
                actual = row["capture_eur_per_mwh"][fuel][area]
                shared = reference["capture_eur_per_mwh"][fuel][area]
                require(all(actual[k] == shared[k] for k in ("profile_mwh", "positive_quarters", "observed")),
                        "Different capture weights or labels")
        physical = week["physical"][role]
        require(0 <= physical["max_abs_balance_mw"] < TOL and physical["total"]["unserved_mwh"] >= 0
                and isfinite(physical["total"]["unserved_mwh"]) and isfinite(physical["solve_seconds"])
                and physical["solve_seconds"] > 0, "Invalid physical or timing evidence")
        unexplained = physical["unexplained_utc"]
        first = stamp(week["start_utc"])
        times = {stamp(t) for t in unexplained}
        require(len(times) == len(unexplained) and bool(times) == (physical["unexplained_mwh"] > 0)
                and all(first <= t < first+7*DAY and not t.second and not t.microsecond and t.minute % 15 == 0
                        for t in times), "Inconsistent shortage event records")
        losses[role] = WeeklyLoss({k: r["mae"] for k, r in row["by_zone"].items()},
                                 {k: r["mae"] for k, r in row["by_border"].items()},
                                 whole["generation"]["losses"][role]["mae_mw"],
                                 whole["free_exchange"]["losses"][role]["mae_mw"],
                                 physical["total"]["artificial_supply_mwh"],
                                 physical["total"]["artificial_absorption_mwh"], physical["unexplained_mwh"])
    if not whole["generation"]["complete"] or not whole["free_exchange"]["complete"]:
        return None
    new = set(map(stamp, week["physical"]["candidate"]["unexplained_utc"]))-set(
        map(stamp, week["physical"]["joint"]["unexplained_utc"]))
    pair = MatchedWeek(**losses, new_unexplained_shortfalls=len(new))
    validate(pair, zones, spreads)
    return pair


def numerical_review(weeks, *, independent_blocks):
    """Apply the registered arithmetic to non-reserved fixtures. No trial reader or approval path."""
    spec, market = design(), scope()
    seen, incomplete = set(), []
    strata = {s: [] for s in SEASONS}
    for week in weeks:
        start = stamp(week["start_utc"])
        require(start.weekday() == 0 and start == start.replace(hour=0, minute=0, second=0, microsecond=0)
                and start not in seen, "Duplicate or misaligned week")
        development_window(week["start_utc"], (start+7*DAY).isoformat(), spec)
        seen.add(start)
        season = SEASONS[start.month % 12 // 3]
        loss = weekly_loss(week, market)
        if loss is None:
            incomplete.append(week["start_utc"])
        else:
            strata[season].append((start, loss))
    blocks = {s: [v for _, v in sorted(pairs)] for s, pairs in strata.items()}
    if incomplete:
        return dict(status="inconclusive", reason="missing native observations", incomplete_utc=incomplete,
                    release_authority=False, qualified_regions=[])
    return screen(blocks, independent_blocks=independent_blocks)
