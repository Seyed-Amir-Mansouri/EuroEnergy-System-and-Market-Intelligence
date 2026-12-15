"""Arithmetic rehearsal of G02 thresholds. No dataset reader, trial access or release authority."""

from dataclasses import dataclass
from math import isfinite
from statistics import mean

from scripts.formation_calendar import scope
from scripts.register_validation import SEASONS, design
from scripts.validation_controls import paired_uncertainty
from scripts.verify_foundation import require


@dataclass(frozen=True)
class WeeklyLoss:
    """One already-paired full week. Each zone and signed pair must have exactly 672 prices."""

    zone_mae: dict
    spread_mae: dict
    nonproxy_mae_mw: float
    free_exchange_mae_mw: float
    artificial_supply_mwh: float
    artificial_absorption_mwh: float
    unexplained_mwh: float

    @property
    def price(self):
        return mean(self.zone_mae.values())

    @property
    def spread(self):
        return mean(self.spread_mae.values())


@dataclass(frozen=True)
class MatchedWeek:
    """The upstream pairing and completeness audit must precede any arithmetic."""

    national: WeeklyLoss
    joint: WeeklyLoss
    candidate: WeeklyLoss
    new_unexplained_shortfalls: int


def change(control, candidate, small):
    """Report deterioration as positive and suppress unstable ratios."""
    return dict(absolute=candidate-control, relative=(candidate-control)/control if control > small else None)


def no_worse(control, candidate, limit, small):
    return candidate <= (control+small if control <= small else control*(1+limit))


def validate(week, zones, spreads):
    require(type(week.new_unexplained_shortfalls) is int and week.new_unexplained_shortfalls >= 0,
            "Missing new shortfall count")
    for item in (week.joint, week.national, week.candidate):
        require(set(item.zone_mae) == zones and set(item.spread_mae) == spreads, "Wrong price zones or spread signs")
        quantities = [*item.zone_mae.values(), *item.spread_mae.values(), item.nonproxy_mae_mw,
                      item.free_exchange_mae_mw, item.artificial_supply_mwh, item.artificial_absorption_mwh,
                      item.unexplained_mwh]
        require(all(type(v) in (float, int) and isfinite(v) and v >= 0 for v in quantities),
                "Missing, negative or nonfinite loss")


def screen(blocks, *, independent_blocks):
    """Evaluate engineering conditions on anonymized whole-week summaries. No approval is implied."""
    spec = design()
    rules, inference = spec["targets"], spec["inference"]
    small = inference["near_zero"]
    size = inference["minimum_blocks_per_season_per_panel"]
    base = dict(release_authority=False, qualified_regions=[], use="numerical_conditions_only")
    require(set(blocks) == set(SEASONS), "Wrong seasonal strata")
    if any(len(blocks[s]) != size for s in SEASONS):
        return dict(base, status="inconclusive", reason="incomplete or expanded v1 panel")
    geography = scope()
    zones = set(geography["price_eic"])
    spreads = {"--".join(pair) for pair in geography["domestic_spreads"]}
    require(4*size*672 == spec["coverage"]["paired_quarters_per_panel"], "Different calendar")
    for season in SEASONS:
        for week in blocks[season]:
            validate(week, zones, spreads)

    def loss(role, key):
        return mean(mean(getattr(getattr(w, role), key) for w in blocks[s]) for s in SEASONS)

    def zone(role, area):
        return mean(mean(getattr(w, role).zone_mae[area] for w in blocks[s]) for s in SEASONS)

    def energy(role, key):
        return sum(getattr(getattr(w, role), key) for s in SEASONS for w in blocks[s])

    paired = {s: [(w.joint.price, w.candidate.price) for w in blocks[s]] for s in SEASONS}
    uncertainty = paired_uncertainty(paired, independent_blocks=independent_blocks)
    target = spec["provisional_site_zone"]
    prices = {role: loss(role, "price") for role in ("national", "joint", "candidate")}
    spread = {role: loss(role, "spread") for role in prices}
    relative = change(prices["joint"], prices["candidate"], small)["relative"]
    reduction = -relative if relative is not None else None
    tests = dict(price_effect=None if reduction is None else reduction >= rules["price_mae_reduction_vs_joint"],
                 beats_national=prices["candidate"] < prices["national"],
                 positive_interval=uncertainty.get("positive_lower_bound"),
                 spread=no_worse(min(spread["national"], spread["joint"]), spread["candidate"], 0, small),
                 provisional_zone_gain=zone("candidate", target) < zone("joint", target),
                 no_new_shortfalls=all(w.new_unexplained_shortfalls == 0 for s in SEASONS for w in blocks[s]))
    dispatch = {}
    for key in ("nonproxy_mae_mw", "free_exchange_mae_mw"):
        joint, model = (loss(role, key) for role in ("joint", "candidate"))
        tests[key] = no_worse(joint, model, rules["max_nonproxy_generation_and_free_trade_mae_deterioration"], small)
        dispatch[key] = change(joint, model, small)
    deltas = {}
    for key in ("artificial_supply_mwh", "artificial_absorption_mwh", "unexplained_mwh"):
        before, after = (energy(role, key) for role in ("joint", "candidate"))
        deltas[key] = after-before
        tests[key] = after <= before+(small if before <= small else rules["max_artificial_energy_increase_mwh"])
    regional = {}
    for area in sorted(zones):
        before, after = zone("joint", area), zone("candidate", area)
        flagged = not no_worse(before, after, rules["flag_regional_deterioration_above"], small)
        regional[area] = dict(**change(before, after, small), flagged=flagged)
    status = ("inconclusive" if None in tests.values() else
              "conditions_met" if all(tests.values()) else "conditions_failed")
    return dict(base, status=status, tests=tests, price_mae=prices, spread_mae=spread,
                price_reduction_vs_joint=reduction, uncertainty=uncertainty, dispatch_change=dispatch,
                energy_deltas_mwh=deltas, provisional_zone=target, by_zone=regional,
                flagged_regions=[z for z, row in regional.items() if row["flagged"]])
