"""Independently verify and compare repeated price-driver solutions on the March 47-area market."""

import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.clearing import UNMODELLED_BALANCE_COST, VALUE_OF_LOST_LOAD
from euroenergy.french_nuclear_replay import PROOF
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE, inputs
from euroenergy.nordic_validation import _control
from euroenergy.price_drivers import LIMIT_TOLERANCE
from euroenergy.sources import _sha256
from euroenergy.trade_ranges import TradeRanges


CONFIG = Path("data/price-driver-cases.json")
CONFIG_SHA = "d4a695d20f83c19388fe8d9065ada2f488379fc21c5e0de22621018403c52695"
FILES = ("prices.csv", "dispatch.csv", "exchanges.csv", "summary.json")
TOL = 1e-6


def close(actual, expected, message):
    if (np.shape(actual) != np.shape(expected) or not np.isfinite(actual).all()
            or not np.allclose(actual, expected, atol=TOL, rtol=0)):
        raise ValueError(f"Different or invalid {message}")


def perturb(market, changes):
    """Apply the registered interventions to labeled columns, independently of the driver runner."""
    demand, offers, available, borders, lower, upper = [frame.copy() for frame in market]
    for action in changes:
        field = action["field"]
        targets = action.get("ids")
        if field in ("available_mw", "price"):
            mask = offers.fuel.eq(action["fuel"])
            if "area" in action:
                mask &= offers.area.eq(action["area"])
            targets = offers.index[mask]
        if targets is None or not len(targets):
            raise ValueError("No matching intervention")
        if field == "price":
            offers.loc[targets, "price"] += action["add"]
        else:
            frame = {"available_mw": available, "demand_mw": demand, "lower_mw": lower, "upper_mw": upper}[field]
            if field in ("lower_mw", "upper_mw") and borders.loc[targets, "fixed_trade"].any():
                raise ValueError("Fixed schedule was targeted")
            frame[targets] = frame[targets]*action.get("multiply", 1.)+action.get("add", 0.)
    return demand, offers, available, borders, lower, upper


def read_block(frame, name, key, labels, fields, metadata=None, *, clock=CLOCK):
    size = len(labels)
    if (len(frame) != len(clock)*size or not frame.case.eq(name).all() or not labels.is_unique
            or not np.array_equal(frame[key].values, np.tile(labels.to_numpy(), len(clock)))
            or not pd.DatetimeIndex(pd.to_datetime(frame.utc_start, utc=True)).equals(clock.repeat(size))):
        raise ValueError(f"Different case, time or {key} order in {name}")
    if metadata is not None:
        for column in metadata:
            if not np.array_equal(frame[column].values, np.tile(metadata[column].values, len(clock))):
                raise ValueError(f"Changed {key} metadata")
    arrays = {}
    for field in fields:
        x = frame[field].to_numpy().reshape(len(clock), size)
        if x.dtype.kind not in "biuf" or not np.isfinite(x).all():
            raise ValueError(f"Invalid exported {field}")
        arrays[field] = x
    return arrays


def check_balancing(price, demand, shed, residual, total):
    """Derive artificial supply and absorption from signed imbalance and check marginal conditions."""
    if (np.any(shed < -TOL) or np.any(shed > demand+TOL) or np.any(total < -TOL)
            or np.any((price < VALUE_OF_LOST_LOAD-TOL) & (shed > TOL))
            or np.any((price > VALUE_OF_LOST_LOAD+TOL) & (shed < demand-TOL))):
        raise ValueError("Invalid unserved demand or scarcity price")
    close(abs(residual), total, "artificial balance")
    supply = np.where(residual < 0., total, 0.)
    absorption = np.where(residual >= 0., total, 0.)
    extended = (total > TOL).any(axis=-1, keepdims=True)
    if (np.any(extended & (abs(price) > UNMODELLED_BALANCE_COST+TOL))
            or np.any((supply > TOL) & (abs(price-UNMODELLED_BALANCE_COST) > TOL))
            or np.any((absorption > TOL) & (abs(price+UNMODELLED_BALANCE_COST) > TOL))):
        raise ValueError("Artificial balance at inconsistent prices")
    return supply, absorption


