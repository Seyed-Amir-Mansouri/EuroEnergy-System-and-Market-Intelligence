"""Descriptive June 2026 sensitivity on the incomplete 45-area market. Ineligible for replication."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
import pandas as pd

from euroenergy import bulgarian_replay, routing_borders, validation_plan
from euroenergy.european_comparison import _matched_inputs, compare_europe
from euroenergy.french_nuclear_replay import audit, clear
from euroenergy.grid import MARKET_AREA
from euroenergy.history import AS_OBSERVED
from euroenergy.nordic_replay import _market_tables, _reference_study, verified_archive
from euroenergy.nordic_validation import _control, _panel
from euroenergy.replay_coverage import _market_map
from euroenergy.replay_integrity import TOLERANCE_MW, _check_dispatch, _metrics
from euroenergy.routing_plan import INVENTORY, PLAN_DIGEST, read_routing_plan
from euroenergy.sources import COUNTRIES, PRICE_ZONES, _sha256
from euroenergy.zonal_comparison import _price_metrics


MISSING = {"BA", "MD"}
KEYS = ("price_eur_per_mwh", "spread_eur_per_mwh", "generation",
        "generation_excluding_realised_output_proxies", "free_commercial_exchange")


def check_partial(plan, name, summary):
    case = plan["cases"][name]
    areas = {MARKET_AREA.get(c, c) for c in COUNTRIES if c not in {"AL", "UA"}}
    for country in case["splits"]:
        areas.remove(country)
        areas.update(PRICE_ZONES[country])
    if (len(areas) != case["areas"] or areas-MISSING != set(summary["market_areas"])
            or len(summary["market_areas"]) != len(areas)-2
            or summary["market_corridors"] != {"joint": 88, "national-eur": 65}[name]
            or summary["price_panel"]["plan_sha256"] != PLAN_DIGEST):
        raise ValueError("This diagnostic requires the exact June area omissions and source plan")


def controls(reference, data, plan, clock):
    folders = [reference / name for name in ("joint", "national-eur")]
    summaries = [json.loads((f / "summary.json").read_bytes()) for f in folders]
    if validation_plan.check_settings(plan, folders, summaries) != "june":
        raise ValueError("Only June can use this diagnostic")
    for folder, summary in zip(folders, summaries, strict=True):
        check_partial(plan, folder.name, summary)
    try:
        validation_plan.check_cases(plan, folders, summaries)
    except ValueError as exc:
        reason = str(exc)
    else:
        raise ValueError("A qualifying panel must use the frozen comparison")
    with TemporaryDirectory() as tmp:
        report = compare_europe(folders[0], folders[1:], INVENTORY, Path(tmp)/"partial.json", data=data)
    for seen, expected in ((report["observed_zones"], plan["observed_zones"]),
                           (report["domestic_spreads"], plan["internal_spreads"]),
                           (report["dispatch_panel"]["commercial_corridors"], plan["commercial_corridors"])):
        if len(seen) != len(expected) or set(map(tuple, seen)) != set(map(tuple, expected)):
            raise ValueError("Changed observation panel")
    if (report["quarters"] != 672 or "frozen_plan" in report
            or not all(np.isfinite(v["elapsed_seconds"]) and v["elapsed_seconds"] > 0
                       for v in report["results"].values())):
        raise ValueError("Invalid partial comparison")
    market = _market_tables(folders[0], summaries[0], report, clock)
    return report, reason, market


def run_cases(output, reference, original, limits, clock, report):
    solutions = {}
    for case in ("reference", "both"):
        market = bulgarian_replay.apply(original, limits, case, clock=clock)
        primary, elapsed = clear(market, market[2], clock=clock)
        if case == "reference":
            report["control_differences"] = _control(reference / "joint", primary)
        start = perf_counter()
        rerouted = bulgarian_replay.minimum_gross(market, primary, clock=clock)
        elapsed_second = perf_counter()-start
        result = {"changed_limits": list(bulgarian_replay.CASES[case]), "files": {}}
        report["cases"][case] = result
        folder = output / case
        folder.mkdir()
        for name, frame in {**primary, "minimum_gross": rerouted}.items():
            path = folder / (name+".csv")
            frame.to_csv(path, index=name != "balance", index_label="utc_start", lineterminator="\n")
            result["files"][name] = _sha256(path)
        # Keep runtime separate so a second execution can compare the entire numerical report.
        times = {"clear_seconds": elapsed, "minimum_gross_seconds": elapsed_second}
        (folder / "runtime.json").write_text(json.dumps(times, indent=2)+"\n", encoding="utf-8")
        print(case, times, flush=True)
        for label, trades in (("primary", primary["transfers"]), ("minimum_gross", rerouted)):
            solution = {**primary, "transfers": trades}
            checks = audit(solution, market, market[2], clock=clock)
            result[label] = {k: checks[k] for k in ("max_balance_difference_mw", "unserved_mwh",
                                                    "artificial_supply_mwh", "artificial_absorption_mwh")}
            result[label]["gross_exchange_mwh"] = float(trades.abs().values.sum()/4)
            solutions[case, label] = solution
    return solutions


def regional_score(trades, borders, evidence, keep):
    result = {}
    for (product, a, b), target in evidence.items():
        if product != "A09":
            continue
        name = a+"--"+b
        pred = trades[name]
        hourly = target.index.equals(keep.index[::4])
        mask = keep
        if not pred.index.equals(keep.index) or not np.isfinite(pred).all() or not np.isfinite(target).all():
            raise ValueError("Incomplete schedule or model delivery")
        if hourly:
            pred = pred.resample("h").mean()
            mask = keep.resample("h").sum().eq(4)
        if not pred.index.equals(target.index):
            raise ValueError("Incompatible schedule clocks")
        result[name] = {"fixed": bool(borders.loc[name, "fixed_trade"]), "minutes": 60 if hourly else 15,
                        "error": _metrics(pred.to_frame(name), target.to_frame(name), mask)}
    return result


def metrics(simulated, supplied, trades, observations, keep):
    prices, pairs, generation, exchanges = observations
    non_proxy = generation.loc[:, ~generation.columns.get_level_values(1).isin(AS_OBSERVED)]
    result = _price_metrics(prices, simulated[prices.columns], pairs, keep)
    return {"quarters": result["quarters"], "price_eur_per_mwh": result["price_eur_per_mwh"],
            "spread_eur_per_mwh": result["spread_eur_per_mwh"], "generation": _metrics(supplied, generation, keep),
            "generation_excluding_realised_output_proxies": _metrics(supplied, non_proxy, keep),
            "free_commercial_exchange": _metrics(trades, exchanges, keep)}


def score(reference, archive, comparison, report, market, solutions, targets, clock):
    observations = _panel(archive, reference, comparison, clock=clock)
    if not np.isfinite(observations[3].values).all():
        raise ValueError("Require complete observations on all 27 free corridors")
    national = reference / "national-eur"
    summary = json.loads((national / "summary.json").read_bytes())
    _, mapping = _market_map(pd.read_csv(national / "coverage.csv"), summary)
    model, _, _ = _matched_inputs(national, summary, observations[0], mapping)
    _, gen, exchanges, _ = _check_dispatch(national, summary, clock)
    exchanges.columns = ["--".join(link) for link in exchanges.columns]
    all_times = pd.Series(True, index=clock)
    clean = ~clock.isin(pd.to_datetime(comparison["diagnostic_union_utc"], utc=True))
    for solution in solutions.values():
        rows = solution["balance"]
        flags = (rows.unmodelled_generation_mw+rows.unmodelled_absorption_mw).gt(TOLERANCE_MW)
        clean &= ~flags.groupby(rows.utc_start).any().loc[clock].to_numpy()
    report["diagnostic_union_utc"] = [t.isoformat() for t in clock[~clean]]
    if not clean.any():
        raise ValueError("No common quarters without artificial balancing")
    for flag, keep in (("all", all_times), ("common_without_diagnostics", pd.Series(clean, index=clock))):
        report["national"][flag] = metrics(model, gen, exchanges, observations, keep)
        for (case, label), solution in solutions.items():
            prices = solution["balance"].pivot(index="utc_start", columns="area", values="simulated_price_eur_per_mwh")
            generation = solution["dispatch"].T.groupby([market[1].country, market[1].fuel]).sum().T
            trades = solution["transfers"]
            values = metrics(prices, generation, trades, observations, keep)
            values["regional_a09"] = regional_score(trades, market[3], targets, keep)
            report["cases"][case][label][flag] = values
    for name, record in (("national-eur", report["national"]), ("joint", report["cases"]["reference"]["primary"])):
        for key in KEYS:
            observed = comparison["results"][name]["all"][key]
            calculated = record["all"][key]
            if any(not np.isclose(calculated[k], value, atol=1e-6, rtol=0) for k, value in observed.items()):
                raise ValueError(f"{name} control score differs for {key}")


def run(data, reference, output):
    plan = read_routing_plan()
    clock, _ = _reference_study("june")
    archive = verified_archive(reference, data, window="june")
    comparison, reason, original = controls(reference, data, plan, clock)
    evidence = routing_borders.inventory()["june"]
    limits = routing_borders.limits(data, "june", evidence["limits"])
    report = {"schema_version": 1, "purpose": "partial_geography_diagnostic_only", "forecast_eligible": False,
              "qualifies_for_replication": False, "source_plan_sha256": PLAN_DIGEST, "rejection": reason,
              "missing_areas": sorted(MISSING), "window": plan["windows"]["june"],
              "areas": len(original[0].columns), "corridors": len(original[3]),
              "controls": {k: {field: row[field] for field in ("market_areas", "market_corridors", "sha256",
                           "market_unserved_mwh", "energy_balance")} for k, row in comparison["results"].items()},
              "border_receipts": {k: v["receipt_sha256"] for k, v in evidence.items()},
              "country_fuels": len(comparison["dispatch_panel"]["country_fuels"]),
              "excluded_proxy_fuels": sorted(AS_OBSERVED), "national": {}, "cases": {}}
    output.mkdir(parents=True, exist_ok=False)
    solutions = run_cases(output, reference, original, limits, clock, report)
    targets = routing_borders.measurements(data, "june", evidence["observations"])
    score(reference, archive, comparison, report, original, solutions, targets, clock)
    with (output / "partial-diagnostic.json").open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
