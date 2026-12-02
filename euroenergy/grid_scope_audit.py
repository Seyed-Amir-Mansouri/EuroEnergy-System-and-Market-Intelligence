"""Compare physical grid footprints on the same Swiss border observations."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.regional_grid import SWISS_BORDERS, TIMESTAMP, _errors


OBSERVED = "swissgrid_physical_mw"
SCHEDULE = "market_schedule_mw"
FLOW_COLUMNS = ["model_before_mw", "model_after_mw"]


def _read_scope(directory):
    directory = Path(directory)
    summary = json.loads((directory / "nodal_scorecard.json").read_text(encoding="utf-8"))
    rows = pd.read_csv(
        directory / "nodal_border_comparison.csv", parse_dates=[TIMESTAMP],
        usecols=[TIMESTAMP, "border", OBSERVED, SCHEDULE, *FLOW_COLUMNS, "eligible_for_scoring"],
    ).set_index([TIMESTAMP, "border"], verify_integrity=True).sort_index()
    timeline = pd.date_range(
        summary["start"], summary["end_exclusive"], freq=f"{summary['resolution_minutes']}min", inclusive="left",
    )
    expected = pd.MultiIndex.from_product([timeline, sorted(SWISS_BORDERS)], names=[TIMESTAMP, "border"])
    if not rows.index.equals(expected):
        raise ValueError(f"{directory.name} does not cover the expected grid periods and borders")
    if not np.isfinite(rows[[SCHEDULE, *FLOW_COLUMNS]].to_numpy(dtype=float)).all():
        raise ValueError(f"{directory.name} contains missing or non-finite model results")
    if not rows.eligible_for_scoring.isin((False, True)).all():
        raise ValueError(f"{directory.name} has invalid diagnostic flags")
    return summary, rows


def _net_position_error(estimate, observed):
    errors = (estimate - observed).unstack("border").reindex(columns=list(SWISS_BORDERS)).dropna()
    if errors.empty:
        return {"complete_periods": 0, "net_exchange_mae_mw": None, "net_component_of_squared_error": None}
    net = errors.sum(axis=1)
    total_squared = float(errors.pow(2).to_numpy().sum())
    return {
        "complete_periods": len(errors),
        "net_exchange_mae_mw": float(net.abs().mean()),
        "net_component_of_squared_error": float(net.pow(2).sum() / (len(errors.columns) * total_squared))
        if total_squared else None,
    }


def _same_swiss_allocation(first, second):
    fields = {"swiss_allocation": "uniform", "canton_component": "both", "canton_boundaries_sha256": None}
    return all(first.get(key, default) == second.get(key, default) for key, default in fields.items())


def _anchor_settings(summary):
    return {
        "enabled": summary.get("swiss_schedule_anchor", False),
        "redispatch_allowance_pct": summary.get("swiss_schedule_redispatch_allowance_pct", 0.0),
    }


def compare_swiss_grid_scopes(regional_dir, europe_dir, output):
    regional_summary, regional = _read_scope(regional_dir)
    europe_summary, europe = _read_scope(europe_dir)
    if regional_summary.get("network_scope", "regional") != "regional" or europe_summary.get("network_scope") != "europe":
        raise ValueError("The audit requires one regional and one European grid replay")
    if not _same_swiss_allocation(regional_summary, europe_summary):
        raise ValueError("The two grid scopes must use the same Swiss allocation method")
    if _anchor_settings(regional_summary) != _anchor_settings(europe_summary):
        raise ValueError("The two grid scopes must use the same schedule anchor setting")
    if regional_summary.get("ac_rating_factor", 1.0) != europe_summary.get("ac_rating_factor", 1.0):
        raise ValueError("The two grid scopes must use the same AC rating factor")
    return _compare_flows((regional_summary, regional), (europe_summary, europe), ("regional", "europe"),
                          "grid_scope_comparison", output)


def compare_swiss_grid_allocations(uniform_dir, canton_dir, output):
    uniform_summary, uniform = _read_scope(uniform_dir)
    canton_summary, canton = _read_scope(canton_dir)
    if (uniform_summary.get("network_scope") != "europe" or canton_summary.get("network_scope") != "europe"
            or uniform_summary.get("swiss_allocation", "uniform") != "uniform"
            or canton_summary.get("swiss_allocation") != "cantons"):
        raise ValueError("The audit requires uniform and canton allocation runs on the European network")
    if any(uniform_summary[key] != canton_summary[key] for key in ("areas", "buses", "branches")):
        raise ValueError("The allocation runs must use the same grid footprint")
    if _anchor_settings(uniform_summary) != _anchor_settings(canton_summary):
        raise ValueError("The allocation runs must use the same schedule anchor setting")
    if uniform_summary.get("ac_rating_factor", 1.0) != canton_summary.get("ac_rating_factor", 1.0):
        raise ValueError("The allocation runs must use the same AC rating factor")
    return _compare_flows((uniform_summary, uniform), (canton_summary, canton), ("uniform", "canton"),
                          "grid_allocation_comparison", output)


def compare_swiss_grid_anchors(unanchored_dir, anchored_dir, output):
    baseline_summary, baseline = _read_scope(unanchored_dir)
    anchored_summary, anchored = _read_scope(anchored_dir)
    if (baseline_summary.get("network_scope") != "europe" or anchored_summary.get("network_scope") != "europe"
            or baseline_summary.get("swiss_schedule_anchor", False) or not anchored_summary.get("swiss_schedule_anchor")):
        raise ValueError("The audit requires standard and schedule-anchored runs on the European network")
    if (not _same_swiss_allocation(baseline_summary, anchored_summary)
            or any(baseline_summary[key] != anchored_summary[key] for key in ("areas", "buses", "branches"))):
        raise ValueError("The anchor runs must use the same grid footprint and Swiss allocation")
    if baseline_summary.get("ac_rating_factor", 1.0) != anchored_summary.get("ac_rating_factor", 1.0):
        raise ValueError("The anchor runs must use the same AC rating factor")
    return _compare_flows((baseline_summary, baseline), (anchored_summary, anchored), ("baseline", "anchored"),
                          "grid_anchor_comparison", output)


def compare_swiss_ac_ratings(baseline_dir, adjusted_dir, output):
    baseline_summary, baseline = _read_scope(baseline_dir)
    adjusted_summary, adjusted = _read_scope(adjusted_dir)
    factor = adjusted_summary.get("ac_rating_factor", 1.0)
    if (baseline_summary.get("network_scope") != "europe" or adjusted_summary.get("network_scope") != "europe"
            or baseline_summary.get("ac_rating_factor", 1.0) != 1.0
            or not np.isfinite(factor) or factor <= 0 or factor == 1.0):
        raise ValueError("The audit requires European replays with baseline and adjusted AC ratings")
    if (not _same_swiss_allocation(baseline_summary, adjusted_summary)
            or _anchor_settings(baseline_summary) != _anchor_settings(adjusted_summary)
            or any(baseline_summary[key] != adjusted_summary[key] for key in ("areas", "buses", "branches"))):
        raise ValueError("The rating runs must use the same grid footprint, allocation and schedule anchor")
    if not baseline.index.equals(adjusted.index) or not np.allclose(
        baseline.model_before_mw, adjusted.model_before_mw, rtol=0, atol=1e-4,
    ):
        raise ValueError("The rating runs must have identical pre-redispatch border flows within numerical tolerance")
    return _compare_flows((baseline_summary, baseline), (adjusted_summary, adjusted), ("baseline", "adjusted"),
                          "grid_ac_rating_comparison", output)


def _compare_flows(reference_run, experiment_run, names, filename, output):
    reference_summary, reference = reference_run
    experiment_summary, experiment = experiment_run
    reference_name, experiment_name = names
    common = ("start", "end_exclusive", "resolution_minutes", "market_manifest_sha256", "operator_sha256")
    if any(reference_summary.get(key) != experiment_summary.get(key) for key in common):
        raise ValueError("Grid replays must use the same time window, market archive and operator inputs")
    if reference_summary.get("supplemental_hvdc_sha256") != experiment_summary.get("supplemental_hvdc_sha256"):
        raise ValueError("Grid replays must use the same supplemental HVDC links")
    for column in (OBSERVED, SCHEDULE):
        if not np.allclose(reference[column], experiment[column], rtol=0, atol=1e-8, equal_nan=True):
            raise ValueError("Observed flows and market schedules must match across the two grid replays")
    before, after = FLOW_COLUMNS
    estimates = pd.DataFrame({
        "commercial_schedule": reference[SCHEDULE],
        f"{reference_name}_before": reference[before], f"{reference_name}_after": reference[after],
        f"{experiment_name}_before": experiment[before], f"{experiment_name}_after": experiment[after],
    })
    observed = reference[OBSERVED].where(np.isfinite(reference[OBSERVED]))
    both_clean = reference.eligible_for_scoring & experiment.eligible_for_scoring
    records, samples = [], {}
    for label, eligible in (("all_periods", pd.Series(True, index=observed.index)), ("both_without_diagnostics", both_clean)):
        scores = {}
        for case in estimates:
            metrics = _errors(estimates[case], observed, eligible)
            metrics["schedule_mae_mw"] = _errors(
                estimates[case], reference[SCHEDULE], eligible & observed.notna(),
            )["mae_mw"]
            scores[case] = {**metrics, **_net_position_error(estimates.loc[eligible, case], observed.loc[eligible])}
            records.append({"sample": label, "border": "ALL", "estimate": case, **metrics})
            for border in SWISS_BORDERS:
                mask = eligible & (estimates.index.get_level_values("border") == border)
                schedule_error = _errors(estimates[case], reference[SCHEDULE], mask & observed.notna())
                records.append({
                    "sample": label, "border": border, "estimate": case, **_errors(estimates[case], observed, mask),
                    "schedule_mae_mw": schedule_error["mae_mw"],
                })
        samples[label] = scores
    summary = {
        **{key: reference_summary[key] for key in common},
        f"{reference_name}_grid_diagnostic_periods": reference_summary["grid_diagnostic_periods"],
        f"{experiment_name}_grid_diagnostic_periods": experiment_summary["grid_diagnostic_periods"],
        "schedule_anchors": {reference_name: _anchor_settings(reference_summary),
                             experiment_name: _anchor_settings(experiment_summary)},
        "ac_rating_factors": {reference_name: reference_summary.get("ac_rating_factor", 1.0),
                              experiment_name: experiment_summary.get("ac_rating_factor", 1.0)},
        "samples": samples,
    }
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(records).to_csv(output / f"{filename}.csv", index=False)
    (output / f"{filename}.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
