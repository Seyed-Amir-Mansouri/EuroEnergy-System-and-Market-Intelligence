"""Evaluate the existing Gösgen restart assumptions on the March 47-area market."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import history
from euroenergy.french_nuclear_replay import PROOF, TABLES, audit, clear, score
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE, inputs, verified_archive
from euroenergy.nordic_validation import _control, _panel
from euroenergy.sources import _sha256
from euroenergy.swiss_unit_inventory import EIC, GOSGEN, ROOT, collect
from euroenergy.zonal_comparison import _scores


OFFER = "CH/Nuclear"
HOURS = CLOCK[::4]
CASES = ("reference", "notice", "fixed_ramp", "monthly_energy")
TOL = 1e-6


def additions():
    fixed = history._linear_gosgen_recovery_mw(CLOCK, history.GOSGEN_ASSUMED_RAMP_HOURS)
    known = history._swiss_auction_cutoffs(CLOCK) >= history.GOSGEN_NOTICE
    return pd.DataFrame({"reference": 0., "notice": fixed.where(known, 0.), "fixed_ramp": fixed,
                         "monthly_energy": history._gosgen_recovery_mw(CLOCK)}, index=CLOCK)


def verify_additions(profiles):
    """Check all ramps using independently integrated piecewise-linear power."""
    if not profiles.index.equals(CLOCK) or tuple(profiles) != CASES:
        raise ValueError("Unexpected Swiss profile clock or case order")
    start = pd.Timestamp("2026-03-23T12Z")
    end = pd.Timestamp("2026-03-31T22Z")
    quarter = pd.Timedelta(minutes=15)
    slots = pd.date_range(CLOCK[0], end, freq=quarter, inclusive="left")
    elapsed = (slots-start)/pd.Timedelta(hours=1)
    for name in CASES:
        duration = 2*((end-start)/pd.Timedelta(hours=1)-173520./1010.) if name == "monthly_energy" else 72.
        left = np.clip(np.asarray(elapsed), 0., duration)
        right = np.clip(np.asarray(elapsed)+0.25, 0., duration)
        above = np.clip(np.asarray(elapsed)+0.25-duration, 0., 0.25)
        mw = 1010.*((right-left)*(left+right)/(2*duration)+above)/0.25
        if name == "monthly_energy" and abs(mw.sum()/4-173520.) > TOL:
            raise ValueError("Monthly net output does not reconcile")
        if name == "reference":
            mw[:] = 0.
        elif name == "notice":
            # 23 March at 16:10 local is after the assumed 11:00 cutoff for delivery on 24 March.
            mw[slots < pd.Timestamp("2026-03-24T23Z")] = 0.
        if not np.allclose(mw[:len(CLOCK)], profiles[name], atol=TOL, rtol=0):
            raise ValueError("Unexpected recovery ramp, timing or energy")


def swiss_price(reference):
    data = pd.read_csv(reference/"joint/native_prices.csv", parse_dates=["utc_start", "utc_end"])
    subset = data.loc[data.area.eq("CH") & data.utc_start.ge(CLOCK[0])].set_index("utc_start", verify_integrity=True)
    subset = subset.sort_index()
    if (not subset.index.equals(HOURS) or not subset.native_minutes.eq(60).all()
            or not subset.unit.eq("EUR/MWh").all() or not subset.bidding_zone_eic.eq(EIC["CH"]).all()
            or not subset.utc_end.eq(HOURS+pd.Timedelta(hours=1)).all() or not np.isfinite(subset.value).all()):
        raise ValueError("Expected 168 native Swiss price observations")
    return subset.value


def case_inputs(market, addition):
    demand, offers, available, borders, lower, upper = market
    swiss = borders.index[borders.origin.eq("CH") | borders.destination.eq("CH")]
    if (set(swiss) != {"AT--CH", "CH--DE-LU", "CH--FR", "CH--IT-North"}
            or not borders.loc[swiss, "fixed_trade"].all() or not lower[swiss].equals(upper[swiss])
            or list(offers.index[offers.area.eq("CH") & offers.fuel.eq("Nuclear")]) != [OFFER]
            or not available[OFFER].eq(1753.73).all() or not addition.index.equals(demand.index)):
        raise ValueError("Unexpected Swiss offer or boundary schedules")
    adjusted = available.copy()
    adjusted[OFFER] += addition
    return adjusted


def hourly(series):
    if not series.index.equals(CLOCK) or not np.isfinite(series).all():
        raise ValueError("Require one finite value for each of the 672 quarters")
    return pd.Series(series.to_numpy().reshape(-1, 4).mean(axis=1), index=HOURS)


def evaluate(solution, market, available, observations, prices, measured, addition):
    result = audit(solution, market, available)
    summary = score(solution, market[1], observations, available)
    for key in ("price_eur_per_mwh", "spread_eur_per_mwh", "generation", "free_exchanges"):
        result[key] = summary[key]
    # The French helper also computes diagnostics for France. Keep the shared European fields only.
    for field in ("nuclear_dispatch_gwh", "france_net_export_gwh", "nuclear_offer_binding_quarters"):
        del result[field]
    local = solution["balance"].loc[lambda t: t.area.eq("CH")].set_index("utc_start", verify_integrity=True)
    dispatch = solution["dispatch"][OFFER]
    nuclear = measured.loc[HOURS].sum(axis=1, min_count=4)
    simulated = hourly(local.simulated_price_eur_per_mwh)
    aggregate = hourly(observations[2][("CH", "Nuclear")])
    result["swiss"] = {
        "price_eur_per_mwh": _scores(prices, simulated),
        "nuclear_mw": _scores(nuclear, hourly(dispatch)),
        "versus_public_power_nuclear_mw": _scores(aggregate, hourly(dispatch)),
        "gosgen_profile_mw": _scores(measured.loc[HOURS, GOSGEN], hourly(addition)),
        "nuclear_mwh": float(dispatch.sum()/4), "unserved_mwh": float(local.unserved_mw.sum()/4),
        "unserved_quarters": int((local.unserved_mw > TOL).sum()), "added_mwh": float(addition.sum()/4),
        "hours_output_above_offer": int((nuclear-hourly(available[OFFER]) > TOL).sum()),
    }
    return result


def run(output, *, data=Path("data"), reference=REFERENCE, root=ROOT):
    proof = json.loads(PROOF.read_bytes())["march_comparison_sha256"]
    if _sha256(reference/"comparison.json") != proof:
        raise ValueError("Different March market archive")
    output.mkdir(parents=True, exist_ok=False)
    market = inputs(reference)
    profiles = additions()
    verify_additions(profiles)
    profiles.to_csv(output/"profiles.csv", index_label="utc_start")
    report = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_development_only",
              "march_comparison_sha256": proof, "quarters": len(CLOCK), "areas": len(market[0].columns),
              "profile_sha256": _sha256(output/"profiles.csv"), "cases": {}}
    for case in CASES:
        available = case_inputs(market, profiles[case])
        solution, elapsed = clear(market, available)
        if case == "reference":
            report["control_differences"] = _control(reference/"joint", solution)
        folder = output / case
        folder.mkdir()
        hashes = {}
        for key in TABLES:
            path = folder / (key+".csv")
            solution[key].to_csv(path, index=key != "balance", index_label="utc_start")
            hashes[key] = _sha256(path)
        report["cases"][case] = {"seconds": elapsed, "files": hashes}
        print(case, round(elapsed, 2), flush=True)
    # Unit measurements and prices are opened only for evaluation after all four cases have cleared.
    measurements, _, evidence = collect(root)
    report["unit_inventory"] = evidence["additional"]
    prices = swiss_price(reference)
    obs = _panel(verified_archive(reference, data), reference, json.loads((reference/"comparison.json").read_bytes()))
    report["observed_nuclear_comparison_mw"] = _scores(measurements.loc[HOURS].sum(axis=1),
                                                       hourly(obs[2][("CH", "Nuclear")]))
    for case in CASES:
        solution = read_tables(output/case, report["cases"][case]["files"])
        available = case_inputs(market, profiles[case])
        result = evaluate(solution, market, available, obs, prices, measurements, profiles[case])
        report["cases"][case].update(result)
    with (output/"summary.json").open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")


def read_tables(folder, hashes):
    tables = {}
    for key in TABLES:
        path = folder / (key+".csv")
        if _sha256(path) != hashes[key]:
            raise ValueError("Changed restart experiment export")
        frame = pd.read_csv(path, parse_dates=["utc_start"], float_precision="round_trip")
        tables[key] = frame if key == "balance" else frame.set_index("utc_start", verify_integrity=True)
    return tables


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--data", type=Path, default=Path("data"))
    run(**vars(parser.parse_args()))
