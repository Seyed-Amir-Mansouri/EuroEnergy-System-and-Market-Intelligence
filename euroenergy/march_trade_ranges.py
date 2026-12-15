"""Audit solver-dependent commercial exchanges in the 47-area March development replay."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from euroenergy.greek_load_replay import BORDER, PROOF
from euroenergy.greek_load_sources import exchange
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE, inputs
from euroenergy.sources import _sha256
from euroenergy.trade_ranges import TradeRanges, TOL


def market_panel(reference):
    root = reference / "joint"
    if _sha256(reference / "comparison.json") != json.loads(PROOF.read_bytes())["march_comparison_sha256"]:
        raise ValueError("Different March market archive")
    demand, offers, available, borders, lower, upper = inputs(reference)
    zones = pd.read_csv(root / "zonal_clearing.csv", parse_dates=["utc_start"])
    generation = pd.read_csv(root / "generation_dispatch.csv", parse_dates=["utc_start"])
    transfers = pd.read_csv(root / "border_exchanges.csv", parse_dates=["utc_start"])

    def wide(rows, key, column, order):
        return rows.pivot(index="utc_start", columns=key, values=column).loc[CLOCK, order]

    def by_area(field):
        return wide(zones, "area", field, demand.columns)

    needs = (demand - by_area("unserved_mw") - by_area("unmodelled_generation_mw")
             + by_area("unmodelled_absorption_mw"))
    dispatch = wide(generation, "offer", "generation_mw", offers.index)
    trades = wide(transfers, "border", "simulated_exchange_mw", borders.index)
    observed = wide(transfers, "border", "observed_exchange_mw", borders.index)
    prices = by_area("simulated_price_eur_per_mwh")
    return (offers, borders, prices, dispatch, available, trades, lower, upper, needs, observed)


def ranges(panel, *, check=BORDER):
    offers, borders, prices, dispatch, available, trades, lower, upper, needs, _ = panel
    model = TradeRanges(prices.columns, offers, borders)
    vectors = [v.to_numpy(dtype=float) for v in (prices, dispatch, available, trades, lower, upper, needs)]
    started = perf_counter()
    fixed, optimal = np.stack([model.intervals(*data) for data in zip(*vectors, strict=True)], axis=1)
    elapsed = perf_counter()-started
    result = {"graph_seconds": elapsed}
    if check is not None:
        k = borders.index.get_loc(check)
        started = perf_counter()
        lp = np.array([model.linear_check(k, *data) for data in zip(*vectors[1:], strict=True)])
        difference = float(np.abs(lp-np.stack((fixed[:, k], optimal[:, k]), axis=1)).max())
        if difference > 1e-5:
            raise ValueError(f"{check} trade ranges differ from the full LP by {difference} MW")
        result.update(checked=check, lp_endpoints=lp.size, lp_seconds=perf_counter()-started,
                      max_lp_difference_mw=difference)
    return fixed, optimal, result


def deviation(trade, target):
    return float(np.mean(np.abs(trade-target)))


def distances(target, ranges):
    return np.maximum(ranges[..., 0]-target, 0.) + np.maximum(target-ranges[..., 1], 0.)


def coverage(ranges, target=None):
    widths = ranges[..., 1]-ranges[..., 0]
    row = {"variable": int((widths > TOL).sum()), "mean_width_mw": float(widths.mean()),
           "maximum_width_mw": float(widths.max()), "either_direction": int(
               ((ranges[..., 0] < -TOL) & (ranges[..., 1] > TOL)).sum())}
    if target is not None:
        errors = distances(target, ranges)
        row.update(inside=int((errors < TOL).sum()), separate_floor_mw=float(errors.mean()),
                   forced_opposite=int((((target < -TOL) & (ranges[..., 0] > TOL))
                                        | ((target > TOL) & (ranges[..., 1] < -TOL))).sum()))
    return row


def simultaneous(panel, observed, columns):
    offers, borders, prices, dispatch, available, trades, lower, upper, needs, _ = panel
    model = TradeRanges(prices.columns, offers, borders)
    vectors = [v.to_numpy(dtype=float) for v in (dispatch, available, trades, lower, upper, needs)]
    started = perf_counter()
    # Minimize gross imports plus exports without observing schedules. Keep each area's generation fixed.
    all_links = np.arange(len(borders))
    zeros = np.zeros(len(borders))
    gross = np.array([model.minimum_deviation(*v, all_links, zeros, redispatch=False)
                      for v in zip(*vectors, strict=True)])
    time_gross = perf_counter()-started
    if np.any(np.abs(gross).sum(axis=1) > trades.abs().sum(axis=1).to_numpy()+TOL):
        raise ValueError("Increased gross trading")
    floors = {}
    started = perf_counter()
    for label, allow in (("fixed", False), ("optimal", True)):
        best = np.array([model.minimum_deviation(*v, columns, target, redispatch=allow)[columns]
                         for v, target in zip(zip(*vectors, strict=True), observed, strict=True)])
        floors[label] = np.abs(best-observed).mean(axis=1)
    return gross, floors, {"minimum_gross_seconds": time_gross, "joint_floor_seconds": perf_counter()-started}


def run(reference, data, output):
    if output.exists():
        raise FileExistsError("Use a new directory")
    panel = market_panel(reference)
    _, borders, prices, _, _, trades, _, _, _, reported = panel
    meta = json.loads((reference / "comparison.json").read_bytes())
    common = ["--".join(pair) for pair in meta["dispatch_panel"]["commercial_corridors"]]
    selected = borders.index.get_indexer(common)
    observed = reported[common].to_numpy(dtype=float)
    if (len(common) != 27 or len(set(common)) != len(common) or min(selected) < 0
            or borders.fixed_trade.iloc[selected].any() or not np.isfinite(observed).all()):
        raise ValueError("Unexpected commercial observation panel")
    fixed, optimal, runtime = ranges(panel)
    print("ranges", runtime, flush=True)
    gross, floors, timings = simultaneous(panel, observed, selected)
    print("joint", timings, flush=True)
    if (np.max(distances(gross, fixed)) > TOL or (floors["optimal"] > floors["fixed"]+TOL).any()
            or (floors["fixed"] > np.abs(gross[:, selected]-observed).mean(axis=1)+TOL).any()
            or (floors["fixed"] > np.abs(trades[common].values-observed).mean(axis=1)+TOL).any()):
        raise ValueError("Inconsistent joint and single-corridor objectives")
    result = {
        "schema_version": 1, "forecast_eligible": False, "usage": "historical_development_only",
        "march_comparison_sha256": _sha256(reference / "comparison.json"),
        "quarters": len(CLOCK), "corridors": len(borders), "free": int((~borders.fixed_trade).sum()),
        "matched_observations": observed.size, "runtime": {**runtime, **timings},
        "reference_mae_mw": deviation(trades[common].values, observed),
        "minimum_gross_mae_mw": deviation(gross[:, selected], observed),
        "reference_gross_mwh": float(trades.abs().sum().sum()/4),
        "minimum_gross_mwh": float(np.abs(gross).sum()/4),
        "joint_floor_is_hindsight": True, "ranges": {}, "by_corridor": {},
    }
    for name, limits in (("fixed", fixed), ("optimal", optimal)):
        single = distances(observed, limits[:, selected])
        if (single.mean(axis=1) > floors[name]+TOL).any():
            raise ValueError("Separate minima exceed joint minimum")
        result["ranges"][name] = {
            "all_free": coverage(limits[:, ~borders.fixed_trade.to_numpy()]),
            "matched": coverage(limits[:, selected], observed),
            "joint_floor_mw": float(floors[name].mean())}
    for k, (name, border) in enumerate(borders.iterrows()):
        if border.fixed_trade:
            continue
        target = reported[name].to_numpy() if name in common else None
        row = {"fixed": coverage(fixed[:, k], target), "optimal": coverage(optimal[:, k], target),
               "equal_prices": int(prices[border.origin].eq(prices[border.destination]).sum())}
        if target is not None:
            row.update(reference_mae_mw=deviation(trades[name].values, target),
                       minimum_gross_mae_mw=deviation(gross[:, k], target))
        result["by_corridor"][name] = row
    net, files = exchange(data)
    k = borders.index.get_loc(BORDER)
    schedule = net["A09"].to_numpy()
    result["bg_gr_schedule"] = {
        "receipt_sha256": files["A09-BG-to-GR"]["receipt_sha256"],
        "fixed": coverage(fixed[:, k], schedule), "optimal": coverage(optimal[:, k], schedule),
        "reference_mae_mw": deviation(trades[BORDER].values, schedule),
        "minimum_gross_mae_mw": deviation(gross[:, k], schedule),
        "reference_opposite": int((trades[BORDER].values*schedule < -TOL).sum()),
        "minimum_gross_opposite": int((gross[:, k]*schedule < -TOL).sum()),
    }
    output.mkdir(parents=True, exist_ok=False)
    frame = pd.DataFrame({
        "utc_start": CLOCK.repeat(len(borders)), "border": np.tile(borders.index.to_numpy(), len(CLOCK)),
        "reference_mw": trades.values.ravel(), "minimum_gross_mw": gross.ravel(),
        "fixed_min_mw": fixed[..., 0].ravel(), "fixed_max_mw": fixed[..., 1].ravel(),
        "optimal_min_mw": optimal[..., 0].ravel(), "optimal_max_mw": optimal[..., 1].ravel()})
    frame.to_csv(output / "limits.csv", index=False, lineterminator="\n")
    result["limits_sha256"] = _sha256(output / "limits.csv")
    with (output / "summary.json").open("x", encoding="utf-8", newline="\n") as out:
        json.dump(result, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