def audit_case(case, tables, market, reference, effects, names, expected):
    demand, offers, available, borders, lower, upper = market
    zones, generation, exchanges = tables
    p = read_block(zones, case, "area", demand.columns, ("price_eur_per_mwh", "price_change_eur_per_mwh",
                   "interaction_eur_per_mwh", "demand_mw", "net_import_mw", "net_import_change_mw", "unserved_mw",
                   "artificial_balance_mw"))
    g = read_block(generation, case, "offer", offers.index, ("generation_mw", "generation_change_mw",
                   "available_mw", "offer_eur_per_mwh"), offers[["area", "fuel"]])
    x = read_block(exchanges, case, "border", borders.index, ("exchange_mw", "exchange_change_mw",
                   "lower_mw", "upper_mw", "touches_lower_limit", "touches_upper_limit", "new_limit_touch"), borders)
    price, shed = p["price_eur_per_mwh"], p["unserved_mw"]
    dispatched, flows = g["generation_mw"], x["exchange_mw"]
    close(p["demand_mw"], demand.values, "demand")
    close(g["offer_eur_per_mwh"], np.broadcast_to(offers.price.values, dispatched.shape), "offer prices")
    close(g["available_mw"], available.values, "availability")
    close(x["lower_mw"], lower.values, "lower limits")
    close(x["upper_mw"], upper.values, "upper limits")
    network = TradeRanges(demand.columns, offers, borders)
    imports = (network.incidence @ flows.T).T
    close(p["net_import_mw"], imports, "net imports")
    provided = (network.balance @ np.column_stack((dispatched, flows)).T).T
    residual = provided-demand.values+shed
    supply, absorption = check_balancing(price, demand.values, shed, residual, p["artificial_balance_mw"])
    needs = demand.values-shed-supply+absorption
    for i in range(len(CLOCK)):
        network.certify(price[i], dispatched[i], available.values[i], flows[i], lower.values[i], upper.values[i], needs[i])
    free = ~borders.fixed_trade.values
    lo = free & (abs(flows-lower.values) <= LIMIT_TOLERANCE)
    hi = free & (abs(flows-upper.values) <= LIMIT_TOLERANCE)
    if not names:
        reference.update(price=price, dispatched=dispatched, imports=imports, flows=flows, lo=lo, hi=hi)
    delta = price-reference["price"]
    effects[case] = delta
    interaction = delta-sum(effects[n] for n in names) if len(names) > 1 else np.zeros_like(delta)
    close(p["interaction_eur_per_mwh"], interaction, "driver interactions")
    close(p["price_change_eur_per_mwh"], delta, "price change")
    close(p["net_import_change_mw"], imports-reference["imports"], "net import change")
    close(g["generation_change_mw"], dispatched-reference["dispatched"], "dispatch change")
    close(x["exchange_change_mw"], flows-reference["flows"], "trading change")
    close(flows[:, ~free], reference["flows"][:, ~free], "fixed schedules")
    extra = (lo & ~reference["lo"]) | (hi & ~reference["hi"])
    for key, check in (("touches_lower_limit", lo), ("touches_upper_limit", hi), ("new_limit_touch", extra)):
        if x[key].dtype.kind != "b" or not np.array_equal(x[key], check):
            raise ValueError(f"Different {key} indicators")
    stats = pd.Series(delta.mean(axis=0), index=demand.columns)
    close(stats.values, pd.Series(expected["zone_mean_price_change_eur_per_mwh"])[stats.index].values, "mean effects")
    if (set(expected["zone_mean_price_change_eur_per_mwh"]) != set(demand.columns)
            or expected["drivers"] != names or expected["new_corridor_limit_touches"] != extra.sum()
            or expected["changed_zone_intervals"] != (abs(delta) > 1e-5).sum()
            or abs(expected["unserved_mwh"]-shed.sum()/4) > TOL
            or abs(expected["artificial_balance_mwh"]-p["artificial_balance_mw"].sum()/4) > TOL):
        raise ValueError("Inconsistent intervention summary")
    def by_area(mw):
        return {area: float(mwh) for area, mwh in zip(demand.columns, mw.sum(axis=0)/4, strict=True) if mwh > TOL}

    return {**expected, "max_balance_error_mw": float(np.max(abs(provided-needs))),
            "unserved_quarters": int((shed > TOL).any(axis=1).sum()),
            "artificial_balance_quarters": int((p["artificial_balance_mw"] > TOL).any(axis=1).sum()),
            "unserved_by_area_mwh": by_area(shed),
            "artificial_absorption_by_area_mwh": by_area(absorption),
            "artificial_supply_by_area_mwh": by_area(supply),
            "min_price_change_eur_per_mwh": float(delta.min()),
            "max_price_change_eur_per_mwh": float(delta.max()),
            "interaction_area_quarters": int((abs(interaction) > 1e-5).sum()),
            "max_abs_interaction_eur_per_mwh": float(abs(interaction).max()),
            "artificial_supply_mwh": float(supply.sum()/4),
            "artificial_absorption_mwh": float(absorption.sum()/4),
            "gas_change_mwh": float((dispatched-reference["dispatched"])[:, offers.fuel.eq("Fossil gas")].sum()/4)}


