"""Evaluate the effect of Greek demand sampling on the March development replay."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import greek_load_sources as greek
from euroenergy.entsoe_evidence import _values_digest
from euroenergy.french_nuclear_replay import PROOF, audit, clear
from euroenergy.history import _interpolate_load
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE, inputs, verified_archive
from euroenergy.nordic_validation import _control, _panel
from euroenergy.replay_integrity import _metrics
from euroenergy.sources import _sha256
from euroenergy.zonal_comparison import _price_metrics, _scores


BORDER = "BG--GR"
MISSING = pd.Timestamp("2026-03-29T01:00Z")
HOUR = CLOCK.floor("h") == MISSING


def alternatives(original, actual):
    """Preserve the control. Use one common interpolation before hourly aggregation."""
    if (not original.index.equals(CLOCK) or not actual.index.equals(CLOCK)
            or not np.isfinite(original).all() or actual.index[actual.isna()].tolist() != [MISSING]
            or not np.isfinite(actual.dropna()).all() or actual.lt(0.).any()):
        raise ValueError("Unexpected Greek demand or delivery clock")
    starts = actual.iloc[::4].reindex(CLOCK, method="ffill")
    if not np.allclose(original, _interpolate_load(starts), atol=1e-6, rtol=0):
        raise ValueError("The Greek control is not the sampled first quarter with the recorded gap")
    native = _interpolate_load(actual)
    averaged = native.groupby(CLOCK.floor("h")).transform("mean")
    if (native.isna().any() or not np.allclose(averaged.resample("h").sum(), native.resample("h").sum(),
                                               rtol=0, atol=1e-6)):
        raise ValueError("Changed Greek hourly energy")
    return {"reference": original.copy(), "hourly_mean": averaged, "native": native}


def with_load(original, load):
    demand, *rest = original
    if (not demand.index.equals(load.index) or "GR" not in demand
            or not np.isfinite(load).all() or load.lt(0.).any()):
        raise ValueError("Invalid replacement demand")
    return (demand.assign(GR=load), *rest)


def check_trade(trades, evidence, keep):
    """Compare market exchange with schedules. Use the meter only as a separate diagnostic."""
    if (not trades.index.equals(CLOCK) or not keep.index.equals(CLOCK) or keep.dtype != bool
            or not keep.any() or not np.isin(keep.to_numpy().reshape(-1, 4).sum(axis=1), (0, 4)).all()):
        raise ValueError("Compare only complete hours on the March clock")
    hourly = trades.loc[keep].resample("h")
    means = hourly.mean().loc[hourly.count().eq(4)]
    if not means.index.equals(CLOCK[keep.to_numpy()][::4]):
        raise ValueError("Only complete hours can be compared on the meter clock")
    return {"exchange_vs_schedule_mw": _scores(evidence["A09"].loc[keep], trades.loc[keep]),
            "hourly_exchange_vs_meter_mw": _scores(evidence["A11"].loc[means.index], means)}


def score(solution, offers, observations, evidence, keep):
    prices, pairs, generation, trades = observations
    simulated = solution["balance"].pivot(index="utc_start", columns="area", values="simulated_price_eur_per_mwh")
    supplied = solution["dispatch"].T.groupby([offers.country, offers.fuel]).sum().T
    result = _price_metrics(prices, simulated[prices.columns], pairs, keep)
    return {
        "quarters": result["quarters"], "price_eur_per_mwh": result["price_eur_per_mwh"],
        "spread_eur_per_mwh": result["spread_eur_per_mwh"], "greek_price_eur_per_mwh": result["by_zone"]["GR"],
        "generation": _metrics(supplied, generation, keep),
        "greek_generation": _metrics(supplied, generation.loc[:, generation.columns.get_level_values(0) == "GR"], keep),
        "free_exchanges": _metrics(solution["transfers"], trades, keep),
        "bg_gr_market_exchange": _metrics(solution["transfers"], trades[[BORDER]], keep),
        "bg_gr_official": check_trade(solution["transfers"][BORDER], evidence, keep),
    }


def run(data, reference, output):
    proof = json.loads(PROOF.read_bytes())["march_comparison_sha256"]
    if _sha256(reference / "comparison.json") != proof:
        raise ValueError("Use the audited March market archive")
    output.mkdir(parents=True, exist_ok=False)
    archive = verified_archive(reference, data)
    original = inputs(reference)
    borders = original[3]
    if (tuple(borders.loc[BORDER, ["origin", "destination"]]) != greek.LINK
            or borders.loc[BORDER, "fixed_trade"]):
        raise ValueError("Need a free BG to GR exchange")
    actual, source = greek.load(data)
    cases = alternatives(original[0].GR, actual)
    report = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_development_only",
              **greek.header(), "march_comparison_sha256": proof,
              "areas": len(original[0].columns), "corridors": len(borders), "load": source, "cases": {}}
    completed = {}
    for case, load in cases.items():
        market = with_load(original, load)
        available = market[2]
        solution, elapsed = clear(market, available)
        checks = audit(solution, market, available)
        if case == "reference":
            report["control_differences"] = _control(reference / "joint", solution)
        folder = output / case
        folder.mkdir()
        result = {k: checks[k] for k in ("max_balance_difference_mw", "unserved_mwh",
                                        "artificial_supply_mwh", "artificial_absorption_mwh")}
        result.update(seconds=elapsed, files={}, demand_sha256=_values_digest(load),
                      greek_demand_mwh=float(load.sum()/4), interpolated_inputs=4 if case == "reference" else 1,
                      affected_quarters=1 if case == "native" else 4,
                      demand_mae_observed_mw=float((load-actual).abs().mean()))
        for key, frame in solution.items():
            path = folder / (key+".csv")
            frame.to_csv(path, index=key != "balance", index_label="utc_start")
            result["files"][key] = _sha256(path)
        completed[case] = solution
        report["cases"][case] = result
        print(case, round(elapsed, 2), round(result["greek_demand_mwh"], 2), flush=True)
    evidence, receipts = greek.exchange(data)
    report["exchange_documents"] = receipts
    observations = _panel(archive, reference, json.loads((reference / "comparison.json").read_bytes()))
    report["bg_gr_schedule_vs_meter_mw"] = _scores(evidence["A11"], evidence["A09"].resample("h").mean())
    report["bg_gr_archive_vs_schedule_mw"] = _scores(evidence["A09"], observations[3][BORDER])
    for case, solution in completed.items():
        for label, keep in (("all", pd.Series(True, index=CLOCK)), ("complete_hours", pd.Series(~HOUR, index=CLOCK))):
            report["cases"][case][label] = score(solution, original[1], observations, evidence, keep)
    with (output / "summary.json").open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
