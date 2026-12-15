"""Assemble matched development measurements for the historical formation experiments."""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.history import AS_OBSERVED, _load_exchanges
from euroenergy.planning_window_audit import ORIGINAL
from euroenergy.replay_archive import verify_replay_sources
from euroenergy.replay_integrity import _observations
from euroenergy.sources import _sha256, market_folder
from euroenergy.validation_archive import write
from scripts.formation_inputs import BASE, WEEKS, load
from scripts.price_formation_diagnostics import describe
from scripts.register_validation import design
from scripts.validation_controls import development_window
from scripts.verify_foundation import require


@dataclass(frozen=True)
class Measurements:
    generation: pd.DataFrame
    trade: pd.DataFrame
    profiles: dict
    comparison_sha256: str


def measurements(joint, root=Path("data"), base=BASE):
    """Recover G01's dispatch labels and common joint wind and solar offer weights."""
    r = joint
    require(r.week in WEEKS and r.case == "joint", "Need the frozen joint replay")
    start, stop = development_window(r.summary["calibration_start"], r.summary["input_archive_end_exclusive"], design())
    require(stop == r.clock[-1]+pd.Timedelta(minutes=15) and start == r.clock[0]-pd.Timedelta(days=7),
            "Wrong historical input bounds")
    first, last = (t.strftime("%Y-%m-%dT%H:%MZ") for t in (start, stop))
    folder = (base/"market-geography/audited-march-2026" if r.week == "march" else base/ORIGINAL[r.week][0]/r.week)
    path = folder/r.case
    for name in ("coverage.csv", "base_sources.json"):
        require(_sha256(path/name) == r.comparison["results"][r.case]["sha256"][name], "Changed dispatch inputs")
    inventory = verify_replay_sources(root, first, last, separate_prices="frozen_plan" in r.comparison)
    require(inventory == json.loads((path/"base_sources.json").read_bytes()) and
            inventory["manifest_sha256"] == r.summary["market_input_manifest_sha256"], "Different input archive")
    archive = market_folder(root, first, last)
    panel = r.comparison["dispatch_panel"]
    fuels = pd.MultiIndex.from_tuples(list(map(tuple, panel["country_fuels"])))
    links = pd.MultiIndex.from_tuples(list(map(tuple, panel["commercial_corridors"])))
    require(links.is_unique and len(links) == 27 and fuels.is_unique and
            sorted(AS_OBSERVED) == panel["excluded_realised_proxy_fuels"], "Changed dispatch panel")
    generation = _observations(archive, set(fuels.get_level_values(0)), r.clock).loc[:, fuels]
    coverage = pd.read_csv(path/"coverage.csv")
    countries = coverage.loc[coverage.market_status.eq("modelled"), "country"]
    raw = _load_exchanges(archive, r.clock, countries)
    trade = pd.DataFrame({p: raw["--".join(p)] for p in links}, index=r.clock)
    require(not trade.isna().any().any(), "Incomplete matched free exchange panel")
    profiles = {}
    locations = r.areas.get_indexer(r.comparison["observed_zones"])
    require((locations >= 0).all(), "Missing capture profile area")
    for fuel in ("Solar", "Wind onshore", "Wind offshore"):
        weights = r.aggregate("available_mw", [fuel])[:, locations]
        require(np.isfinite(weights).all() and (weights >= 0).all(), "Invalid capture profile")
        profiles[fuel] = weights
    return Measurements(generation, trade, profiles, r.fingerprint)


def dispatch_errors(observed, modeled, keep):
    require(modeled.shape == observed.shape and len(keep) == len(modeled) and keep.dtype == bool
            and np.isfinite(modeled).all() and not np.isinf(observed).any(), "Invalid dispatch vectors")
    actual = observed[keep]
    valid = np.isfinite(actual)
    require(valid.any(), "Empty dispatch comparison")
    diff = (modeled[keep]-actual)[valid]
    return dict(count=int(valid.sum()), missing=int((~valid).sum()), expected=int(valid.size),
                mae_mw=float(np.abs(diff).mean()), bias_mw=float(diff.mean()))


