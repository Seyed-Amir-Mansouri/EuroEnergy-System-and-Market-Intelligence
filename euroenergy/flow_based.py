"""Normalized, time-varying constraints on zonal net export."""

import hashlib
import io
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class FlowBasedConstraints:
    ptdf: pd.DataFrame
    ram_mw: pd.Series


def _read_period_csv(path, timeline, columns, label):
    source = Path(path).read_bytes()
    text_columns = {"utc_start", "constraint", "area"} & set(columns)
    rows = pd.read_csv(io.BytesIO(source), usecols=columns, dtype={column: "string" for column in text_columns})
    if not rows.utc_start.str.endswith(("Z", "+00:00"), na=False).all():
        raise ValueError(f"{label} timestamps need an explicit UTC offset")
    rows["utc_start"] = pd.to_datetime(rows.utc_start, format="ISO8601", utc=True)
    if not rows.utc_start.eq(rows.utc_start.dt.floor("15min")).all():
        raise ValueError(f"{label} timestamps must be on the UTC quarter-hour clock")
    rows = rows.loc[rows.utc_start.isin(timeline)]
    return rows, hashlib.sha256(source).hexdigest()


class FlowBasedDomain:
    def __init__(self, path, timeline, areas):
        columns = ["utc_start", "constraint", "area", "ptdf", "ram_mw"]
        rows, self.sha256 = _read_period_csv(path, timeline, columns, "Flow-based domain")
        if rows[["constraint", "area"]].isna().any().any():
            raise ValueError("Flow-based domain rows need both a constraint and a market area")
        if rows.duplicated(["utc_start", "constraint", "area"]).any():
            raise ValueError("Flow-based domain contains duplicate period, constraint and area rows")
        unknown = set(rows.area) - set(areas)
        if unknown:
            raise ValueError(f"Unknown flow-based market areas: {', '.join(sorted(unknown))}")
        values = rows[["ptdf", "ram_mw"]].apply(pd.to_numeric)
        if not np.isfinite(values.to_numpy(dtype=float)).all():
            raise ValueError("PTDFs and remaining available margins must be finite")
        rows = rows.assign(**values)
        grouped = rows.groupby(["utc_start", "constraint"], sort=False)
        if grouped.ram_mw.nunique().gt(1).any():
            raise ValueError("Each flow-based constraint needs one margin per delivery period")
        missing = timeline.difference(pd.DatetimeIndex(rows.utc_start.unique()))
        if len(missing):
            raise ValueError(f"Flow-based domain is missing {len(missing)} replay periods, starting {missing[0].isoformat()}")
        self._periods = rows.groupby("utc_start", sort=False)

    def at(self, period):
        rows = self._periods.get_group(period)
        ptdf = rows.pivot(index="constraint", columns="area", values="ptdf").fillna(0.0)
        margins = rows.drop_duplicates("constraint").set_index("constraint").ram_mw
        return FlowBasedConstraints(ptdf, margins.reindex(ptdf.index))
