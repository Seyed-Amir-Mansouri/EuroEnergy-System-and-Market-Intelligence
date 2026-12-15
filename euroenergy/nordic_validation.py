"""Evaluate the completed March Nordic replays without feeding observations back into clearing."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.history import AS_OBSERVED
from euroenergy.nordic_archive import CLOCK, DEFAULT
from euroenergy.nordic_domain import (
    AC, BORDERS, COORDS, OUTSIDE, REAL, TERMINALS, VIRTUAL, NordicRoutes, check_published, load_domain,
)
from euroenergy.nordic_meters import compare_meters, cuts, measurements
from euroenergy.nordic_replay import (
    CASES, FILES, REFERENCE, block_offers, inputs, solve, swedish_inputs, verified_archive, water_offers,
)
from euroenergy.replay_integrity import _check_dispatch, _metrics, _observations
from euroenergy.sources import _sha256
from euroenergy.zonal_comparison import _price_metrics


def _results(path, metrics, *, clock=CLOCK, projectable=None):
    tables = {}
    for key in FILES:
        file = path / (key + ".csv")
        if _sha256(file) != metrics["sha256"][key]:
            raise ValueError(f"Unverified {path.name} {key}")
        values = pd.read_csv(file, parse_dates=["utc_start"])
        if key != "balance":
            values = values.set_index("utc_start", verify_integrity=True)
            invalid = ~np.isfinite(values.values)
            if key == "projected_flows" and projectable is not None:
                if not np.array_equal(np.isnan(values.values), ~projectable):
                    raise ValueError("Missing or fabricated projection on a monitored border")
                invalid = invalid & projectable
            if not values.index.equals(clock) or invalid.any():
                raise ValueError(f"Invalid timestamps or values in {key}")
        tables[key] = values
    return tables


def _panel(archive, reference, panel, *, clock=CLOCK):
    root = reference / "joint"
    summary = json.loads((root / "summary.json").read_bytes())
    zones = panel["observed_zones"]
    pairs = panel["domestic_spreads"]
    country_fuels = list(map(tuple, panel["dispatch_panel"]["country_fuels"]))
    links = list(map(tuple, panel["dispatch_panel"]["commercial_corridors"]))
    if (tuple(map(len, (zones, pairs, links))) != (38, 17, 27)
            or not country_fuels or len(set(country_fuels)) != len(country_fuels)
            or (clock.equals(CLOCK) and len(country_fuels) != 297)):
        raise ValueError("Different historical observation panel")
    prices = pd.read_csv(root / "price_comparison.csv", parse_dates=["utc_start"])
    actual = prices.pivot(index="utc_start", columns="observed_zone", values="observed_price_eur_per_mwh")[zones]
    if not actual.index.equals(clock) or not np.isfinite(actual.values).all():
        raise ValueError("Expected complete verified historical price panel")
    reported = _observations(archive, {a for a, _ in country_fuels}, clock)[country_fuels]
    _, _, _, trades = _check_dispatch(root, summary, clock)
    observed = trades[links].copy()
    observed.columns = ["--".join(link) for link in links]
    return actual, pairs, reported, observed


def _control(root, solution):
    differences = {}
    for file, key, field, name in (("zonal_clearing", "area", "simulated_price_eur_per_mwh", "balance"),
                                    ("generation_dispatch", "offer", "generation_mw", "dispatch"),
                                    ("border_exchanges", "border", "simulated_exchange_mw", "transfers")):
        rows = pd.read_csv(root / (file + ".csv"), parse_dates=["utc_start"])
        original = rows.pivot(index="utc_start", columns=key, values=field)
        replica = solution[name]
        if name == "balance":
            replica = replica.pivot(index="utc_start", columns=key, values=field)
        if (set(replica) != set(original) or not replica.index.equals(original.index)
                or not np.allclose(replica[original.columns], original, atol=1e-5, rtol=0)):
            raise ValueError(f"Control does not reproduce {file}")
        differences[field] = float((original - replica).abs().max().max())
    return differences


def _reconcile(case, solution, market_inputs, domain):
    """Audit the exported solution without needing the LP's unidentifiable AC decomposition."""
    demand, offers, available, borders, lower, upper = market_inputs
    control = case.endswith("control")
    dispatch = solution["dispatch"]
    x, p, f = [solution[k] for k in ("transfers", "net_positions", "projected_flows")]
    if (list(dispatch) != list(offers.index) or (dispatch.values > available.values + 1e-5).any()
            or (dispatch.values < -1e-5).any()):
        raise ValueError("Invalid exported Nordic dispatch")
    routes = NordicRoutes(borders)
    expected = set(borders.index) if control else set(routes.corridors.index) - set(AC)
    if set(x) != expected:
        raise ValueError("Incorrect Nordic transfer inventory")
    bounded = [k for k in borders.index if control or k not in AC and (
        k not in TERMINALS or not all(TERMINALS[k]) and case.endswith("retain_external"))]
    if ((x[bounded].values > upper[bounded].values + 1e-5).any()
            or (x[bounded].values < lower[bounded].values - 1e-5).any()):
        raise ValueError("Exported trades violate original retained limits")
    virtual = x.reindex(columns=routes.corridors.index, fill_value=0.) @ routes.positions.T
    check = list(COORDS if control else VIRTUAL)
    if not np.allclose(virtual[check], p[check], rtol=0, atol=1e-5):
        raise ValueError("Unmatched Nordic terminal net positions")
    slack = np.concatenate([domain[t].ram_mw.values - domain[t].ptdf.values @ row
                            for t, row in zip(demand.index, p.values, strict=True)])
    if not control and slack.min() < -1e-5:
        raise ValueError("Exported solution violates a Nordic margin")
    # Real net exports exclude non-SDAC trades. Each fixed GB trade therefore enters once.
    exports = demand * 0.
    exports[list(REAL)] = p[list(REAL)]
    for name in x:
        a, b = routes.corridors.loc[name]
        if a not in REAL or name in OUTSIDE:
            exports[a] += x[name]
        if b not in REAL or name in OUTSIDE:
            exports[b] -= x[name]
    supplied = dispatch.T.groupby(offers.area).sum().T.reindex(columns=demand.columns, fill_value=0.)
    balance = solution["balance"]
    def wide(key):
        return balance.pivot(index="utc_start", columns="area", values=key).loc[demand.index, demand.columns]
    unserved = wide("unserved_mw")
    supply, sink = wide("unmodelled_generation_mw"), wide("unmodelled_absorption_mw")
    residual = supplied - demand - exports + unserved + supply - sink
    if (not np.allclose(wide("demand_mw"), demand, rtol=0, atol=1e-5)
            or not np.allclose(residual, 0, atol=1e-5)
            or (unserved > demand + 1e-5).values.any() or min(v.values.min() for v in (unserved, supply, sink)) < -1e-5):
        raise ValueError("Exported Nordic market energy imbalance")
    # Keep raw JAO projections separate. Rounded offsets may leave small cut residuals.
    ac = p[list(REAL)].copy()
    for terminal in VIRTUAL:
        ac[terminal.split("_")[0]] += p[terminal]
    for name in AC:
        a, b = name.split("--")
        ac[a] -= f[name]
        ac[b] += f[name]
    return {"max_recomputed_balance_mw": float(residual.abs().values.max()),
            "max_projection_imbalance_mw": float(ac.abs().max().max()),
            "min_slack_mw": float(slack.min()), "violations": int((slack < -1e-5).sum()),
            "outside_previous_bounds": {
                k: int(((x[k] < lower[k] - 1e-5) | (x[k] > upper[k] + 1e-5)).sum())
                for k in TERMINALS if k in borders.index}}


