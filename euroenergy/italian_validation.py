"""Evaluate the Italian market and regional grid against separate Terna series."""

import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from euroenergy import terna
from euroenergy.grid import Grid, load_grid, physical_dispatch
from euroenergy.grid_zones import load_grid_with_country_assignments
from euroenergy.italian_market import ZONES, internal_pairs, italian_prices, transfer_limits
from euroenergy.italian_replay import CORSICA, MESSINA, italian_grid
from euroenergy.sources import GRID_FILES, _sha256
from euroenergy.zonal_comparison import _generation, _price_metrics, _prices, _scores
from euroenergy.zonal_flow import _cut_signs, _regional_inputs
from euroenergy.zonal_inputs import STEP, read_registry


def _control_grid(grid):
    # Keep the cut measurements and zero-injection nodes identical in both models.
    buses = grid.buses.copy()
    buses.loc[buses.country.eq("IT") | (buses.index == CORSICA), "area"] = "IT"
    return Grid(buses, grid.branches, grid.excluded)


def _paths(grid, pairs):
    return {(a, b): _cut_signs(grid, a, b) for a, b in pairs}


def _flow_run(folder, grid, pairs, timeline, split, hvdc=None):
    measurement = _paths(grid, pairs)
    region, powers, boundary = _regional_inputs(
        folder, grid if split else _control_grid(grid), "IT", list(ZONES) if split else ["IT"], timeline,
        preserve_net=True, extra_transit=[CORSICA],
    )
    return solve_cuts(region, powers, boundary, measurement, timeline, hvdc=hvdc, transit=(MESSINA, CORSICA))


def solve_cuts(region, powers, boundary, measurement, timeline, *, hvdc=None, transit=()):
    """Solve each quarter once and read all signed cuts from the same regional solution."""
    if len(powers) != len(timeline) or not measurement:
        raise ValueError("Incomplete dispatch or signed cut inventory")
    anchor = boundary.anchor(region)
    dc = {}
    if hvdc is not None:
        for pair, signs in measurement.items():
            branches = region.branches.loc[signs.index]
            if branches.kind.eq("links").all():
                if len(signs) != 1:
                    raise ValueError("Scheduled HVDC comparison requires one line per cut")
                dc[signs.index[0]] = hvdc[pair] * signs.iloc[0]
    scheduled = pd.DataFrame(dc, index=timeline)
    started = perf_counter()
    observations, diagnostics = [], []
    for quarter, dispatch in enumerate(powers):
        target = (anchor, boundary.targets[quarter])
        flows, buses = physical_dispatch(region, *dispatch, enforce_thermal=True, border_anchor=target,
                                        hvdc_setpoints=scheduled.iloc[quarter] if dc else None)
        residual = buses.balance_residual_mw.abs().max()
        if (residual > 1e-4 or (flows.abs() - region.branches.rating_mw).max() > 1e-5
                or (transit and buses.loc[list(transit)].abs().max().max() > 1e-4)):
            raise ValueError("Invalid regional branch loading, balance or transit injection")
        changes = boundary.changes(flows, quarter)
        diagnostics.append(dict(
            unserved_mw=buses.unserved_mw.sum(), residual_mw=residual,
            artificial_mw=buses.unmodelled_injection_mw.sum() + buses.unmodelled_withdrawal_mw.sum(),
            redispatch_mw=buses.up_mw.sum() + buses.down_mw.sum(),
            rerouted_border_mw=changes.groupby(boundary.border).sum().abs().sum()/2,
            net_deviation_mw=abs(changes.sum()),
        ))
        observations.append({pair: float(flows.loc[signs.index].dot(signs)) for pair, signs in measurement.items()})
    diagnostics = pd.DataFrame(diagnostics, index=timeline)
    checks = {
        "solve_seconds": perf_counter() - started, "fixed_hvdc": list(dc),
        "feasible_quarters": int(diagnostics[["unserved_mw", "artificial_mw"]].max(axis=1).le(1e-5).sum()),
        "artificial_mwh": float(diagnostics.artificial_mw.sum()/4),
        "unserved_mwh": float(diagnostics.unserved_mw.sum()/4),
        "redispatch_up_plus_down_mwh": float(diagnostics.redispatch_mw.sum()/4),
        "max_balance_residual_mw": float(diagnostics.residual_mw.max()),
        "max_national_net_change_mw": float(diagnostics.net_deviation_mw.max()),
        "rerouted_border_mwh": float(diagnostics.rerouted_border_mw.sum()/4),
        "original_boundary_limits": boundary.limits,
        "signed_branches": {"--".join(k): v.to_dict() for k, v in measurement.items()},
    }
    return pd.DataFrame(observations, index=timeline), diagnostics, checks


