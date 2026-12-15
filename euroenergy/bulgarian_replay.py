"""March development replay of Bulgarian transfer limits with generation and demand inputs fixed."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from euroenergy import bulgarian_capacity as capacity
from euroenergy.french_nuclear_replay import PROOF, audit, clear
from euroenergy.greek_load_replay import score
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE, inputs, verified_archive
from euroenergy.nordic_validation import _control, _panel
from euroenergy.sources import _sha256
from euroenergy.trade_ranges import TradeRanges


CASES = {"reference": (), "greece": ("BG--GR",), "romania": ("BG--RO",), "both": ("BG--GR", "BG--RO")}


def apply(original, limits, case, *, clock=CLOCK):
    if case not in CASES or set(limits) != set(CASES["both"]):
        raise ValueError("Invalid Bulgarian capacity case")
    demand, offers, available, borders, lo, hi = original
    lower, upper = lo.copy(), hi.copy()
    for name in CASES[case]:
        values = limits[name]
        border = borders.loc[name]
        if (border.fixed_trade or (border.origin+"--"+border.destination) != name
                or not values.index.equals(clock) or not lower.index.equals(clock) or not upper.index.equals(clock)
                or list(values) != ["lower", "upper"] or not np.isfinite(values.values).all()
                or (values.lower > values.upper).any()):
            raise ValueError("Unexpected Bulgaria border, time or limit")
        lower[name], upper[name] = values.lower, values.upper
    return demand, offers, available, borders, lower, upper


def minimum_gross(market, solution, *, clock=CLOCK):
    """Solve using market quantities only. No schedule observations enter this second stage."""
    demand, offers, available, borders, lower, upper = market
    for table in (demand, available, lower, upper, solution["dispatch"], solution["transfers"]):
        if not table.index.equals(clock):
            raise ValueError("Inconsistent rerouting clock")
    model = TradeRanges(demand.columns, offers, borders)

    def area(name):
        return solution["balance"].pivot(index="utc_start", columns="area", values=name).loc[clock, demand.columns]

    needs = demand-area("unserved_mw")-area("unmodelled_generation_mw")+area("unmodelled_absorption_mw")
    columns = np.arange(len(borders))
    targets = np.zeros(len(borders))
    data = [frame.to_numpy(dtype=float) for frame in (
        area("simulated_price_eur_per_mwh"), solution["dispatch"], available, solution["transfers"], lower, upper, needs)]
    flows = []
    for prices, *args in zip(*data, strict=True):
        model.certify(prices, *args)
        flow = model.minimum_deviation(*args, columns, targets, redispatch=False)
        if np.abs(flow).sum() > np.abs(args[2]).sum()+1e-6:
            raise ValueError("Secondary solve increased gross trading")
        flows.append(flow)
    return pd.DataFrame(flows, columns=borders.index, index=clock)


def run(data, reference, output):
    if output.exists():
        raise FileExistsError("Use a new directory for the Bulgarian experiment")
    proof = json.loads(PROOF.read_bytes())["march_comparison_sha256"]
    if _sha256(reference / "comparison.json") != proof:
        raise ValueError("Unexpected March replay")
    archive = verified_archive(reference, data)
    original = inputs(reference)
    values, capture = capacity.read(data)
    limits = capacity.bounds(values)
    output.mkdir(parents=True, exist_ok=False)
    report = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_development_only",
              "march_comparison_sha256": proof, "inputs": capture, "cases": {}}
    solutions = {}
    for case in CASES:
        market = apply(original, limits, case)
        solution, elapsed = clear(market, market[2])
        if case == "reference":
            report["control_differences"] = _control(reference / "joint", solution)
        start = perf_counter()
        secondary = minimum_gross(market, solution)
        timing = perf_counter()-start
        result = {"changed": list(CASES[case]), "clear_seconds": elapsed, "reroute_seconds": timing, "files": {}}
        solutions[case] = {"primary": solution, "minimum_gross": {**solution, "transfers": secondary}}
        for label, dispatch in solutions[case].items():
            checks = audit(dispatch, market, market[2])
            result[label] = {k: checks[k] for k in ("max_balance_difference_mw", "unserved_mwh",
                                                    "artificial_supply_mwh", "artificial_absorption_mwh")}
        folder = output / case
        folder.mkdir()
        for name, frame in {**solution, "minimum_gross": secondary}.items():
            path = folder / (name+".csv")
            frame.to_csv(path, index=name != "balance", index_label="utc_start", lineterminator="\n")
            result["files"][name] = _sha256(path)
        report["cases"][case] = result
        print(case, round(elapsed, 2), round(timing, 2), flush=True)

    # Read historical outcomes only for verification and scoring, after all market solutions.
    from euroenergy.balkan_validation import comparison, trade_score

    targets, report["evidence"] = comparison(data, values, limits)
    observations = _panel(archive, reference, json.loads((reference / "comparison.json").read_bytes()))
    keep = pd.Series(True, index=CLOCK)
    pair = {k: targets[k, "BG", "GR"] for k in ("A09", "A11")}
    for case, alternatives in solutions.items():
        for label, solution in alternatives.items():
            results = score(solution, original[1], observations, pair, keep)
            results["regional"] = trade_score(solution["transfers"], targets)
            report["cases"][case][label].update(results)
    with (output / "summary.json").open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