def capture(zones, profiles, observed, modeled):
    """Apply identical historical offer profiles to observed and simulated zonal prices."""
    require(observed.shape == modeled.shape and observed.shape[1] == len(zones)
            and np.isfinite(observed).all() and np.isfinite(modeled).all(), "Invalid price profile pairing")
    result = {}
    for fuel, weights in profiles.items():
        require(weights.shape == observed.shape and np.isfinite(weights).all() and (weights >= 0).all(),
                "Invalid capture weights")
        rows = {}
        for i, area in enumerate(zones):
            weight = weights[:, i]
            total = float(weight.sum())
            actual = float(weight @ observed[:, i]/total) if total > 0 else None
            model = float(weight @ modeled[:, i]/total) if total > 0 else None
            rows[area] = dict(profile_mwh=total/4, positive_quarters=int((weight > 0).sum()),
                              observed=actual, simulated=model, bias=None if actual is None else model-actual)
        result[fuel] = rows
    return result


def aggregate_dispatch(replay, obs):
    r = replay
    require(r.fingerprint == obs.comparison_sha256 and r.clock.equals(obs.generation.index)
            and r.clock.equals(obs.trade.index), "Mismatched dispatch observations")
    keys = pd.MultiIndex.from_frame(r.offers[["country", "fuel"]])
    selected = obs.generation.columns.get_indexer(keys)
    keep = selected >= 0
    require(set(selected[keep]) == set(range(len(obs.generation.columns))), "Missing country-fuel combination")
    generation = np.zeros(obs.generation.shape)
    np.add.at(generation.T, selected[keep], r.values["generation_mw"][:, keep].T)
    endpoints = pd.MultiIndex.from_frame(r.links[["origin", "destination"]])
    indices = endpoints.get_indexer(obs.trade.columns)
    require((indices >= 0).all() and not r.links.fixed_trade.iloc[indices].any(), "Missing or fixed trade")
    return generation, r.values["simulated_exchange_mw"][:, indices]


def score(replay, obs, keep, *, verify_control=False):
    r = replay
    zones = r.comparison["observed_zones"]
    generation, transfer = aggregate_dispatch(r, obs)
    actual = obs.generation.to_numpy()
    non_proxy = ~obs.generation.columns.get_level_values(1).isin(AS_OBSERVED)
    price = describe(zones, r.comparison["domestic_spreads"], r.actual[keep], r.simulated[keep])
    output = dict(**price,
                  capture_eur_per_mwh=capture(zones, {k: v[keep] for k, v in obs.profiles.items()},
                                              r.actual[keep], r.simulated[keep]),
                  generation=dispatch_errors(actual, generation, keep),
                  generation_excluding_realised_output_proxies=dispatch_errors(
                      actual[:, non_proxy], generation[:, non_proxy], keep),
                  free_commercial_exchange=dispatch_errors(obs.trade.to_numpy(), transfer, keep))
    if verify_control:
        require(keep.all() or np.array_equal(keep, r.clean), "Unexpected control sample")
        sample = "all" if keep.all() else "common_without_diagnostics"
        ref = r.comparison["results"][r.case][sample]
        for metric in ("prices", "spreads", "generation", "generation_excluding_realised_output_proxies",
                       "free_commercial_exchange"):
            field = {"prices": "price_eur_per_mwh", "spreads": "spread_eur_per_mwh"}.get(metric, metric)
            expected = ref[field]
            require(all(abs(output[metric][k]-expected[k]) < 1e-8 for k in expected
                        if k in {"mae", "bias", "count", "mae_mw", "bias_mw"}), f"Different {metric} result")
    return output


def run(root, base):
    results = {}
    for week in WEEKS:
        joint = load(week, "joint", base)
        obs = measurements(joint, root, base)
        results[week] = {}
        for r in (joint, load(week, "national-eur", base)):
            require(np.array_equal(joint.actual, r.actual) and np.array_equal(joint.clean, r.clean),
                    "Unmatched observations or diagnostic flags")
            results[week][r.case] = {
                "all": score(r, obs, np.ones_like(r.clean), verify_control=True),
                "common_without_diagnostics": score(r, obs, r.clean, verify_control=True),
                "comparison_sha256": r.fingerprint}
        print(week, "paired controls verified", flush=True)
    return dict(schema_version=1, use="historical_control_reproduction_only", weeks=results,
                capture_basis="Joint available offer MW held fixed across models. No site or meter claim.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--base", type=Path, default=BASE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.root, args.base)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    write(args.output, result)
    print(_sha256(args.output))
