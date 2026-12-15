"""Pair quarter-hour model dispatch with exactly one observation per native interval."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from scripts.verify_foundation import require


ROLES = ("national", "joint", "candidate")
SAMPLES = ("all", "clean", "flagged")
QUARTER = pd.Timedelta(minutes=15)


@dataclass(frozen=True)
class NativeBlock:
    minutes: int
    labels: pd.DataFrame
    missing_starts: pd.DataFrame


def validate_clock(clock):
    require(isinstance(clock, pd.DatetimeIndex) and len(clock) == 672 and str(clock.tz) == "UTC"
            and clock[0].dayofweek == 0 and clock[0] == clock[0].normalize()
            and clock.equals(pd.date_range(clock[0], periods=672, freq=QUARTER)),
            "Require one complete Monday UTC week")


def native_errors(blocks, models, diagnostic, *, generation):
    """Match MW on the source clock, preserving absent, null and net withdrawal cells.

    Every modeled quarter in a native interval has the same duration. If any one
    quarter is flagged, that entire source interval belongs to the flagged slice.
    """
    require(set(models) == set(ROLES) and type(generation) is bool, "Require all three roles and one MW product")
    ref = models["joint"]
    validate_clock(ref.index)
    require(isinstance(diagnostic, pd.Series) and diagnostic.index.equals(ref.index) and diagnostic.dtype == bool,
            "Unmatched diagnostic clock")
    require(ref.columns.is_unique and len(ref.columns) and isinstance(ref.columns, pd.MultiIndex)
            and ref.columns.nlevels == 2, "Require unique paired columns")
    for frame in models.values():
        require(frame.index.equals(ref.index) and frame.columns.equals(ref.columns)
                and np.isfinite(frame.to_numpy()).all(), "Mismatched or missing model cells")
    result, seen = {}, set()
    for block in blocks:
        minutes, measured, absent = block.minutes, block.labels, block.missing_starts
        require(type(minutes) is int and minutes in ((15, 30, 60) if generation else (15,))
                and str(minutes) not in result, "Invalid or repeated native frequency")
        n = minutes//15
        require(measured.index.equals(ref.index[::n]) and measured.columns.is_unique
                and len(measured.columns) and set(measured.columns) <= set(ref.columns)
                and seen.isdisjoint(measured.columns), "Unmatched native series or clock")
        seen.update(measured.columns)
        require(absent.index.equals(measured.index) and absent.columns.equals(measured.columns)
                and absent.to_numpy().dtype == bool, "Missing timestamp evidence")
        raw, missing = measured.to_numpy(dtype=float), absent.to_numpy()
        require(not np.isinf(raw).any() and np.isnan(raw[missing]).all(), "Invalid native reading or imputation")
        null = np.isnan(raw) & ~missing
        negative = (raw < 0) if generation else np.zeros_like(missing)
        valid = ~(negative | null | missing)
        flagged = diagnostic.to_numpy().reshape(-1, n).any(axis=1)
        # Compare average modeled MW, never the average of quarter-hour absolute errors.
        differences = {role: model.loc[:, measured.columns].to_numpy().reshape(len(raw), n, -1).mean(axis=1)-raw
                       for role, model in models.items()}
        slices = {}
        for sample, selected in zip(SAMPLES, (np.ones_like(flagged), ~flagged, flagged), strict=True):
            use = selected[:, None] & valid
            losses = {}
            for role, residual in differences.items():
                values = residual[use]
                losses[role] = dict(absolute_mw_sum=float(np.abs(values).sum()), signed_mw_sum=float(values.sum()))
            slices[sample] = dict(expected=int(selected.sum())*raw.shape[1], paired=int(use.sum()),
                                  missing_timestamps=int(missing[selected].sum()), null_values=int(null[selected].sum()),
                                  negative_net=int(negative[selected].sum()), losses=losses)
        missing_series = {}
        for i in np.flatnonzero(~valid.all(axis=0)):
            key = "--".join(measured.columns[i])
            missing_series[key] = dict(missing_timestamps=int(missing[:, i].sum()), null_values=int(null[:, i].sum()),
                                       negative_net=int(negative[:, i].sum()))
        result[str(minutes)] = dict(series=raw.shape[1], samples=slices, missing_series=missing_series)
    require(seen == set(ref.columns), "Native coverage omits a series")
    return result


def summarize(blocks, sample):
    """One week. Preserve empty groups instead of assigning them a zero loss."""
    require(sample in SAMPLES and blocks, "Missing sample")
    rows = [b["samples"][sample] for b in blocks.values()]
    counts = {key: sum(r[key] for r in rows) for key in
              ("expected", "paired", "missing_timestamps", "null_values", "negative_net")}
    n = counts["paired"]
    require(counts["expected"] == n+counts["missing_timestamps"]+counts["null_values"]+counts["negative_net"],
            "Unaccounted native intervals")
    losses = {}
    for role in ROLES:
        losses[role] = dict(mae_mw=sum(r["losses"][role]["absolute_mw_sum"] for r in rows)/n if n else None,
                            bias_mw=sum(r["losses"][role]["signed_mw_sum"] for r in rows)/n if n else None)
    return dict(**counts, losses=losses, complete=n > 0 and counts["expected"] == n)
