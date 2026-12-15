"""Evaluate the frozen Nordic cases on one common price, dispatch and meter panel per week."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from euroenergy.history import AS_OBSERVED
from euroenergy.nordic_archive import study_clock
from euroenergy.nordic_domain import BORDERS, COORDS, REAL, check_published, load_domain
from euroenergy.nordic_meter_panel import measurements
from euroenergy.nordic_meters import cuts
from euroenergy.nordic_panel import load_nordic_panel
from euroenergy.nordic_plan import NORDIC_SHA256, configurations, read_nordic_plan
from euroenergy.nordic_replay import (
    CASES, block_offers, inputs, swedish_inputs, verified_archive, water_offers,
)
from euroenergy.nordic_validation import _control, _panel, _reconcile, _results
from euroenergy.replay_integrity import _metrics
from euroenergy.sources import _sha256
from euroenergy.zonal_comparison import _price_metrics, _scores


def _physical(meters, hourly, projection, keep):
    if not projection.index.equals(meters.index) or not keep.index.equals(meters.index):
        raise ValueError("Inconsistent flow evaluation clock")
    mask = meters.notna() & projection[meters.columns].notna()
    mask.loc[~keep] = False
    observed = meters.where(mask).stack()
    fitted = projection[meters.columns].where(mask).stack()
    result = {"quarterly": _scores(observed, fitted) if len(observed) else None, "cuts": {}, "great_belt": {}}
    for key in meters:
        valid = mask[key]
        result["cuts"][key] = _scores(meters.loc[valid, key], projection.loc[valid, key]) if valid.any() else None
    series = projection["DK1--DK2"].where(keep).resample("h")
    valid = series.count().eq(4)
    if not valid.index.equals(hourly.index):
        raise ValueError("Unmatched Great Belt hours")
    for end in hourly:
        result["great_belt"][end] = _scores(hourly.loc[valid, end], series.mean()[valid]) if valid.any() else None
    return result


def _market(observations, solution, offers, published, keep):
    prices, pairs, generation, trades = observations
    simulated = solution["balance"].pivot(
        index="utc_start", columns="area", values="simulated_price_eur_per_mwh")[prices.columns]
    supplied = solution["dispatch"].T.groupby([offers.country, offers.fuel]).sum().T
    positions = solution["net_positions"]
    score = _price_metrics(prices, simulated, pairs, keep)
    score.pop("by_zone")
    score.pop("by_border")
    nordic = _price_metrics(prices[list(REAL)], simulated[list(REAL)],
                            [(a, b) for a, b in pairs if a in REAL and b in REAL], keep)
    return {
        **score, "nordic_price_eur_per_mwh": nordic["price_eur_per_mwh"],
        "nordic_spread_eur_per_mwh": nordic["spread_eur_per_mwh"],
        "generation": _metrics(supplied, generation, keep),
        "generation_excluding_realised_output_proxies": _metrics(
            supplied, generation.loc[:, ~generation.columns.get_level_values(1).isin(AS_OBSERVED)], keep),
        "free_commercial_exchange": _metrics(solution["transfers"], trades, keep),
        "real_net_position": _metrics(positions, published[list(REAL)], keep),
    }


def _control_record(item):
    drop = {"by_zone", "by_border"}
    return {
        **{k: item[k] for k in ("elapsed_seconds", "market_areas", "market_corridors", "market_unserved_mwh",
                                "market_diagnostic_intervals", "energy_balance", "sha256")},
        **{mode: {k: v for k, v in item[mode].items() if k not in drop}
           for mode in ("all", "common_without_diagnostics") if item[mode] is not None},
    }


def _controls(reference, root, window):
    from euroenergy.european_comparison import compare_europe
    from euroenergy.nordic_panel import INVENTORY
    from euroenergy.nordic_plan import NORDIC_PLAN

    stored = json.loads((reference / "comparison.json").read_bytes())
    with TemporaryDirectory() as folder:
        path = Path(folder) / "comparison.json"
        compare_europe(reference / "joint", [reference / "national-eur"], INVENTORY, path,
                       data=root, plan_path=NORDIC_PLAN)
        if json.loads(path.read_bytes()) != stored or stored["frozen_plan"]["window"] != window:
            raise ValueError("Unable to reproduce the original independent controls")
    return stored


def _audit_output(metrics, case, solution, original, domain, monitors):
    positions, projected = solution["net_positions"], solution["projected_flows"]
    if list(positions) != list(COORDS) or list(projected) != list(BORDERS):
        raise ValueError("Unexpected Nordic coordinates")
    predicted = np.stack([monitors[t].project(p) for t, p in zip(positions.index, positions.values, strict=True)])
    if not np.allclose(predicted, projected, atol=1e-6, rtol=0, equal_nan=True):
        raise ValueError("Invalid flow projection")
    audit = _reconcile(case, solution, original, domain)
    frame = solution["balance"]
    if (frame.duplicated(["utc_start", "area"]).any() or len(frame) != 47 * len(positions)
            or not np.isfinite(frame.select_dtypes(include="number").to_numpy()).all()
            or audit["violations"] != metrics["violated_rows"]
            or not np.isclose(audit["min_slack_mw"], metrics["min_slack_mw"], rtol=0, atol=1e-5)
            or not np.isfinite(metrics["solve_and_verify_seconds"]) or metrics["solve_and_verify_seconds"] <= 0):
        raise ValueError("Inconsistent market diagnostics")
    for key, field in (("unserved_mwh", "unserved_mw"), ("artificial_supply_mwh", "unmodelled_generation_mw"),
                       ("artificial_absorption_mwh", "unmodelled_absorption_mw")):
        if not np.isclose(frame[field].sum()/4, metrics[key], rtol=0, atol=1e-5):
            raise ValueError("Inconsistent market energy")
    return audit


def evaluate(root, reference, window, settlement, swedish):
    plan = read_nordic_plan()
    clock = study_clock(window)
    timeline = (clock-pd.Timedelta(days=7)).append(clock)
    control = _controls(reference, root, window)
    original = inputs(reference, window=window)
    archive = verified_archive(reference, root, window=window)
    observations = _panel(archive, reference, control, clock=clock)
    calibration = load_nordic_panel(root, timeline, clock[0]).price_series(calibration=True)
    medians = water_offers(original, archive, window=window, price_history=calibration)[1]
    blocks = block_offers(original, archive, reference, root, window=window, price_history=calibration)[1]
    modified, demand_source = swedish_inputs(original, root, root / "raw/nordic-independent" / window / "se-entsoe",
                                            window=window)
    folder = root / "raw/jao/nordic-independent-2026" / window / "capture-01"
    evidence = {}
    domain, monitors = load_domain(folder, evidence, window=window)
    projectable = np.stack([monitors[t].available for t in clock])
    report = {
        "schema_version": 1, "plan_sha256": NORDIC_SHA256, "window": window, **plan["windows"][window],
        "purpose": "independent historical reconstruction", "hypotheses": plan["design"]["hypotheses"],
        "controls": {k: _control_record(v) for k, v in control["results"].items()},
        "reference_sha256": _sha256(reference / "comparison.json"), "swedish_demand": demand_source,
        "run_sha256": {}, "cases": {},
    }
    full = pd.Series(True, index=clock)
    clean = full.copy()
    solutions = {}
    for branch, path, market in (("settlement_shares", settlement, original), ("observed_load", swedish, modified)):
        run = json.loads((path / "run.json").read_bytes())
        if (run["purpose"] != "independent_reconstruction" or run["plan_sha256"] != NORDIC_SHA256
                or run["window"] != window or run["reference_sha256"] != report["reference_sha256"]
                or run.get("swedish_demand") != (demand_source if branch == "observed_load" else None)
                or ("swedish_demand" in run) != (branch == "observed_load")
                or run["norwegian_medians_eur_per_mwh"] != medians or run["jao"] != evidence
                or run["norwegian_blocks_mw_eur_per_mwh"] != json.loads(json.dumps(blocks))
                or set(run["cases"]) != set(CASES)):
            raise ValueError("Changed inputs or incomplete Nordic comparison")
        report["run_sha256"][branch] = _sha256(path / "run.json")
        for case in CASES:
            name = f"{branch}/{case}"
            metrics = run["cases"][case]
            solution = solutions[name] = _results(path / case, metrics, clock=clock, projectable=projectable)
            audit = _audit_output(metrics, case, solution, market, domain, monitors)
            report["cases"][name] = {
                "diagnostics": {k: v for k, v in metrics.items() if k != "sha256"},
                "audited_balance_max_mw": audit["max_recomputed_balance_mw"],
                "projection_imbalance_max_mw": audit["max_projection_imbalance_mw"],
            }
            b = solution["balance"]
            flags = b.utc_start[(b.unmodelled_generation_mw + b.unmodelled_absorption_mw) > 1e-5].unique()
            if len(flags) != metrics["diagnostic_quarters"]:
                raise ValueError("Artificial energy flags differ from archived run")
            clean.loc[flags] = False
    if tuple(solutions) != configurations(plan):
        raise ValueError("Unmatched independent configurations")
    report["max_control_deviation"] = _control(reference / "joint", solutions[plan["design"]["reference"]])
    report["diagnostic_union_utc"] = [t.isoformat() for t in clock[~clean]]
    published, estimates, report["jao_reconciliation"] = check_published(
        folder, domain, monitors, evidence, window=window)
    meters, hourly, report["meter_evidence"] = measurements(root, window)
    report["jao_meter_comparison_mw"] = _physical(meters, hourly, cuts(estimates), full)
    for name, solution in solutions.items():
        score = report["cases"][name]
        for label, keep in (("all", full), ("common_without_diagnostics", clean)):
            if not keep.any():
                score[label] = None
                continue
            if label != "all" and clean.all():
                score[label] = {"identical_to": "all"}
                continue
            flow = _physical(meters, hourly, cuts(solution["projected_flows"]), keep)
            score[label] = {**_market(observations, solution, original[1], published, keep),
                            "meters_mw": flow}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--window", choices=("august", "october"), required=True)
    for option in ("reference", "settlement", "swedish", "output"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(args.root, args.reference, args.window, args.settlement, args.swedish)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(result, indent=2, allow_nan=False, ensure_ascii=False) + "\n")
    print(len(result["cases"]), "verified cases")
