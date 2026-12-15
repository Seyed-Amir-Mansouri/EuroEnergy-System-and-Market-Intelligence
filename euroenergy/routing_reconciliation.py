"""Cross-check both June diagnostic runs and identify shortfalls forced by fixed trades and offer bounds."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.history import _series_frame
from euroenergy.nordic_replay import verified_archive
from euroenergy.routing_diagnostic import KEYS
from euroenergy.routing_plan import PLAN_DIGEST
from euroenergy.sources import _sha256


def trade_changes(before, after, borders):
    if (not before.index.equals(after.index) or not before.columns.equals(after.columns)
            or not before.columns.equals(borders.index)
            or not np.isfinite(before.values).all() or not np.isfinite(after.values).all()):
        raise ValueError("Inconsistent transfers or metadata")
    change = after-before
    sent = change.T.groupby(borders.origin).sum().T
    received = change.T.groupby(borders.destination).sum().T
    residual = sent.subtract(received, fill_value=0.).abs()
    fixed = change.loc[:, borders.fixed_trade]
    gross = before.abs().sum(axis=1)-after.abs().sum(axis=1)
    if (residual.values.max() > 1e-5 or (not fixed.empty and fixed.abs().values.max() > 1e-5)
            or gross.min() < -1e-5):
        raise ValueError("Rerouting changed a net position, fixed trade or increased gross trading")
    return {"max_net_position_change_mw": float(residual.values.max()),
            "max_fixed_trade_change_mw": float(fixed.abs().values.max()) if not fixed.empty else 0.,
            "quarters_with_reduced_gross_trade": int(gross.gt(1e-5).sum()),
            "gross_reduction_mwh": float(gross.sum()/4)}


def shortfalls(balance, available, trades, borders):
    """Fixed exchanges imply a local lower bound on unmet demand even at maximum available generation."""
    rows = {}
    for area in sorted(balance.loc[balance.unserved_mw.gt(1e-5), "area"].unique()):
        local = balance.loc[balance.area.eq(area)].set_index("utc_start", verify_integrity=True).sort_index()
        subset = borders.loc[borders.origin.eq(area) | borders.destination.eq(area)]
        if (not subset.fixed_trade.all() or not local.index.equals(trades.index)
                or not local.index.equals(available.index)):
            raise ValueError("Area is not isolated by fixed exchanges on the complete clock")
        directions = subset.destination.eq(area).astype(int)-subset.origin.eq(area).astype(int)
        imports = trades[subset.index] @ directions
        bound = (local.demand_mw-available[area]-imports).clip(lower=0.)
        if not np.allclose(local.unserved_mw, bound, atol=1e-5, rtol=0):
            raise ValueError("Offer bounds and fixed imports do not explain all local unserved demand")
        rows[area] = {"fixed_corridors": list(subset.index), "quarters": int(bound.gt(1e-5).sum()),
                      "max_mw": float(bound.max()), "bound_mwh": float(bound.sum()/4),
                      "unserved_mwh": float(local.unserved_mw.sum()/4)}
    return rows


def ireland(archive, clock, offers, available):
    record = json.loads((archive / "public_power/IE.json").read_bytes())
    all_times = pd.date_range(clock[0]-pd.Timedelta(days=7), periods=1344, freq="15min")
    values, minutes = _series_frame(record, {r["name"]: r["data"] for r in record["production_types"]}, all_times)
    if minutes != 30 or not clock.equals(all_times[672:]):
        raise ValueError("Invalid Irish load and production clock")
    out = {}
    for fuel in ("Fossil gas", "Fossil oil", "Fossil peat"):
        reported = values[fuel]
        names = offers.index[offers.area.eq("IE") & offers.fuel.eq(fuel)]
        offer = available[names].sum(axis=1)
        if reported.isna().any() or not np.isfinite(offer).all():
            raise ValueError("Incomplete Irish production")
        extra = (reported.loc[clock]-offer).clip(lower=0.)
        out[fuel] = {"calibration_peak_mw": float(reported.iloc[:672].max()),
                     "replay_peak_mw": float(reported.loc[clock].max()), "offer_count": len(names),
                     "offer_peak_mw": float(offer.max()), "reported_above_offer_mwh": float(extra.sum()/4)}
    return out


def delta(first, second):
    result = {}
    for key in KEYS:
        a, b = first[key], second[key]
        if a["count"] != b["count"]:
            raise ValueError("Different paired sample sizes")
        field = "mae_mw" if "mae_mw" in a else "mae"
        result[key] = b[field]-a[field]
    return result


def run(reference, runs, output, data=Path("data")):
    if len(runs) != 2 or runs[0].resolve() == runs[1].resolve():
        raise ValueError("Supply two different market runs")
    first = runs[0] / "partial-diagnostic.json"
    if first.read_bytes() != (runs[1] / first.name).read_bytes():
        raise ValueError("Market diagnostics do not reproduce")
    report = json.loads(first.read_bytes())
    if (report["purpose"] != "partial_geography_diagnostic_only" or report["qualifies_for_replication"] is not False
            or report["source_plan_sha256"] != PLAN_DIGEST or report["forecast_eligible"] is not False):
        raise ValueError("Changed scope of historical diagnostic")
    archive = verified_archive(reference, data, window="june")
    joint = reference / "joint"

    def read(name):
        if _sha256(joint/name) != report["controls"]["joint"]["sha256"][name]:
            raise ValueError("Changed market reference")
        return pd.read_csv(joint/name, parse_dates=["utc_start"])

    borders = read("border_exchanges.csv")[["border", "origin", "destination", "fixed_trade"]]
    borders = borders.drop_duplicates().set_index("border", verify_integrity=True)
    records = read("generation_dispatch.csv")
    offers = records[["offer", "area", "fuel"]].drop_duplicates().set_index("offer", verify_integrity=True)
    available = records.pivot(index="utc_start", columns="offer", values="available_mw")
    supply = available.T.groupby(offers.area).sum().T
    out = {"schema_version": 1, "forecast_eligible": False, "qualifies_for_replication": False,
           "market_sha256": _sha256(first), "verified_export_pairs": 0, "source_plan_sha256": PLAN_DIGEST,
           "irish_generation": ireland(archive, available.index, offers, available), "cases": {}}
    for case, values in report["cases"].items():
        if set(values["files"]) != {"balance", "dispatch", "transfers", "minimum_gross"}:
            raise ValueError("Missing or unexpected June output")
        for key, expected in values["files"].items():
            if any(_sha256(run / case / (key+".csv")) != expected for run in runs):
                raise ValueError("June dispatch bytes differ from the repeated solve")
            out["verified_export_pairs"] += 1
        times = [json.loads((run / case / "runtime.json").read_bytes()) for run in runs]
        if any(set(row) != {"clear_seconds", "minimum_gross_seconds"}
               or any(not np.isfinite(v) or v <= 0 for v in row.values()) for row in times):
            raise ValueError("Invalid timing record")
        folder = runs[0] / case
        balance = pd.read_csv(folder/"balance.csv", parse_dates=["utc_start"])
        primary, alternative = [pd.read_csv(folder/name, parse_dates=["utc_start"], index_col="utc_start")
                                for name in ("transfers.csv", "minimum_gross.csv")]
        result = {"runtimes": times, "trade_changes": trade_changes(primary, alternative, borders),
                  "fixed_exchange_shortfalls": shortfalls(balance, supply, primary, borders)}
        for scope in ("all", "common_without_diagnostics"):
            result[scope] = {"minimum_gross_minus_primary_mae": delta(values["primary"][scope],
                                                                      values["minimum_gross"][scope])}
            if case == "reference":
                result[scope]["joint_minus_national_mae"] = delta(report["national"][scope], values["primary"][scope])
            else:
                for label in ("primary", "minimum_gross"):
                    baseline = report["cases"]["reference"][label][scope]
                    result[scope][label+"_limits_minus_reference_mae"] = delta(baseline, values[label][scope])
        out["cases"][case] = result
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--runs", type=Path, nargs=2, required=True)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
