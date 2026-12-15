"""Independently re-clear the two frozen historical G02 transport controls."""

import argparse
from dataclasses import replace
from pathlib import Path
from time import perf_counter

import numpy as np

from euroenergy.clearing import Market
from euroenergy.european_evidence import CASES
from euroenergy.price_drivers import PRICE
from euroenergy.replay_integrity import TOLERANCE_MW as TOL
from euroenergy.validation_archive import write
from scripts.formation_balance import mapped_columns, reconcile
from scripts.formation_inputs import BASE, WEEKS, load
from scripts.verify_foundation import require


FIELDS = (PRICE, "generation_mw", "simulated_exchange_mw", "unserved_mw",
          "unmodelled_generation_mw", "unmodelled_absorption_mw", "balance_residual_mw")


def clear(replay):
    """Use only the demand, supply curve and trade bounds in the linear program."""
    r, v = replay, replay.values
    start = perf_counter()
    market = Market(r.areas, r.offers.assign(price=0.), r.links)
    result = {k: [] for k in FIELDS}
    for t, stamp in enumerate(r.clock):
        try:
            outcome = market.clear(v["demand_mw"][t], v["available_mw"][t], v["lower_mw"][t],
                                   v["upper_mw"][t], offer_prices=v["price"][t])
        except ValueError as exc:
            raise ValueError(f"{r.week}/{r.case} at {stamp}: {exc}") from exc
        for field in result:
            if field == "generation_mw":
                series = outcome.dispatch
            elif field == "simulated_exchange_mw":
                series = outcome.exchanges
            else:
                series = outcome.areas[field]
            result[field].append(series.to_numpy())
    outputs = {k: np.stack(vectors) for k, vectors in result.items()}
    elapsed = perf_counter()-start
    require(all(np.isfinite(arr).all() for arr in outputs.values()), "Non-finite solution")
    idx = mapped_columns(r.areas, r.comparison["observed_zones"])
    return replace(r, values=v | outputs, simulated=outputs[PRICE][:, idx]), elapsed


def compare(reference, solved):
    require(reference.clock.equals(solved.clock) and reference.areas.equals(solved.areas)
            and reference.offers.equals(solved.offers) and reference.links.equals(solved.links)
            and reference.fingerprint == solved.fingerprint and reference.case == solved.case,
            "Mismatched control geometry")
    errors = {}
    for key, source in reference.values.items():
        result = solved.values[key]
        require(source.shape == result.shape, f"Wrong dimensions for {key}")
        if key in FIELDS:
            delta = float(np.max(np.abs(source-result)))
            require(delta <= (1e-8 if key == PRICE else TOL), f"Different cleared {key}: {delta}")
            errors[key] = delta
        else:
            require(np.array_equal(source, result), f"Changed input {key}")
    require(np.allclose(reference.simulated, solved.simulated, atol=1e-8, rtol=0), "Price panel mismatch")
    balance = reconcile(solved)
    return dict(maximum_absolute_differences=errors, comparison_sha256=reference.fingerprint,
                quarters=len(reference.clock), areas=len(reference.areas), offers=len(reference.offers),
                corridors=len(reference.links), energy=balance["total"])


def run(base):
    weeks = {}
    for week in WEEKS:
        weeks[week] = {}
        for case in CASES:
            source = load(week, case, base)
            solved, elapsed = clear(source)
            report = compare(source, solved)
            print(week, case, round(elapsed, 2), "s", report["maximum_absolute_differences"][PRICE], flush=True)
            weeks[week][case] = dict(report, clearing_seconds=elapsed)
    return dict(schema_version=1, use="historical_control_reproduction_only", weeks=weeks,
                timing="Wall seconds for construction and quarter-hour solves, excluding file I/O and scoring")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=BASE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = run(args.base)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    write(args.output, data)
