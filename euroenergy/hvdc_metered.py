"""Compare a modeled HVDC link with ENTSO-E directional physical flow measurements."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.entsoe_schedule import API_URL, EIC, STEP, _exchange_periods
from euroenergy.replay import _quarter_hour
from euroenergy.sources import _sha256


def _metered_direction(path, origin, destination):
    blocks = []
    for start, end, step, values in _exchange_periods(path.read_bytes(), origin, destination, "A11"):
        if (values < 0).any():
            raise ValueError(f"Expected nonnegative directional measurements in {path.name}")
        blocks.append(pd.DataFrame({
            "utc_start": pd.date_range(start, end, freq=step, inclusive="left"),
            "duration_minutes": int(step / pd.Timedelta(minutes=1)),
            "directional_mw": values,
        }))
    if not blocks:
        raise ValueError(f"No directional physical flow in {path.name}")
    rows = pd.concat(blocks, ignore_index=True).sort_values("utc_start").reset_index(drop=True)
    ends = rows.utc_start + pd.to_timedelta(rows.duration_minutes, unit="min")
    if ends.shift().gt(rows.utc_start).any():
        raise ValueError(f"Overlapping measurement intervals in {path.name}")
    return rows


def _errors(rows, models):
    scores = {}
    for model in models:
        error = rows[model] - rows.metered_mw
        hours = rows.duration_minutes / 60
        scores[model] = {
            "mae_mw": float(np.average(error.abs(), weights=hours)),
            "bias_mw": float(np.average(error, weights=hours)),
            "net_energy_error_mwh": float((error * hours).sum()),
        }
    return scores


def compare_hvdc_metered(grid_dir, forward_xml, reverse_xml, output, *, entsoe_zones=None):
    """Score the schedule and modeled flows on common native measurement intervals."""
    grid_dir, forward_xml, reverse_xml, output = map(Path, (grid_dir, forward_xml, reverse_xml, output))
    if grid_dir.resolve() == output.resolve():
        raise ValueError("The metered comparison output must differ from the HVDC replay directory")
    summary_path, quarters_path = grid_dir / "summary.json", grid_dir / "hvdc_grid_quarters.csv"
    replay = json.loads(summary_path.read_bytes())
    zones = replay["positive_direction"] if entsoe_zones is None else entsoe_zones
    origin, destination = zones
    begin, end = map(_quarter_hour, (replay["start"], replay["end_exclusive"]))
    timeline = pd.date_range(begin, end, freq=STEP, inclusive="left", name="utc_start")
    models = ["schedule_mw", "free_flow_mw", "fixed_flow_mw"]
    quarters = pd.read_csv(quarters_path)
    if not set(models).issubset(quarters):
        raise ValueError("Compare a free-flow and schedule-fixed HVDC replay")
    quarters["utc_start"] = pd.to_datetime(quarters.utc_start, utc=True, format="mixed")
    quarters = quarters.set_index("utc_start").sort_index()
    if not quarters.index.equals(timeline):
        raise ValueError("The modeled HVDC intervals must cover the declared quarter-hour window")
    if not quarters.market_diagnostic.isin([True, False]).all():
        raise ValueError("The modeled HVDC intervals need boolean market diagnostic flags")

    keys = ["utc_start", "duration_minutes"]
    forward = _metered_direction(forward_xml, origin, destination)
    reverse = _metered_direction(reverse_xml, destination, origin)
    meters = forward.merge(reverse, on=keys, suffixes=("_forward", "_reverse"), validate="one_to_one")
    meters["metered_mw"] = meters.directional_mw_forward - meters.directional_mw_reverse
    meters["utc_end"] = meters.utc_start + pd.to_timedelta(meters.duration_minutes, unit="min")
    meters = meters.loc[meters.utc_start.ge(begin) & meters.utc_end.le(end)]
    if meters.empty:
        raise ValueError("No common physical measurement intervals fit inside the modeled window")
    aligned = []
    for row in meters.itertuples(index=False):
        periods = quarters.loc[(quarters.index >= row.utc_start) & (quarters.index < row.utc_end)]
        values = periods[models]
        compared = np.isfinite(values.to_numpy(dtype=float)).all()
        aligned.append({
            **row._asdict(), **values.mean(skipna=False).to_dict(),
            "market_diagnostic": bool(periods.market_diagnostic.any()),
            "matched": bool(compared and np.isfinite(row.metered_mw)),
        })
    periods = pd.DataFrame(aligned)
    matched = periods.loc[periods.matched]
    clean = matched.loc[~matched.market_diagnostic]
    summary = {
        "study": "hvdc_metered_flow_comparison", "border": replay["border"], "branch": replay["branch"],
        "positive_direction": replay["positive_direction"], "start": begin.isoformat(), "end_exclusive": end.isoformat(),
        "expected_hours": (end - begin).total_seconds() / 3600,
        "matched_hours": float(matched.duration_minutes.sum() / 60), "matched_intervals": len(matched),
        "diagnostic_free_intervals": len(clean), "native_minutes": sorted(meters.duration_minutes.unique().tolist()),
        "scores": _errors(matched, models) if len(matched) else {},
        "scores_without_market_diagnostics": _errors(clean, models) if len(clean) else {},
        "measurement_source": {"endpoint": API_URL, "document_type": "A11", "business_type": "A66",
                               "out_domain": EIC[origin], "in_domain": EIC[destination]},
        "input_sha256": {str(path): _sha256(path) for path in (summary_path, quarters_path, forward_xml, reverse_xml)},
    }
    if list(zones) != replay["positive_direction"]:
        summary["measurement_source"]["positive_direction"] = list(zones)
    output.mkdir(parents=True, exist_ok=True)
    periods.to_csv(output / "hvdc_metered_intervals.csv", index=False)
    (output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return summary