def _model_exchanges(folder, study, pairs, bounds, split):
    rows = pd.read_csv(folder / "border_exchanges.csv", parse_dates=["utc_start"])
    areas = ZONES if split else ["IT"]
    local = rows.origin.isin(areas)
    external = rows.loc[local ^ rows.destination.isin(areas)].copy()
    outward = external.origin.isin(areas)
    external["remote"] = external.destination.where(outward, external.origin)
    external["export"] = external.simulated_exchange_mw.where(outward, -external.simulated_exchange_mw)
    foreign = external.pivot(index="utc_start", columns="remote", values="export")
    if (set(foreign) != {"AT", "CH", "FR", "GR", "ME", "SI"} or not foreign.index.equals(study)
            or not np.isfinite(foreign.to_numpy()).all()
            or not external.fixed_trade.eq(external.remote.isin(["CH", "ME"])).all()):
        raise ValueError("Inconsistent Italian external borders")
    if not split:
        return None, foreign
    domestic = rows.loc[local & rows.destination.isin(areas)]
    reverse, forward = bounds
    if set(domestic.border) != set(reverse) or domestic.fixed_trade.any():
        raise ValueError("Invalid Italian market border inventory")
    for field, frame in (("lower_mw", -reverse), ("upper_mw", forward)):
        compared = domestic.pivot(index="utc_start", columns="border", values=field)
        if not compared.index.equals(study) or not np.allclose(compared[frame.columns], frame, rtol=0, atol=1e-6):
            raise ValueError("Italy was not cleared against the matched directional limits")
    model = domestic.pivot(index="utc_start", columns="border", values="simulated_exchange_mw")[forward.columns]
    if (not np.isfinite(model.to_numpy()).all() or model.gt(forward + 1e-5).any().any()
            or model.lt(-reverse - 1e-5).any().any()):
        raise ValueError("Out-of-range Italian market flow")
    return pd.DataFrame({(a, b): model["--".join(sorted((a, b)))] * (1 if a < b else -1)
                         for a, b in pairs}), foreign


def _cut_scores(actual, modeled, pairs):
    if not actual.index.equals(modeled.index) or set(actual) != set(pairs) or set(modeled) != set(pairs):
        raise ValueError("Inconsistent dates or cuts in Italian validation")
    by_cut = {"--".join(pair): _scores(actual[pair], modeled[pair]) for pair in pairs}
    return {"by_cut": by_cut, "mae_mw": float(np.mean([m["mae"] for m in by_cut.values()])),
            "count": sum(m["count"] for m in by_cut.values())}


def _common_settings(control, candidate):
    for key in ("start", "end_exclusive", "calibration_start", "market_input_manifest_sha256", "grid_interval",
                "bus_country_assignments", "transfer_case", "offer_case", "day_ahead_exchange_overrides",
                "hvdc_ratings_sha256", "alegro_route_limits", "flow_based_domain"):
        if control.get(key) != candidate.get(key):
            raise ValueError(f"Unmatched Italian comparison input {key}")
    if not control.get("market_input_manifest_sha256") or "hvdc_ratings_sha256" in control:
        raise ValueError("Need a replay manifest without grid snapshot overrides")


