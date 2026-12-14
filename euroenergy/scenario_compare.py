"""Compare compact scenario archives on a shared UTC timeline."""

import json
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.chronological import HOURS
from euroenergy.replay import _quarter_hour
from euroenergy.scenario_run import ARCHIVE_NAME, BALANCE_FIELDS, INDEX_NAME, _load_archive_window, _read_archive_index
from euroenergy.sources import _sha256


DISPATCH_FIELDS = ("unserved", *BALANCE_FIELDS)
ENERGY_FIELDS = ("unserved_mwh", "unmodelled_generation_mwh", "unmodelled_absorption_mwh")
DIAGNOSTIC_TOLERANCE_MW = 1e-5


def _read_price_window(archive, summary, window):
    arrays = _load_archive_window(archive, window, ("price", *DISPATCH_FIELDS),
                                  "market_artificial_balance_intervals" in summary)
    price = arrays["price"]
    if price.ndim != 2 or price.shape[1] != len(summary["areas"]):
        raise ValueError(f"Scenario window {window} price columns do not match the declared areas")
    if any(array.shape != price.shape or not np.isfinite(array).all() for array in arrays.values()):
        raise ValueError(f"Scenario window {window} has inconsistent or non-finite arrays")
    balance = np.stack([arrays[name] for name in DISPATCH_FIELDS], axis=0)
    if (balance < -DIAGNOSTIC_TOLERANCE_MW).any():
        raise ValueError(f"Scenario window {window} contains negative unserved load or artificial balance")
    positions = pd.Index(summary["areas"])
    for local, parent in summary.get("prosumer_parent_areas", {}).items():
        balance[:, :, positions.get_loc(parent)] += balance[:, :, positions.get_loc(local)]
    return price, balance


