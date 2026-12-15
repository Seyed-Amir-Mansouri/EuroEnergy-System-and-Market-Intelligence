"""Re-clear the March development week with only the French nuclear offer ceiling changed."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from euroenergy.clearing import Market
from euroenergy.french_independent import save
from euroenergy.french_nuclear import METHODS, prepare
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE, inputs, verified_archive
from euroenergy.nordic_validation import _control, _panel
from euroenergy.replay_integrity import _metrics
from euroenergy.sources import _sha256
from euroenergy.zonal_comparison import _price_metrics, _scores


PROOF = Path("docs/benchmarks/march-2026-nordic-domain.json")
OFFER = "FR/Nuclear"
CASES = ("reference", *METHODS)
TABLES = ("balance", "dispatch", "transfers")


def capacity(original, limits):
    if (not limits.index.equals(CLOCK) or not original.index.equals(CLOCK)
            or not np.isfinite(limits).all() or limits.min() < 0 or OFFER not in original):
        raise ValueError("Invalid nuclear availability series")
    modified = original.copy()
    modified[OFFER] = np.minimum(original[OFFER].values, limits.values)
    return modified


def clear(market_inputs, available, *, clock=CLOCK, external_imports=None):
    demand, offers, _, borders, lower, upper = market_inputs
    if not all(table.index.equals(clock) for table in (demand, available, lower, upper)):
        raise ValueError("Unmatched market clearing clocks")
    if external_imports is not None and (not external_imports.index.equals(clock)
                                         or not external_imports.columns.equals(demand.columns)):
        raise ValueError("Unmatched external net import panel")
    market = Market(demand.columns, offers, borders)
    balances, outputs, trades = [], [], []
    start = perf_counter()
    for i, t in enumerate(clock):
        trade = None if external_imports is None else external_imports.iloc[i]
        outcome = market.clear(demand.values[i], available.values[i], lower.values[i], upper.values[i],
                               external_net_import_mw=trade)
        balances.append(outcome.areas.assign(utc_start=t).reset_index())
        outputs.append(outcome.dispatch.reindex(offers.index).values)
        trades.append(outcome.exchanges.reindex(borders.index).values)
    return {"balance": pd.concat(balances, ignore_index=True),
            "dispatch": pd.DataFrame(outputs, index=clock, columns=offers.index),
            "transfers": pd.DataFrame(trades, index=clock, columns=borders.index)}, perf_counter() - start


def audit(solution, market_inputs, available, *, clock=CLOCK, external_imports=None):
    demand, offers, _, borders, lower, upper = market_inputs
    gen, trades = solution["dispatch"], solution["transfers"]
    for frame, expected in ((gen, available), (trades, lower)):
        if (not frame.columns.equals(expected.columns) or not frame.index.equals(expected.index)
                or not np.isfinite(frame.values).all()):
            raise ValueError("Changed dispatch clock, offers or exchange panel")
    if (gen.values.min() < -1e-5 or (gen - available).values.max() > 1e-5
            or (lower - trades).values.max() > 1e-5 or (trades - upper).values.max() > 1e-5):
        raise ValueError("Nuclear case changed a market limit")

    def wide(key):
        frame = solution["balance"].pivot(index="utc_start", columns="area", values=key)
        if not frame.index.equals(clock) or set(frame) != set(demand) or not np.isfinite(frame.values).all():
            raise ValueError("Different market coverage")
        return frame[demand.columns]

    shed, artificial, absorbed = (wide(k) for k in ("unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw"))
    supplied = gen.T.groupby(offers.area).sum().T.reindex(columns=demand.columns, fill_value=0.)
    exports = trades.T.groupby(borders.origin).sum().T.reindex(columns=demand.columns, fill_value=0.)
    exports -= trades.T.groupby(borders.destination).sum().T.reindex(columns=demand.columns, fill_value=0.)
    if external_imports is not None:
        if (not external_imports.index.equals(clock) or not external_imports.columns.equals(demand.columns)
                or not np.array_equal(external_imports, wide("external_net_import_mw"))):
            raise ValueError("Changed external trade, delivery times or geography")
        supplied = supplied + external_imports
    elif "external_net_import_mw" in solution["balance"]:
        raise ValueError("Unexpected external trade in the baseline")
    residual = float((supplied - demand - exports + shed + artificial - absorbed).abs().values.max())
    if (residual > 1e-5 or not np.allclose(demand, wide("demand_mw"), atol=1e-5, rtol=0)
            or min(x.values.min() for x in (shed, artificial, absorbed)) < -1e-5
            or (shed - demand).values.max() > 1e-5):
        raise ValueError("Unreconciled market balances")
    return {
        "max_balance_difference_mw": residual, "unserved_mwh": float(shed.values.sum()/4),
        "artificial_supply_mwh": float(artificial.values.sum()/4), "artificial_absorption_mwh": float(absorbed.values.sum()/4),
        "nuclear_dispatch_gwh": float(gen[OFFER].sum()/4000), "france_net_export_gwh": float(exports.FR.sum()/4000),
        "nuclear_offer_binding_quarters": int((gen[OFFER] - available[OFFER]).abs().lt(1e-5).sum()),
    }


def score(solution, offers, observations, available, *, clock=CLOCK):
    prices, pairs, generation, trades = observations
    keep = pd.Series(True, index=clock)
    simulated = solution["balance"].pivot(index="utc_start", columns="area", values="simulated_price_eur_per_mwh")
    supplied = solution["dispatch"].T.groupby([offers.country, offers.fuel]).sum().T
    result = _price_metrics(prices, simulated[prices.columns], pairs, keep)
    french = generation[("FR", "Nuclear")]
    corridors = [k for k in trades if "FR" in k.split("--")]
    if not np.isfinite(french).all() or not corridors:
        raise ValueError("Missing French production or trade evidence")
    excess = (french - available[OFFER]).clip(lower=0.)
    return {
        "price_eur_per_mwh": result["price_eur_per_mwh"], "spread_eur_per_mwh": result["spread_eur_per_mwh"],
        "fr_price_eur_per_mwh": result["by_zone"]["FR"],
        "generation": _metrics(supplied, generation, keep),
        "free_exchanges": _metrics(solution["transfers"], trades, keep),
        "france_free_exchanges": _metrics(solution["transfers"], trades[corridors], keep),
        "france_nuclear": _scores(french, supplied[("FR", "Nuclear")]),
        "quarters_reported_above_offer": int(excess.gt(1e-5).sum()),
        "maximum_reported_excess_mw": float(excess.max()),
        "reported_excess_gwh": float(excess.sum()/4000),
    }


def run(data, links, reference, output):
    proof = json.loads(PROOF.read_bytes())["march_comparison_sha256"]
    if _sha256(reference / "comparison.json") != proof:
        raise ValueError("Different March market archive")
    output.mkdir(parents=True, exist_ok=False)
    totals, evidence = prepare(data / "raw/entsoe", links, output)
    archive = verified_archive(reference, data)
    market_inputs = inputs(reference)
    _, offers, original, _, _, _ = market_inputs
    if (list(offers.index[offers.area.eq("FR") & offers.fuel.eq("Nuclear")]) != [OFFER]
            or original[OFFER].nunique() != 1):
        raise ValueError("Expected one constant French nuclear offer")
    report = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_development_only",
              "march_comparison_sha256": proof, "inputs": evidence,
              "reference_capacity_mw": float(original[OFFER].iloc[0]), "cases": {}}
    completed = {}
    for case in CASES:
        available = original if case == "reference" else capacity(original, totals[case])
        solution, elapsed = clear(market_inputs, available)
        result = audit(solution, market_inputs, available)
        if case == "reference":
            report["control_differences"] = _control(reference / "joint", solution)
        folder = output / case
        folder.mkdir()
        result.update(seconds=elapsed, files={})
        for key, frame in solution.items():
            path = folder / (key + ".csv")
            frame.to_csv(path, index=key != "balance", index_label="utc_start")
            result["files"][key] = _sha256(path)
        completed[case] = (solution, available)
        report["cases"][case] = result
        print(case, round(elapsed, 2), round(result["nuclear_dispatch_gwh"], 2), flush=True)
    # No observed prices, measured generation or exchange scores are passed to clearing.
    observations = _panel(archive, reference, json.loads((reference / "comparison.json").read_bytes()))
    for case, (solution, available) in completed.items():
        result = score(solution, offers, observations, available)
        report["cases"][case].update(result)
        print(case, result["france_nuclear"]["mae"], result["price_eur_per_mwh"]["mae"], flush=True)
    save(output / "summary.json", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--links", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
