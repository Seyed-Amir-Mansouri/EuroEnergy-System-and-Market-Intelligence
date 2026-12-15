"""Shared NESO and Elexon settlement clocks for the replay and its archive audit."""

import numpy as np
import pandas as pd


def _settlement_times(days, periods):
    if (not days.str.fullmatch(r"\d{4}-\d{2}-\d{2}", na=False).all()
            or not pd.api.types.is_integer_dtype(periods) or not periods.between(1, 50).all()):
        raise ValueError("Invalid GB settlement date or period")
    midnight = pd.to_datetime(days, format="%Y-%m-%d").dt.tz_localize("Europe/London")
    # London settlement days contain 46, 48 or 50 half-hours. Count elapsed time in UTC.
    times = midnight.dt.tz_convert("UTC") + pd.to_timedelta((periods-1)*30, unit="min")
    if not times.dt.tz_convert("Europe/London").dt.normalize().equals(midnight):
        raise ValueError("GB settlement period outside the local day")
    return times


def demand_series(records):
    rows = pd.DataFrame(records)
    stamps = _settlement_times(rows.SETTLEMENT_DATE, rows.SETTLEMENT_PERIOD)
    if stamps.duplicated().any() or not np.isfinite(rows.ND).all():
        raise ValueError("Invalid national demand settlement periods")
    return pd.Series(rows.ND.to_numpy(), index=pd.DatetimeIndex(stamps), name="Load")


def _timestamps(values):
    if not values.str.contains(r"(?:Z|[+-]\d{2}:?\d{2})$", na=False).all():
        raise ValueError("Elexon timestamps require an explicit UTC offset")
    return pd.to_datetime(values, format="ISO8601", utc=True)


def generation_versions(records):
    """Keep distinct publications. Detect duplicates after resolving offsets to UTC."""
    rows = pd.DataFrame(records)
    rows["startTime"] = _timestamps(rows.startTime)
    rows["publishTime"] = _timestamps(rows.publishTime)
    if (rows.duplicated(["fuelType", "startTime", "publishTime"]).any()
            or not rows.fuelType.str.strip().str.len().gt(0).all() or not np.isfinite(rows.generation).all()
            or not rows.startTime.eq(rows.startTime.dt.floor("30min")).all()
            or "dataset" in rows and not rows.dataset.eq("FUELHH").all()):
        raise ValueError("Conflicting Elexon publication vintages or invalid generation")
    if "settlementDate" in rows or "settlementPeriod" in rows:
        if (not {"settlementDate", "settlementPeriod"}.issubset(rows)
                or not _settlement_times(rows.settlementDate, rows.settlementPeriod).equals(rows.startTime)):
            raise ValueError("Elexon delivery time disagrees with the GB settlement period")
    return rows