def compare_scenarios(baseline, candidate, output, *, start=None, end=None, carrier="electricity"):
    """Score paired quarters, counting repeated archive windows without expanding them to CSV."""
    baseline, candidate, output = map(Path, (baseline, candidate, output))
    if output.resolve() in (baseline.resolve(), candidate.resolve()):
        raise ValueError("The comparison output must differ from the input scenario directories")
    roots = (baseline, candidate)
    summaries = [json.loads((root / "summary.json").read_text(encoding="utf-8")) for root in roots]
    calendars = [_read_archive_index(root, summary) for root, summary in zip(roots, summaries, strict=True)]
    starts = [calendar.utc_start.iat[0] for calendar in calendars]
    ends = [calendar.utc_end.iat[-1] for calendar in calendars]
    if (starts[0] != starts[1] or ends[0] != ends[1]) and (start is None or end is None):
        raise ValueError("Specify both comparison bounds when the scenario archives cover different UTC periods")
    archive_start, archive_end = max(starts), min(ends)
    first = archive_start if start is None else _quarter_hour(start)
    stop = archive_end if end is None else _quarter_hour(end)
    if not archive_start <= first < stop <= archive_end:
        raise ValueError("The comparison period must be nonempty and within both scenario archives")
    quarter = pd.Timedelta(minutes=15)
    boundaries = pd.DatetimeIndex([first, stop])
    for calendar in calendars:
        boundaries = boundaries.union(calendar.utc_start[calendar.utc_start.gt(first) & calendar.utc_start.lt(stop)])
    segments = pd.DataFrame({"intervals": (boundaries[1:] - boundaries[:-1]) // quarter})
    for label, calendar in zip(("baseline", "candidate"), calendars, strict=True):
        positions = calendar.utc_start.searchsorted(boundaries[:-1], side="right") - 1
        selected = calendar.iloc[positions]
        segments[f"{label}_window"] = selected.window.to_numpy()
        segments[f"{label}_offset"] = (boundaries[:-1] - pd.DatetimeIndex(selected.utc_start)) // quarter
    pairs = segments.value_counts(sort=False)

    if carrier not in {"electricity", "hydrogen", "synthetic fuel", "heat"}:
        raise ValueError("Select electricity, hydrogen, synthetic fuel or heat for the comparison")
    indices = [pd.Index(summary["areas"], name="area") for summary in summaries]
    columns = []
    for index, summary in zip(indices, summaries, strict=True):
        hydrogen = index.isin(summary.get("hydrogen_areas", ()))
        synthetic = index.isin(summary.get("synthetic_fuel_areas", ()))
        heat = index.isin(summary.get("heat_areas", ()))
        prosumer = index.isin(summary.get("prosumer_parent_areas", ()))
        carriers = {"electricity": ~(hydrogen | synthetic | heat | prosumer), "hydrogen": hydrogen,
                    "synthetic fuel": synthetic, "heat": heat}
        columns.append(np.flatnonzero(carriers[carrier]))
    areas, other_areas = (index[selected] for index, selected in zip(indices, columns, strict=True))
    if (areas.empty or not areas.is_unique or not other_areas.is_unique or areas.hasnans or other_areas.hasnans
            or set(areas) != set(other_areas)):
        raise ValueError(f"The two scenario archives must contain the same distinct {carrier} areas")
    baseline_columns, candidate_columns = columns[0], columns[1][other_areas.get_indexer(areas)]
    energy = np.zeros((2, len(ENERGY_FIELDS), len(areas)))
    clean_prices = np.zeros((2, len(areas)))
    absolute_changes = np.zeros(len(areas))
    diagnostic_count = [0, 0]
    clean_count = 0
    with ZipFile(baseline / ARCHIVE_NAME) as left, ZipFile(candidate / ARCHIVE_NAME) as right:
        baseline_read = lru_cache(maxsize=32)(lambda window: _read_price_window(left, summaries[0], window))
        candidate_read = lru_cache(maxsize=32)(lambda window: _read_price_window(right, summaries[1], window))
        for (intervals, base_window, base_offset, case_window, case_offset), repeats in pairs.items():
            base_price, base_balance = baseline_read(base_window)
            case_price, case_balance = candidate_read(case_window)
            base_end, case_end = base_offset + intervals, case_offset + intervals
            if base_end > len(base_price) or case_end > len(case_price):
                raise ValueError("A committed scenario window extends beyond its archived array")
            base_slice, case_slice = slice(base_offset, base_end), slice(case_offset, case_end)
            base_balance = base_balance[:, base_slice, baseline_columns]
            case_balance = case_balance[:, case_slice, candidate_columns]
            base_diagnostic = (base_balance > DIAGNOSTIC_TOLERANCE_MW).any(axis=(0, 2))
            case_diagnostic = (case_balance > DIAGNOSTIC_TOLERANCE_MW).any(axis=(0, 2))
            clean = ~(base_diagnostic | case_diagnostic)
            clean_count += int(clean.sum()) * int(repeats)
            diagnostic_count[0] += int(base_diagnostic.sum()) * int(repeats)
            diagnostic_count[1] += int(case_diagnostic.sum()) * int(repeats)
            base_clean = base_price[base_slice, baseline_columns][clean]
            case_clean = case_price[case_slice, candidate_columns][clean]
            clean_prices += repeats * np.stack([base_clean.sum(axis=0), case_clean.sum(axis=0)])
            absolute_changes += repeats * np.abs(case_clean - base_clean).sum(axis=0)
            energy += repeats * HOURS * np.stack([base_balance.sum(axis=1), case_balance.sum(axis=1)])

    frame = pd.DataFrame(index=areas)
    by_case = {}
    for i, label in enumerate(("baseline", "candidate")):
        for field, values in zip(ENERGY_FIELDS, energy[i], strict=True):
            frame[f"{label}_{field}"] = values
        frame[f"{label}_mean_clean_price_eur_per_mwh"] = clean_prices[i] / clean_count if clean_count else np.nan
        by_case[label] = {
            "name": summaries[i]["name"], "scenario_sha256": summaries[i]["scenario_sha256"],
            "window_archive_sha256": _sha256(roots[i] / ARCHIVE_NAME),
            "window_index_sha256": _sha256(roots[i] / INDEX_NAME),
            "market_diagnostic_quarters": diagnostic_count[i],
            **dict(zip(ENERGY_FIELDS, energy[i].sum(axis=1).tolist(), strict=True)),
        }
    for field in ENERGY_FIELDS:
        frame[f"change_{field}"] = frame[f"candidate_{field}"] - frame[f"baseline_{field}"]
    frame["mean_clean_price_change_eur_per_mwh"] = (
        frame.candidate_mean_clean_price_eur_per_mwh - frame.baseline_mean_clean_price_eur_per_mwh
    )
    frame["mean_absolute_clean_price_change_eur_per_mwh"] = absolute_changes / clean_count if clean_count else np.nan
    result = {
        "study": "paired_chronological_scenarios", "start": first.isoformat(),
        "end_exclusive": stop.isoformat(), "quarters": int((stop - first) // quarter),
        "paired_clean_quarters": clean_count, "areas": len(areas),
        "diagnostic_tolerance_mw": DIAGNOSTIC_TOLERANCE_MW,
        "mean_absolute_clean_price_change_eur_per_mwh": float(absolute_changes.mean() / clean_count) if clean_count else None,
        **by_case,
    }
    if any(summary.get(name) for summary in summaries for name in ("hydrogen_areas", "synthetic_fuel_areas", "heat_areas")):
        result["carrier"] = carrier
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        table, report = Path(temp) / "scenario_area_comparison.csv", Path(temp) / "scenario_comparison.json"
        frame.to_csv(table)
        result["area_comparison_sha256"] = _sha256(table)
        report.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        for path in (table, report):
            path.replace(output / path.name)
    return result