def evaluate(reference, data, folder, run, output, *, swedish_archive=None):
    record = json.loads((run / "run.json").read_bytes())
    if (record["reference_sha256"] != _sha256(reference / "comparison.json")
            or set(record["cases"]) != set(CASES) or record["purpose"] != "historical_development_only"):
        raise ValueError("Expected all completed Nordic replays with the same reference")
    report = {"schema_version": 1, "run_sha256": _sha256(run / "run.json"), "jao": {}, "meters": {}, "scores": {}}
    if (swedish_archive is not None) != ("swedish_demand" in record):
        raise ValueError("Supply the same Swedish demand archive used when clearing")
    original = market_inputs = inputs(reference)
    if swedish_archive is not None:
        market_inputs, evidence = swedish_inputs(original, data, swedish_archive)
        if evidence != record["swedish_demand"]:
            raise ValueError("Different Swedish demand observations since clearing")
        report["swedish_demand"] = evidence
    offers = market_inputs[1]
    archive = verified_archive(reference, data)
    if water_offers(market_inputs, archive)[1] != record["norwegian_medians_eur_per_mwh"]:
        raise ValueError("Calibration changed since clearing")
    curves = block_offers(market_inputs, archive, reference, data)[1]
    if json.loads(json.dumps(curves)) != record["norwegian_blocks_mw_eur_per_mwh"]:
        raise ValueError("Reservoir blocks changed since clearing")
    results = {k: _results(run / k, record["cases"][k]) for k in CASES}
    panel = json.loads((reference / "comparison.json").read_bytes())
    prices, pairs, generation, trades = _panel(archive, reference, panel)
    domain, monitors = load_domain(folder, report["jao"])
    if report["jao"] != record["jao"]:
        raise ValueError("Domain changed since clearing")
    control = results["control"]
    if swedish_archive is not None:
        # Re-clear the untouched market for the original reference check. All
        # nine changed cases are checked below against the measured loads.
        _, frames = solve("control", original, domain, monitors)
        control = dict(zip(FILES, frames, strict=True))
    report["max_control_deviation"] = _control(reference / "joint", control)
    published, estimates, report["reconstruction"] = check_published(folder, domain, monitors, report["jao"])
    measured, hourly = measurements(data, report["meters"])
    full = pd.Series(True, index=CLOCK)
    clean = full.copy()
    for solution in results.values():
        b = solution["balance"]
        clean.loc[b.utc_start[(b.unmodelled_generation_mw + b.unmodelled_absorption_mw) > 1e-5].unique()] = False
    report["diagnostic_union_utc"] = [t.isoformat() for t in CLOCK[~clean]]
    flow_cases = {"control_transfers": results["control"]["transfers"],
                  "water_control_transfers": results["water_control"]["transfers"],
                  "blocks_control_transfers": results["blocks_control"]["transfers"],
                  "jao_published": cuts(estimates)}
    for case, solution in results.items():
        b = solution["balance"]
        simulated = b.pivot(index="utc_start", columns="area", values="simulated_price_eur_per_mwh")[prices.columns]
        supplied = solution["dispatch"].T.groupby([offers.country, offers.fuel]).sum().T
        positions = solution["net_positions"]
        projected = solution["projected_flows"]
        if list(positions) != list(COORDS) or list(projected) != list(BORDERS):
            raise ValueError("Nordic delivery coordinates changed")
        predicted = np.stack([monitors[t].project(p) for t, p in zip(CLOCK, positions.values, strict=True)])
        if not np.allclose(predicted, projected, atol=1e-6, rtol=0):
            raise ValueError("Net position and physical projection mismatch")
        flow_cases[case + "_projected"] = cuts(projected)
        audit = _reconcile(case, solution, market_inputs, domain)
        if audit["violations"] != record["cases"][case]["violated_rows"]:
            raise ValueError("Inconsistent Nordic constraint accounting")
        report["scores"][case] = {"network_audit": audit}
        for label, keep in (("all", full), ("common_without_diagnostics", clean)):
            score = _price_metrics(prices, simulated, pairs, keep)
            nordic = _price_metrics(prices[list(REAL)], simulated[list(REAL)],
                                    [(a, b) for a, b in pairs if a in REAL and b in REAL], keep)
            score.update({
                "nordic_price_eur_per_mwh": nordic["price_eur_per_mwh"],
                "nordic_spread_eur_per_mwh": nordic["spread_eur_per_mwh"],
                "generation": _metrics(supplied, generation, keep),
                "generation_excluding_realised_output_proxies": _metrics(
                    supplied, generation.loc[:, ~generation.columns.get_level_values(1).isin(AS_OBSERVED)], keep),
                "free_commercial_exchange": _metrics(solution["transfers"], trades, keep),
                "real_net_position": _metrics(positions, published[list(REAL)], keep),
            })
            report["scores"][case][label] = score
    report["meter_scores_mw"] = compare_meters(measured, hourly, flow_cases)
    with output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--swedish-archive", type=Path, help="Recheck the original A65 demand substitution")
    parser.add_argument("--folder", type=Path, default=DEFAULT)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    evaluate(args.reference, args.data, args.folder, args.run, args.output, swedish_archive=args.swedish_archive)
