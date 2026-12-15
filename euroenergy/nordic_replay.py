"""Re-clear audited markets with Nordic JAO constraints and unchanged European inputs."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from euroenergy.clearing import Market
from euroenergy.history import _load_prices
from euroenergy.nordic_archive import DEFAULT, study_clock
from euroenergy.nordic_domain import (
    AC, BORDERS, COORDS, GUARD, NordicRoutes, SWL, load_domain,
)
from euroenergy.replay_archive import verify_replay_sources
from euroenergy.replay_integrity import _check_dispatch
from euroenergy.sources import _sha256, market_folder
from euroenergy.zonal_replay import _reservoir_bids


REFERENCE = Path("outputs/data-foundation/market-geography/audited-march-2026")
NETWORKS = ("control", "retain_external", "nordic_only")
CASES = tuple(prefix + case for prefix in ("", "water_", "blocks_") for case in NETWORKS)
FILES = ("balance", "dispatch", "transfers", "net_positions", "projected_flows")


def _reference_study(window):
    from euroenergy.nordic_plan import NORDIC_SHA256

    if window in ("winter_trade", "summer_trade"):
        from euroenergy.external_validation_plan import external_inputs

        plan, _, pin = external_inputs()
        span = plan["windows"][window]
        return pd.date_range(span["start"], span["end_exclusive"], freq="15min", inclusive="left"), pin
    if window == "may":
        from euroenergy.italian_validation_plan import may_inputs

        plan, _, pin = may_inputs()
        span = plan["windows"][window]
        return pd.date_range(span["start"], span["end_exclusive"], freq="15min", inclusive="left"), pin
    if window in ("june", "september"):
        from euroenergy.routing_plan import PLAN_DIGEST, read_routing_plan

        w = read_routing_plan()["windows"][window]
        return pd.date_range(w["start"], w["end_exclusive"], freq="15min", inclusive="left"), PLAN_DIGEST
    return study_clock(window), NORDIC_SHA256


def inputs(reference, *, window="march"):
    clock, plan_sha = _reference_study(window)
    root = Path(reference) / "joint"
    comparison = json.loads((root.parent / "comparison.json").read_bytes())
    summary = json.loads((root / "summary.json").read_bytes())
    if window != "march":
        if (comparison["frozen_plan"]["window"] != window or comparison["frozen_plan"]["sha256"] != plan_sha
                or summary["price_panel"]["plan_sha256"] != plan_sha):
            raise ValueError("Unexpected independent plan or reference")
    if (comparison["reference"] != "joint" or pd.Timestamp(summary["start"]) != clock[0]
            or pd.Timestamp(summary["end_exclusive"]) != clock[-1]+pd.Timedelta(minutes=15) or summary.get("flow_based_domain")
            or len(summary["market_areas"]) != 47 or summary["market_corridors"] != 92
            or comparison["schema_version"] != 2 or comparison["quarters"] != 672):
        raise ValueError("Expected the audited 47-area experiment")
    return _market_tables(root, summary, comparison, clock)


def _market_tables(root, summary, comparison, clock):
    """Reconstruct market inputs after the caller has checked the required case and geography."""
    hashes = comparison["results"]["joint"]["sha256"]
    for file in ("generation_dispatch.csv", "border_exchanges.csv", "zonal_clearing.csv", "summary.json",
                 "price_comparison.csv", "base_sources.json", "coverage.csv", "native_prices.csv"):
        if hashes[file] != _sha256(root / file):
            raise ValueError(f"Different reference export {file}")
    _check_dispatch(root, summary, clock)

    def table(name, key, attributes, values):
        rows = pd.read_csv(root / name, usecols=["utc_start", key, *attributes, *values], parse_dates=["utc_start"])
        metadata = rows[[key, *attributes]].drop_duplicates().set_index(key, verify_integrity=True)
        wide = [rows.pivot(index="utc_start", columns=key, values=v).loc[clock, metadata.index] for v in values]
        if not np.isfinite(np.array(wide)).all():
            raise ValueError(f"Incomplete input {name}")
        return metadata, *wide

    _, demand = table("zonal_clearing.csv", "area", [], ["demand_mw"])
    offers, available = table("generation_dispatch.csv", "offer", ["area", "price", "country", "fuel"], ["available_mw"])
    borders, lo, hi = table("border_exchanges.csv", "border", ["origin", "destination", "fixed_trade"],
                            ["lower_mw", "upper_mw"])
    if not np.isfinite(offers.price).all():
        raise ValueError("Invalid reference offer prices")
    return demand, offers, available, borders, lo, hi


def verified_archive(reference, data, *, window="march"):
    root = reference / "joint"
    summary = json.loads((root / "summary.json").read_bytes())
    start, end = [pd.Timestamp(summary[key]).strftime("%Y-%m-%dT%H:%MZ")
                  for key in ("calibration_start", "input_archive_end_exclusive")]
    clock, _ = _reference_study(window)
    if pd.Timestamp(start) != clock[0]-pd.Timedelta(days=7) or pd.Timestamp(end) != clock[-1]+pd.Timedelta(minutes=15):
        raise ValueError("Expected exact study and calibration weeks")
    inventory = verify_replay_sources(data, start, end, separate_prices=window != "march")
    if (inventory != json.loads((root / "base_sources.json").read_bytes())
            or inventory["manifest_sha256"] != summary["market_input_manifest_sha256"]):
        raise ValueError("Reference archive changed")
    return market_folder(data, start, end)


def water_offers(market_inputs, archive, *, window="march", price_history=None):
    demand, offers, available, borders, lo, hi = market_inputs
    calibration = study_clock(window) - pd.Timedelta(days=7)
    prices = _load_prices(archive, calibration) if window == "march" else price_history
    modified = offers.copy()
    norway = modified.loc[modified.country.eq("NO")].copy()
    medians = _reservoir_bids(norway, prices, calibration)
    if set(medians) != {"NO1", "NO2", "NO3", "NO4", "NO5"}:
        raise ValueError("Need preceding-week medians for all five Norwegian reservoir offers")
    modified.loc[norway.index, "price"] = norway.price
    return (demand, modified, available, borders, lo, hi), medians


def reservoir_curve(generation, prices, capacity, *, window="march"):
    """Match earlier quantity and price quantiles without assuming a plant production cost."""
    calibration = study_clock(window) - pd.Timedelta(days=7)
    if (not generation.index.equals(calibration) or not prices.index.equals(calibration)
            or not np.isfinite(generation).all() or not np.isfinite(prices).all() or generation.lt(0.).any()
            or not np.isfinite(capacity) or capacity < generation.max()):
        raise ValueError("Expected complete prior-week prices and generation within the replay capacity")
    edges = [0., *generation.quantile([.1, .3, .5, .7, .9, 1.]).tolist(), capacity]
    # The first tranche is offered at no more than the run-of-river price.
    bids = [min(1., prices.quantile(.1)), *prices.quantile([.2, .4, .6, .8, .95, 1.]).tolist()]
    return [(float(mw), float(price)) for mw, price in zip(np.diff(edges), bids, strict=True) if mw > 0.]


def block_offers(market_inputs, archive, reference, data, *, window="march", price_history=None):
    from euroenergy.zonal_inputs import read_zonal_archive

    demand, offers, available, borders, lo, hi = market_inputs
    calibration = study_clock(window) - pd.Timedelta(days=7)
    prices = _load_prices(archive, calibration) if window == "march" else price_history
    spec = json.loads((reference / "joint/summary.json").read_bytes())["zonal_reconstruction"]
    if window == "march":
        registry, folder = data / "norway-market-march-2026.json", data / "raw/entsoe/norway-20260316-20260330"
    else:
        from euroenergy.nordic_plan import norwegian_archive

        registry = data / "local/nordic-independent-2026" / window / "NO.json"
        folder = norwegian_archive(data / "raw/nordic-independent" / window, window)
    actual, _, evidence = read_zonal_archive(registry, folder, calibration)
    if any(evidence[key] != spec[key] for key in ("registry_sha256", "source_receipt_sha256")):
        raise ValueError("Norwegian calibration archive differs from the reference")
    modified, capacity = offers.copy(), available.copy()
    curves = {}
    for zone, frame in actual.items():
        name = f"{zone}/B12"
        if (prices[zone][1] != 15 or capacity[name].nunique() != 1
                or modified.loc[name, "fuel"] != "Hydro water reservoir"):
            raise ValueError("Expected one fixed Norwegian reservoir capacity and native zonal prices")
        curve = reservoir_curve(frame.B12, prices[zone][0], capacity[name].iat[0], window=window)
        curves[zone] = curve
        for i, (mw, price) in enumerate(curve):
            key = f"{name}/block{i}"
            modified.loc[key] = offers.loc[name]
            modified.loc[key, "price"] = price
            capacity[key] = mw
        modified = modified.drop(name)
        capacity = capacity.drop(columns=name)
    if not np.allclose(capacity.sum(axis=1), available.sum(axis=1), rtol=0, atol=1e-6):
        raise ValueError("Reservoir blocks changed available megawatts")
    return (demand, modified, capacity, borders, lo, hi), curves


def original_dispatch(dispatch, original):
    """Collapse reservoir tranches back to the original country/fuel inventory for common scoring."""
    parents = dispatch.columns.str.replace(r"/block[0-9]+$", "", regex=True)
    totals = dispatch.T.groupby(parents).sum().T
    if set(totals) != set(original):
        raise ValueError("Unrecognised offer after reservoir aggregation")
    return totals[original]


def solve(case, market_inputs, domain, monitors, *, window="march"):
    clock = study_clock(window)
    if case not in NETWORKS:
        raise ValueError("Unknown Nordic network case")
    demand, offers, available, borders, lower, upper = market_inputs
    routes = NordicRoutes(borders)
    control = case == "control"
    market = Market(demand.columns, offers, borders if control else routes.corridors,
                    flow_based_positions=None if control else routes.positions)
    balances, dispatch, trades, positions, flows = [], [], [], [], []
    binding, violations, min_slack, worst = 0, 0, np.inf, 0.
    started = perf_counter()
    if not all(x.index.equals(clock) for x in (demand, available, lower, upper)):
        raise ValueError("Unmatched demand, offers or corridor limits")
    for i, t in enumerate(clock):
        block = domain[t]
        lo, hi = lower.values[i], upper.values[i]
        if not control:
            lo, hi = routes.bounds(lo, hi, retain_external=case == "retain_external")
        solution = market.clear(demand.values[i], available.values[i], lo, hi,
                                flow_based=None if control else block)
        x = solution.exchanges
        if control:
            # The old market has one combined SE3–SE4 variable. No SWL split is observable.
            x = x.reindex(routes.corridors.index, fill_value=0.)
        if x.abs().max() >= GUARD - 1e-5:
            raise ValueError(f"Numerical transfer bound reached at {t}")
        p = routes.positions.values @ x.values
        slack = block.ram_mw.values - block.ptdf.values @ p
        binding += int(np.count_nonzero(abs(slack) < 1e-5))
        violations += int(np.count_nonzero(slack < -1e-5))
        min_slack = min(min_slack, float(slack.min()))
        values = solution.areas
        # Independently recompute from the offer and endpoint inventories.
        supply = solution.dispatch.groupby(offers.area).sum().reindex(values.index, fill_value=0.)
        inflow = x.groupby(routes.corridors.destination).sum().reindex(values.index, fill_value=0.)
        outflow = x.groupby(routes.corridors.origin).sum().reindex(values.index, fill_value=0.)
        residual = (supply + inflow - outflow - values.demand_mw + values.unserved_mw
                    + values.unmodelled_generation_mw - values.unmodelled_absorption_mw)
        worst = max(worst, float(residual.abs().max()))
        if (not control and violations or worst > 1e-5 or (solution.dispatch.values > available.values[i]+1e-5).any()
                or (solution.dispatch.values < -1e-5).any() or (solution.exchanges.values > hi+1e-5).any()
                or (solution.exchanges.values < lo-1e-5).any()):
            raise ValueError(f"Infeasible Nordic market solution at {t}")
        balances.append(values.assign(utc_start=t).reset_index())
        dispatch.append(solution.dispatch.values)
        # Discard the arbitrary AC transport representation for the flow-based cases.
        trades.append(x.drop(SWL) if control else x.drop(list(AC)))
        positions.append(p)
        flows.append(monitors[t].project(p))
    elapsed = perf_counter() - started
    balance = pd.concat(balances, ignore_index=True)
    artificial = balance.unmodelled_generation_mw + balance.unmodelled_absorption_mw
    metrics = {
        "solve_and_verify_seconds": elapsed, "max_balance_error_mw": worst,
        "unserved_mwh": float(balance.unserved_mw.sum()/4),
        "generation_mwh": float(np.sum(dispatch)/4),
        "artificial_supply_mwh": float(balance.unmodelled_generation_mw.sum()/4),
        "artificial_absorption_mwh": float(balance.unmodelled_absorption_mw.sum()/4),
        "diagnostic_quarters": int(balance.utc_start[artificial > 1e-5].nunique()),
        "violated_rows": violations, "min_slack_mw": min_slack, "binding_rows": binding,
        "swl_mode": "zero_for_position_diagnostic_only" if control else "separate_lossless",
    }
    frames = [balance, pd.DataFrame(dispatch, index=clock, columns=offers.index),
              pd.DataFrame(trades, index=clock), pd.DataFrame(positions, index=clock, columns=list(COORDS)),
              pd.DataFrame(flows, index=clock, columns=list(BORDERS))]
    return metrics, frames


def measured_swedish_demand(market_inputs, observations, *, window="march"):
    """Replace only the Swedish shares. Refuse any change of the quarter-hour national load."""
    zones = ["SE1", "SE2", "SE3", "SE4"]
    original = market_inputs[0]
    clock = study_clock(window)
    if (set(observations) != set(zones) or not original.index.equals(clock)
            or not observations.index.equals(clock) or not observations.columns.is_unique
            or not np.isfinite(observations.values).all() or observations.lt(0.).any().any()):
        raise ValueError("Incomplete Swedish zonal observations")
    delta = observations[zones] - original[zones]
    error = float(delta.sum(axis=1).abs().max())
    if not np.isfinite(delta.values).all() or error > 1e-6:
        raise ValueError("Swedish national load changed")
    updated = original.copy()
    updated[zones] = observations[zones]
    evidence = {"source": "ENTSO-E A65 realized zonal load", "role": "retrospective_demand_allocation",
                "max_national_difference_mw": error, "swedish_load_mwh": float(observations.values.sum()/4),
                "mean_absolute_reallocation_mw": delta.abs().mean().to_dict(),
                "reallocated_mwh": float(delta.abs().values.sum()/8)}
    return (updated, *market_inputs[1:]), evidence


def swedish_inputs(market_inputs, data, folder, *, window="march"):
    from euroenergy.zonal_inputs import read_zonal_archive

    clock = study_clock(window)
    timeline = (clock - pd.Timedelta(days=7)).append(clock)
    registry = (data / "sweden-market-march-2026.json" if window == "march" else
                data / "local/nordic-independent-2026" / window / "SE.json")
    actuals, _, source = read_zonal_archive(registry, folder, timeline)
    if source["registry"]["country"] != "SE" or source["source_files"] != 36:
        raise ValueError("Expected the complete SE1–SE4 archive")
    observed = pd.DataFrame({z: values.load.loc[clock] for z, values in actuals.items()})
    changed, evidence = measured_swedish_demand(market_inputs, observed, window=window)
    evidence.update({k: source[k] for k in ("registry_sha256", "source_receipt_sha256", "source_files")})
    return changed, evidence


def run(reference, folder, output, data=Path("data"), *, swedish_archive=None, window="march"):
    clock = study_clock(window)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    report = {"schema_version": 1, "reference_sha256": _sha256(reference / "comparison.json"),
              "start_utc": clock[0].isoformat(), "end_exclusive_utc": (clock[-1]+pd.Timedelta(minutes=15)).isoformat(),
              "purpose": "historical_development_only", "jao": {}, "cases": {}}
    market_inputs = inputs(reference, window=window)
    price_history = None
    if window != "march":
        from euroenergy.nordic_plan import NORDIC_SHA256
        from euroenergy.nordic_panel import load_nordic_panel

        report.update(plan_sha256=NORDIC_SHA256, window=window, purpose="independent_reconstruction")
        timeline = (clock-pd.Timedelta(days=7)).append(clock)
        price_history = load_nordic_panel(data, timeline, clock[0]).price_series(calibration=True)
        if not all(s.index.equals(timeline[:672]) for s, _, _ in price_history.values()):
            raise ValueError("Unexpected calibration price clock")
    if swedish_archive is not None:
        market_inputs, report["swedish_demand"] = swedish_inputs(market_inputs, data, swedish_archive, window=window)
    archive = verified_archive(reference, data, window=window)
    water, report["norwegian_medians_eur_per_mwh"] = water_offers(
        market_inputs, archive, window=window, price_history=price_history)
    blocks, report["norwegian_blocks_mw_eur_per_mwh"] = block_offers(
        market_inputs, archive, reference, data, window=window, price_history=price_history)
    domain, monitors = load_domain(folder, report["jao"], window=window)
    for case in CASES:
        network = case.removeprefix("water_").removeprefix("blocks_")
        selected = blocks if case.startswith("blocks_") else water if case.startswith("water_") else market_inputs
        metrics, frames = solve(network, selected, domain, monitors, window=window)
        if selected is blocks:
            frames[1] = original_dispatch(frames[1], market_inputs[1].index)
        directory = output / case
        directory.mkdir()
        metrics["sha256"] = {}
        for file, frame in zip(FILES, frames, strict=True):
            path = directory / (file + ".csv")
            numbers = frame.select_dtypes(include="number").to_numpy()
            if file == "projected_flows" and window != "march":
                valid = np.stack([monitors[t].available for t in clock])
                if not np.array_equal(np.isnan(numbers), ~valid):
                    raise ValueError("Projection coverage differs from JAO status")
                numbers = numbers[valid]
            if not np.isfinite(numbers).all():
                raise ValueError(f"Nonfinite {file}")
            frame.to_csv(path, index=file != "balance", index_label="utc_start", mode="x")
            metrics["sha256"][file] = _sha256(path)
        report["cases"][case] = metrics
        print(case, metrics["solve_and_verify_seconds"], "seconds", flush=True)
    if _sha256(reference / "comparison.json") != report["reference_sha256"]:
        raise ValueError("Reference comparison changed during run")
    with (output / "run.json").open("x", encoding="utf-8") as file:
        file.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--folder", type=Path, default=DEFAULT)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--window", choices=("march", "august", "october"), default="march")
    parser.add_argument("--swedish-archive", type=Path, help="Replace Swedish settlement shares with A65 demand")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.reference, args.folder, args.output, args.data, swedish_archive=args.swedish_archive, window=args.window)
