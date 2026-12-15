"""Separate changes in Swiss dispatch from equally optimal solutions in other market areas."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import swiss_restart_replay as replay
from euroenergy.joint_driver_audit import check_balancing, close
from euroenergy.nordic_validation import _control, _panel
from euroenergy.sources import _sha256
from euroenergy.trade_ranges import TradeRanges


def load(folder):
    report = json.loads((folder/"summary.json").read_bytes())
    if (report["schema_version"] != 1 or report["forecast_eligible"] is not False
            or report["purpose"] != "historical_development_only" or tuple(report["cases"]) != replay.CASES
            or report["areas"] != 47 or report["quarters"] != 672
            or _sha256(folder/"profiles.csv") != report["profile_sha256"]):
        raise ValueError("Incomplete or unexpected Swiss experiment")
    profiles = pd.read_csv(folder/"profiles.csv", parse_dates=["utc_start"], float_precision="round_trip")
    profiles = profiles.set_index("utc_start", verify_integrity=True)
    replay.verify_additions(profiles)
    times = {}
    for case, metrics in report["cases"].items():
        times[case] = metrics.pop("seconds")
        if not np.isfinite(times[case]) or times[case] <= 0 or set(metrics["files"]) != set(replay.TABLES):
            raise ValueError("Invalid runtime or files")
        for key, sha in metrics["files"].items():
            if _sha256(folder/case/(key+".csv")) != sha:
                raise ValueError("Replaced market solution")
    return report, times, profiles


def _wide(solution, column, demand):
    table = solution["balance"].pivot(index="utc_start", columns="area", values=column)
    if (not table.index.equals(demand.index) or set(table) != set(demand)
            or not np.isfinite(table.values).all()):
        raise ValueError("Invalid zonal market result")
    return table[demand.columns].to_numpy()


def certify(solution, market, capacity):
    demand, offers, _, borders, lower, upper = market
    network = TradeRanges(demand.columns, offers, borders)
    dispatch, flows = solution["dispatch"], solution["transfers"]
    if (not dispatch.columns.equals(offers.index) or not flows.columns.equals(borders.index)
            or any(not t.index.equals(demand.index) for t in (dispatch, flows, capacity, lower, upper))
            or not capacity.columns.equals(dispatch.columns)):
        raise ValueError("Changed dispatch labels or dates")
    prices, shed, supply, absorption = [_wide(solution, k, demand) for k in (
        "simulated_price_eur_per_mwh", "unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw")]
    provided = (network.balance @ np.column_stack((dispatch, flows)).T).T
    signed = provided-demand.values+shed
    pos, neg = check_balancing(prices, demand.values, shed, signed, supply+absorption)
    close(supply, pos, "supply")
    close(absorption, neg, "absorption")
    needs = demand.values-shed-supply+absorption
    for i in range(len(demand)):
        network.certify(prices[i], dispatch.values[i], capacity.values[i], flows.values[i],
                        lower.values[i], upper.values[i], needs[i])
    return float(abs(provided-needs).max())


def isolate(reference, case, market, capacity):
    """Use only the Swiss dispatch from the case. Retain every reference corridor and other offer."""
    demand, offers, _, borders, _, _ = market
    swiss = offers.area.eq("CH")
    touching = borders.origin.eq("CH") | borders.destination.eq("CH")
    if not borders.loc[touching, "fixed_trade"].all():
        raise ValueError("Swiss market requires fixed cross-border trades")
    before, after = reference["dispatch"], case["dispatch"]
    paired = {**case, "transfers": reference["transfers"], "dispatch": before.copy()}
    paired["dispatch"].loc[:, swiss] = after.loc[:, swiss]
    foreign = demand.columns != "CH"
    for column in ("simulated_price_eur_per_mwh", "unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw"):
        close(_wide(reference, column, demand)[:, foreign], _wide(case, column, demand)[:, foreign], column)
    close(case["transfers"].loc[:, touching].values, reference["transfers"].loc[:, touching].values, "Swiss trades")
    diff = case["transfers"]-paired["transfers"]
    change = after-paired["dispatch"]
    # The two solutions share all shedding and artificial variables, so only variable offer cost can differ.
    cost = change.values @ offers.price.values / 4.
    close(cost, np.zeros(len(demand)), "paired objective")
    affected = (change.abs().max(axis=1) > replay.TOL) | (diff.abs().max(axis=1) > replay.TOL)
    maximum = diff.abs().stack().idxmax()
    result = {
        "original_max_residual_mw": certify(case, market, capacity),
        "paired_max_residual_mw": certify(paired, market, capacity),
        "max_abs_objective_difference_eur": float(abs(cost).max()),
        "alternative_quarters": int(affected.sum()),
        "changed_foreign_offer_quarters": int((change.abs() > replay.TOL).values.sum()),
        "changed_corridor_quarters": int((diff.abs() > replay.TOL).values.sum()),
        "max_abs_foreign_dispatch_difference_mw": float(change.abs().values.max()),
        "max_abs_trade_difference_mw": float(diff.abs().values.max()),
        "largest_trade_change": {"utc_start": maximum[0].isoformat(), "corridor": maximum[1]} if affected.any() else None,
    }
    return paired, result


def compare(first, second, output, data=Path("data"), reference=replay.REFERENCE, root=replay.ROOT):
    if first.samefile(second) or output.exists():
        raise ValueError("Require two separate runs and a fresh output")
    report, times_a, profiles = load(first)
    repeat, times_b, _ = load(second)
    if (repeat != report or report["march_comparison_sha256"] != _sha256(reference/"comparison.json")
            or report["march_comparison_sha256"] != json.loads(replay.PROOF.read_bytes())["march_comparison_sha256"]):
        raise ValueError("Unmatched Swiss replays or market inputs")
    market = replay.inputs(reference)
    measurements, _, proof = replay.collect(root)
    observations = _panel(replay.verified_archive(reference, data), reference, json.loads((reference/"comparison.json").read_bytes()))
    prices = replay.swiss_price(reference)
    aggregate = observations[2][("CH", "Nuclear")].resample("h").mean()
    if (report["unit_inventory"] != proof["additional"] or
            replay._scores(measurements.loc[replay.HOURS].sum(axis=1), aggregate) != report["observed_nuclear_comparison_mw"]):
        raise ValueError("Changed Swiss unit evidence or national series")
    report.update(seconds=[times_a, times_b], unit_receipt_sha256=proof["receipt_sha256"],
                  identical_files_and_scores=True, fixed_swiss_schedules=4*len(replay.CLOCK))
    control = None
    for case, metrics in report["cases"].items():
        solution = replay.read_tables(first/case, metrics["files"])
        available = replay.case_inputs(market, profiles[case])
        if case == "reference":
            control = solution
            if _control(reference/"joint", control) != report["control_differences"]:
                raise ValueError("Control no longer agrees with archived market")
        results = replay.evaluate(solution, market, available, observations, prices, measurements, profiles[case])
        if metrics != {**results, "files": metrics["files"]}:
            raise ValueError("Changed reported Swiss scores")
        paired, diagnostics = isolate(control, solution, market, available)
        isolated = replay.evaluate(paired, market, available, observations, prices, measurements, profiles[case])
        if (isolated["swiss"] != results["swiss"] or isolated["free_exchanges"] != report["cases"]["reference"]["free_exchanges"]
                or results["price_eur_per_mwh"] != report["cases"]["reference"]["price_eur_per_mwh"]
                or results["spread_eur_per_mwh"] != report["cases"]["reference"]["spread_eur_per_mwh"]):
            raise ValueError("Different Swiss results, price panel, spreads or fixed exchange score")
        metrics["isolation"] = {**diagnostics, "generation": isolated["generation"],
                                "free_exchanges": isolated["free_exchanges"]}
        print(case, diagnostics["alternative_quarters"], flush=True)
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("first", "second", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--reference", type=Path, default=replay.REFERENCE)
    parser.add_argument("--root", type=Path, default=replay.ROOT)
    parser.add_argument("--data", type=Path, default=Path("data"))
    compare(**vars(parser.parse_args()))