def run(reference, runs, output):
    if len(runs) != 2 or runs[0].resolve() == runs[1].resolve():
        raise ValueError("Require two distinct driver runs")
    config = CONFIG.read_bytes().replace(b"\r\n", b"\n")
    proof = json.loads(PROOF.read_bytes())["march_comparison_sha256"]
    if hashlib.sha256(config).hexdigest() != CONFIG_SHA or _sha256(reference/"comparison.json") != proof:
        raise ValueError("Unexpected March experiment or driver interventions")
    design = json.loads(config)
    original = inputs(reference)
    root = runs[0]
    hashes = {key: _sha256(root/key) for key in FILES}
    if any(_sha256(runs[1]/key) != expected for key, expected in hashes.items()):
        raise ValueError("Repeated driver outputs differ")
    study = json.loads((root/"summary.json").read_bytes())
    folders = reference/"joint"
    cases = [[], *[[name] for name in design["drivers"]], *design["combinations"]]
    if (study["study"] != "controlled_historical_sensitivity"
            or study["assumptions"] != design["drivers"] or study["intervals"] != len(CLOCK)
            or pd.Timestamp(study["start"]) != CLOCK[0] or pd.Timestamp(study["end_exclusive"]) != CLOCK[-1]+pd.Timedelta(minutes=15)
            or study["flow_based_domain_sha256"] is not None or study["physical_interval"] is not None
            or list(study["cases"]) != ["+".join(names) or "baseline" for names in cases]
            or study["source_sha256"] != {key: _sha256(folders/key) for key in
                 ("summary.json", "zonal_clearing.csv", "generation_dispatch.csv", "border_exchanges.csv")}):
        raise ValueError("Unmatched price-driver plan or source inputs")
    sizes = [len(original[0].columns), len(original[1]), len(original[3])]
    report = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_development_only",
              "march_comparison_sha256": proof, "config_sha256": CONFIG_SHA, "paired_files_sha256": hashes,
              "areas": sizes[0], "offers": sizes[1], "corridors": sizes[2], "quarters": len(CLOCK),
              "certified_market_intervals": len(CLOCK)*len(cases), "cases": {}}
    baseline, effects = {}, {}
    with ExitStack() as stack:
        readers = [stack.enter_context(pd.read_csv(root/name, chunksize=size*len(CLOCK), float_precision="round_trip"))
                   for name, size in zip(FILES[:3], sizes, strict=True)]
        for names, tables in zip(cases, zip(*readers, strict=True), strict=True):
            case = "+".join(names) or "baseline"
            changes = [r for key in names for r in design["drivers"][key]]
            market = perturb(original, changes)
            report["cases"][case] = audit_case(case, tables, market, baseline, effects, names, study["cases"][case])
            if not names:
                summary = tables[0][["utc_start", "area", "price_eur_per_mwh"]].rename(
                    columns={"price_eur_per_mwh": "simulated_price_eur_per_mwh"})
                summary["utc_start"] = pd.to_datetime(summary.utc_start, utc=True)
                report["control_differences"] = _control(folders, {
                    "balance": summary, "dispatch": pd.DataFrame(baseline["dispatched"], CLOCK, original[1].index),
                    "transfers": pd.DataFrame(baseline["flows"], CLOCK, original[3].index)})
            print("verified", case, flush=True)
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--runs", type=Path, nargs=2, required=True)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
