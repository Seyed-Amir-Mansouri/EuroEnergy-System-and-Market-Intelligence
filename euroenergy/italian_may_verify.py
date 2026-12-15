"""Independently verify repeated May market, schedule and signed meter exports."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.french_nuclear_replay import TABLES
from euroenergy.italian_generation_grid import GRID_SHA
from euroenergy.italian_generation_verify import verify_grid_exports
from euroenergy.italian_market import ZONES, internal_pairs
from euroenergy.italian_may_replay import ALLOCATION_PIN, decision, meters, save
from euroenergy.italian_validation_plan import STUDY, may_inputs
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import read_registry


def check_prices(path, recorded, actual, pairs):
    balances = pd.read_csv(path, parse_dates=["utc_start"])
    prices = balances.pivot(index="utc_start", columns="area", values="simulated_price_eur_per_mwh")
    if not prices.index.equals(actual.index) or prices.shape != (672, 47) or len(actual.columns) != 38:
        raise ValueError("Unexpected European coverage")
    difference = prices[actual.columns]-actual
    for metrics, zones, spreads in ((recorded, list(actual), pairs),
                                    (recorded["italy"], list(ZONES), [(a, b) for a, b in pairs if a in ZONES])):
        for field, errors in (("price_eur_per_mwh", difference[zones].to_numpy()),
                              ("spread_eur_per_mwh", np.array([difference[a]-difference[b] for a, b in spreads]))):
            score = metrics[field]
            if (not np.isfinite(errors).all() or errors.size != score["count"] or not np.isclose(
                    np.abs(errors).mean(), score["mae"], atol=1e-7, rtol=0)):
                raise ValueError(f"Different independent {field}")


def check_balance(path, recorded, clock):
    frame = pd.read_csv(path, parse_dates=["utc_start"])
    result = {}
    for metric, field in (("unserved_mwh", "unserved_mw"), ("artificial_supply_mwh", "unmodelled_generation_mw"),
                          ("artificial_absorption_mwh", "unmodelled_absorption_mw")):
        mw = frame.pivot(index="utc_start", columns="area", values=field)
        if (not mw.index.equals(clock) or mw.shape != (672, 47) or not np.isfinite(mw).all().all()
                or mw.min().min() < -1e-6 or not np.isclose(mw.sum().sum()/4, recorded[metric], atol=1e-6, rtol=0)):
            raise ValueError(f"Different market energy total for {metric}")
        result[metric] = {area: {"quarters": int(mw[area].gt(1e-6).sum()), "mwh": float(mw[area].sum()/4)}
                          for area in mw if mw[area].max() > 1e-6}
    return result


def verify(first, second, reference, output, data=Path("data")):
    if first.resolve() == second.resolve():
        raise ValueError("Require two separate validation runs")
    plan, loader, pin = may_inputs()
    span = plan["windows"]["may"]
    full = pd.date_range(span["calibration_start"], span["end_exclusive"], freq="15min", inclusive="left")
    clock = full[672:]
    prices = loader(data, full, clock[0]).prices.loc[clock]
    pairs = internal_pairs(read_registry(data/"local"/STUDY/"may/IT.json")[0])
    observations, sources = meters(data/"raw/terna", pairs, clock)
    comparison = json.loads((reference/"comparison.json").read_bytes())
    spreads = comparison["domestic_spreads"]
    if (comparison["frozen_plan"]["sha256"] != pin or comparison["frozen_plan"]["window"] != "may"
            or spreads != plan["internal_spreads"] or len(pairs) != 7
            or [list(p) for p in pairs] != [p for p in spreads if p[0] in ZONES]
            or set(prices) != set(comparison["observed_zones"]) or set(prices) != set(plan["observed_zones"])):
        raise ValueError("Invalid comparison panel")
    previous, hashes, times, energy = None, [], [], {}
    for folder in (first, second):
        report = json.loads((folder/"validation.json").read_bytes())
        hashes.append(_sha256(folder/"validation.json"))
        if (report["window"] != span or report["forecast_eligible"] is not False
                or report["plan_sha256"] != pin or report["allocation_sha256"] != ALLOCATION_PIN
                or report["grid_proof_sha256"] != GRID_SHA or report["validation_sources"] != sources
                or report["comparison_sha256"] != _sha256(reference/"comparison.json")
                or (report["areas"], report["corridors"], report["quarters"]) != (47, 92, 672)
                or list(report["cases"]) != plan["comparison"]["cases"]
                or decision(report["cases"]) != report["decision"]
                or max(report["control_differences"].values()) > 1e-6):
            raise ValueError("Changed independent experiment or control")
        times.append({})
        for name, row in report["cases"].items():
            market = folder/name
            runtime = {"market": row.pop("solve_seconds"), "grid": row["grid"].pop("solve_seconds")}
            if (not np.isfinite(list(runtime.values())).all() or min(runtime.values()) <= 0
                    or row["files"] != {key: _sha256(market/(key+".csv")) for key in TABLES}):
                raise ValueError("Changed market file or invalid runtime")
            times[-1][name] = runtime
            check_prices(market/"balance.csv", row, prices, spreads)
            energy[name] = check_balance(market/"balance.csv", row, clock)
            verify_grid_exports(market/"regional", market, row["grid"], observations, pairs, clock)
        if previous is not None and report != previous:
            raise ValueError("Results differ between repeated May replays")
        previous = report
    count = len(plan["comparison"]["cases"])
    save(output, {"schema_version": 1, "plan_sha256": pin, "forecast_eligible": False, "validation_sha256": hashes,
                  "identical_market_csv": len(TABLES)*count, "identical_grid_csv": 2*count,
                  "rechecked_per_run": {"price": prices.size*count, "spread": len(spreads)*len(clock)*count,
                                        "schedule": len(pairs)*len(clock)*count, "meter": len(pairs)*len(clock)*count},
                  "seconds": times, "energy_by_area": energy, "decision": previous["decision"]})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("first", "second", "reference", "output"):
        parser.add_argument("--"+key, type=Path, required=True)
    verify(**vars(parser.parse_args()))
