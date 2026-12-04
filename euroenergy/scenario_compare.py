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
    return price, balance


def compare_scenarios(baseline, candidate, output, *, start=None, end=None):
    """Score paired quarters, counting repeated archive windows without expanding them to CSV."""
    baseline, candidate, output = map(Path, (baseline, candidate, output))
    if output.resolve() in (baseline.resolve(), candidate.resolve()):
        raise ValueError("The comparison output must differ from the input scenario directories")
    roots = (baseline, candidate)
    summaries = [json.loads((root / "summary.json").read_text(encoding="utf-8")) for root in roots]
    calendars = [_read_archive_index(root, summary) for root, summary in zip(roots, summaries, strict=True)]
    keys = ["utc_start", "intervals"]
    if not calendars[0][keys].equals(calendars[1][keys]):
        raise ValueError("The two scenario archives must cover the same UTC quarters and window boundaries")
    calendar = calendars[0].assign(candidate_window=calendars[1].window)
    archive_start, archive_end = calendar.utc_start.iat[0], calendar.utc_end.iat[-1]
    first = archive_start if start is None else _quarter_hour(start)
    stop = archive_end if end is None else _quarter_hour(end)
    if not archive_start <= first < stop <= archive_end:
        raise ValueError("The comparison period must be nonempty and within both scenario archives")
    quarter = pd.Timedelta(minutes=15)
    selected = calendar.loc[calendar.utc_start.lt(stop) & calendar.utc_end.gt(first)]
    offsets = ((first - selected.utc_start) // quarter).clip(lower=0)
    limits = ((stop - selected.utc_start) // quarter).clip(upper=selected.intervals)
    pairs = selected[["window", "candidate_window"]].assign(offset=offsets, limit=limits).value_counts(sort=False)

    areas = pd.Index(summaries[0]["areas"], name="area")
    other_areas = pd.Index(summaries[1]["areas"])
    if (areas.empty or not areas.is_unique or not other_areas.is_unique or areas.hasnans or other_areas.hasnans
            or set(areas) != set(other_areas)):
        raise ValueError("The two scenario archives must contain the same distinct market areas")
    reorder = other_areas.get_indexer(areas)
    energy = np.zeros((2, len(ENERGY_FIELDS), len(areas)))
    clean_prices = np.zeros((2, len(areas)))
    absolute_changes = np.zeros(len(areas))
    diagnostic_count = [0, 0]
    clean_count = 0
    with ZipFile(baseline / ARCHIVE_NAME) as left, ZipFile(candidate / ARCHIVE_NAME) as right:
        baseline_read = lru_cache(maxsize=32)(lambda window: _read_price_window(left, summaries[0], window))
        candidate_read = lru_cache(maxsize=32)(lambda window: _read_price_window(right, summaries[1], window))
        for (base_window, case_window, offset, limit), repeats in pairs.items():
            base_price, base_balance = baseline_read(base_window)
            case_price, case_balance = candidate_read(case_window)
            if min(len(base_price), len(case_price)) < limit:
                raise ValueError("A committed scenario window extends beyond its archived array")
            within = slice(offset, limit)
            base_balance, case_balance = base_balance[:, within], case_balance[:, within, reorder]
            base_diagnostic = (base_balance > DIAGNOSTIC_TOLERANCE_MW).any(axis=(0, 2))
            case_diagnostic = (case_balance > DIAGNOSTIC_TOLERANCE_MW).any(axis=(0, 2))
            clean = ~(base_diagnostic | case_diagnostic)
            clean_count += int(clean.sum()) * int(repeats)
            diagnostic_count[0] += int(base_diagnostic.sum()) * int(repeats)
            diagnostic_count[1] += int(case_diagnostic.sum()) * int(repeats)
            base_clean = base_price[within][clean]
            case_clean = case_price[within, reorder][clean]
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
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        table, report = Path(temp) / "scenario_area_comparison.csv", Path(temp) / "scenario_comparison.json"
        frame.to_csv(table)
        result["area_comparison_sha256"] = _sha256(table)
        report.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        for path in (table, report):
            path.replace(output / path.name)
    return result