def compare_italy(root, baseline, candidates, registry, crosswalk, output, *, country_assignments=None, hvdc=False):
    """Run each model only once across all cuts. Read observations after the physical experiments."""
    root, output = Path(root), Path(output)
    if output.exists():
        raise FileExistsError(output)
    folders = [Path(p) for p in (baseline, *candidates)]
    if not candidates or len({p.name for p in folders}) != len(folders):
        raise ValueError("Expected distinct run names for control and candidates")
    summaries = [json.loads((p / "summary.json").read_bytes()) for p in folders]
    base = summaries[0]
    spec, registry_hash = read_registry(registry)
    if (spec["country"] != "IT" or "IT" not in base["market_areas"] or "zonal_reconstruction" in base):
        raise ValueError("Use the national control with the Italian registry")
    start, end = pd.Timestamp(base["start"]), pd.Timestamp(base["end_exclusive"])
    calibration = pd.Timestamp(base["calibration_start"])
    if (calibration != pd.Timestamp(spec["valid_from_utc"]) or end != pd.Timestamp(spec["valid_to_utc"])
            or start != calibration + pd.Timedelta(days=7) or end != start + pd.Timedelta(days=7)):
        raise ValueError("Use the registered March calibration and replay weeks")
    timeline = pd.date_range(calibration, end, freq=STEP, inclusive="left")
    study = timeline[timeline >= start]
    pairs = internal_pairs(spec)
    grid_dir = root / "grid"
    if country_assignments:
        network, evidence = load_grid_with_country_assignments(grid_dir, country_assignments, calibration, end)
    else:
        network, evidence = load_grid(grid_dir), None
    if evidence != base.get("bus_country_assignments"):
        raise ValueError("Mismatched country corrections")
    grid, assignments = italian_grid(network, grid_dir, crosswalk, spec, start, end)
    prices, source = italian_prices(root, timeline)
    actual = pd.DataFrame({z: prices[z][0].loc[study] for z in ZONES})
    bounds, limits = transfer_limits(root, study, spec)
    results, traces, exchanges = {}, {}, {}
    for i, (folder, summary) in enumerate(zip(folders, summaries, strict=True)):
        _common_settings(base, summary)
        split = i != 0
        if split:
            case = summary["zonal_reconstruction"]
            if (case.get("registry_sha256") != registry_hash or case["grid"] != assignments
                    or case["prices"] != source or case["limits"] != limits
                    or "additional_zonal_reconstructions" in summary):
                raise ValueError("Expected a matched Italy-only intervention")
            observed, model, diagnostic = _prices(folder, "IT", list(ZONES), study, True)
            if not np.allclose(observed, actual, atol=1e-6, rtol=0):
                raise ValueError("Italian price observations changed")
        else:
            clearing = pd.read_csv(folder / "zonal_clearing.csv", parse_dates=["utc_start"])
            national = clearing.loc[clearing.area.eq("IT")].set_index("utc_start", verify_integrity=True).sort_index()
            if not national.index.equals(study):
                raise ValueError("Incomplete Italian control")
            model = pd.DataFrame({z: national.simulated_price_eur_per_mwh for z in ZONES})
            diagnostic = national.diagnostic_interval
        schedules, exports = _model_exchanges(folder, study, pairs, bounds, split)
        exchanges[folder.name] = schedules, exports
        checks = {}
        for mode in (["free", "scheduled_dc"] if split and hvdc else ["free"]):
            print(f"Solving {folder.name} {mode} on {len(study)} quarters", flush=True)
            traces[folder.name, mode], _, checks[mode] = _flow_run(
                folder, grid, pairs, study, split, hvdc=schedules if mode == "scheduled_dc" else None,
            )
        elapsed = folder / "replay_seconds.txt"
        results[folder.name] = {
            "prices": _price_metrics(actual, model, pairs, pd.Series(True, index=study)),
            "market_diagnostics": int(diagnostic.sum()), "market_areas": len(summary["market_areas"]),
            "market_corridors": summary["market_corridors"],
            "market_unserved_mwh": summary["market_unserved_mwh"],
            "market_unmodelled_balance_mwh": summary["market_unmodelled_balance_mwh"],
            "replay_seconds": float(elapsed.read_text(encoding="ascii")) if elapsed.exists() else None,
            "grid": checks,
            "inputs_sha256": {f: _sha256(folder / f) for f in (
                "summary.json", "zonal_clearing.csv", "generation_dispatch.csv", "price_comparison.csv",
                "border_exchanges.csv")},
        }
    calibration_check = terna.generation_check(root / "raw/terna")
    data, meters = terna.comparison_data(root / "raw/terna", pairs, study)
    if calibration_check["input_sha256"]["ActualGeneration"] != meters["ActualGeneration"]["sha256"]:
        raise ValueError("Generation source changed between calibration and evaluation")
    market, meters["MarketLoad"] = terna.demand(root / "raw/terna", study, "MarketLoad")
    total, meters["TotalLoad"] = terna.demand(root / "raw/terna", study)
    gap = total.sum(axis=1) - market.sum(axis=1)
    self_consumption = data["ActualGeneration"]["Self-consumption"]
    physical = data["PhysInternalFlow"]
    for i, folder in enumerate(folders):
        result = results[folder.name]
        schedules, exports = exchanges[folder.name]
        result["generation_including_self_consumption_mw"] = _generation(
            folder, list(ZONES) if i else ["IT"], data["ActualGeneration"].sum(axis=1))
        result["generation_excluding_self_consumption_mw"] = _generation(
            folder, list(ZONES) if i else ["IT"], data["ActualGeneration"].drop(columns="Self-consumption").sum(axis=1))
        areas = list(ZONES) if i else ["IT"]
        rows = pd.read_csv(folder / "zonal_clearing.csv", parse_dates=["utc_start"])
        domestic = rows.loc[rows.area.isin(areas)]
        demand = domestic.pivot(index="utc_start", columns="area", values="demand_mw")
        if set(demand) != set(areas) or not np.isfinite(demand.to_numpy()).all():
            raise ValueError("Incomplete Italian market demand")
        result["market_load_mw"] = _scores(market.sum(axis=1), demand.sum(axis=1))
        result["domestic_unserved_mwh"] = float(domestic.unserved_mw.sum()/4)
        result["external_schedule_mw"] = {
            z: _scores(data["SchedForeignExchg"][z], exports[z]) for z in sorted(exports)
        }
        if schedules is not None:
            result["internal_schedule_mw"] = _cut_scores(data["SchedInternalExchg"], schedules, pairs)
        for mode, record in result["grid"].items():
            record["metered_flow"] = _cut_scores(physical, traces[folder.name, mode], pairs)
    report = {
        "schema_version": 1, "study": "italian_zone_reconstruction", "quarters": len(study),
        "start": start.isoformat(), "end_exclusive": end.isoformat(), "registry_sha256": registry_hash,
        "generation_scale": "Inferred GW to MW from calibration balance, includes self-consumption",
        "generation_scale_check": calibration_check,
        "total_less_market_vs_self_consumption_mw": _scores(self_consumption, gap),
        "meter_direction": "positive in the Terna arrow direction", "fixed_external": ["CH", "ME"],
        "external_not_modelled": ["Corsica", "MT"], "control": folders[0].name, "results": results,
        "grid_sha256": {name: _sha256(grid_dir / name) for name in GRID_FILES},
        "prices": source, "limits": limits, "validation_sources": meters,
        "published_schedule_vs_meter": _cut_scores(physical, data["SchedInternalExchg"], pairs),
    }
    output.parent.mkdir(exist_ok=True, parents=True)
    with output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
    return report
