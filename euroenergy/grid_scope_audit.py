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


def compare_swiss_grid_scopes(regional_dir, europe_dir, output):
    regional_summary, regional = _read_scope(regional_dir)
    europe_summary, europe = _read_scope(europe_dir)
    if regional_summary.get("network_scope", "regional") != "regional" or europe_summary.get("network_scope") != "europe":
        raise ValueError("The audit requires one regional and one European grid replay")
    allocation_fields = {"swiss_allocation": "uniform", "canton_component": "both", "canton_boundaries_sha256": None}
    if any(regional_summary.get(key, default) != europe_summary.get(key, default)
           for key, default in allocation_fields.items()):
        raise ValueError("The two grid scopes must use the same Swiss allocation method")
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
    return _compare_flows((uniform_summary, uniform), (canton_summary, canton), ("uniform", "canton"),
                          "grid_allocation_comparison", output)


def _compare_flows(reference_run, experiment_run, names, filename, output):
    reference_summary, reference = reference_run
    experiment_summary, experiment = experiment_run
    reference_name, experiment_name = names
    common = ("start", "end_exclusive", "resolution_minutes", "market_manifest_sha256", "operator_sha256")
    if any(reference_summary.get(key) != experiment_summary.get(key) for key in common):
        raise ValueError("Grid replays must use the same time window, market archive and operator inputs")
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
            scores[case] = {**metrics, **_net_position_error(estimates.loc[eligible, case], observed.loc[eligible])}
            records.append({"sample": label, "border": "ALL", "estimate": case, **metrics})
            for border in SWISS_BORDERS:
                mask = eligible & (estimates.index.get_level_values("border") == border)
                records.append({
                    "sample": label, "border": border, "estimate": case, **_errors(estimates[case], observed, mask),
                })
        samples[label] = scores
    summary = {
        **{key: reference_summary[key] for key in common},
        f"{reference_name}_grid_diagnostic_periods": reference_summary["grid_diagnostic_periods"],
        f"{experiment_name}_grid_diagnostic_periods": experiment_summary["grid_diagnostic_periods"],
        "samples": samples,
    }
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(records).to_csv(output / f"{filename}.csv", index=False)
    (output / f"{filename}.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
