"""Separate the ALEGrO commercial route and construct Core hub positions."""

import numpy as np
import pandas as pd

from euroenergy.flow_based import _read_period_csv


BORDER = "BE--DE-LU"
ROUTE = "ALEGrO"
CORE_AREAS = {"AT", "BE", "CZ", "DE-LU", "FR", "HR", "HU", "NL", "PL", "RO", "SI", "SK"}
LIMIT_COLUMNS = ["other_forward_mw", "other_reverse_mw", "alegro_forward_mw", "alegro_reverse_mw"]


class AlegroRoutes:
    def __init__(self, path, timeline, corridors, areas):
        if (BORDER not in corridors.index or ROUTE in corridors.index or bool(corridors.loc[BORDER, "fixed_trade"])
                or corridors.loc[BORDER, ["origin", "destination"]].tolist() != ["BE", "DE-LU"]):
            raise ValueError(f"ALEGrO route limits require one optimized {BORDER} corridor oriented from BE to DE-LU")
        rows, self.sha256 = _read_period_csv(path, timeline, ["utc_start", *LIMIT_COLUMNS], "ALEGrO route limits")
        self.limits = rows.set_index("utc_start", verify_integrity=True).apply(pd.to_numeric)
        if not np.isfinite(self.limits.to_numpy(dtype=float)).all() or self.limits.lt(0).any().any():
            raise ValueError("Both directions of each route need finite nonnegative capacity in MW")
        missing = timeline.difference(self.limits.index)
        if len(missing):
            raise ValueError(f"ALEGrO route limits are missing {len(missing)} replay periods, starting {missing[0].isoformat()}")

        self.border_index = corridors.index.get_loc(BORDER)
        self.corridors = pd.concat([corridors, corridors.loc[[BORDER]].rename(index={BORDER: ROUTE})])
        self.positions = pd.DataFrame(
            0.0, index=[*[area for area in areas if area in CORE_AREAS], "ALBE", "ALDE"],
            columns=self.corridors.index,
        )
        for corridor in corridors.itertuples():
            if corridor.origin in CORE_AREAS and corridor.destination in CORE_AREAS:
                self.positions.at[corridor.origin, corridor.Index] = 1.0
                self.positions.at[corridor.destination, corridor.Index] = -1.0
        self.positions.loc[["ALBE", "ALDE"], ROUTE] = [1.0, -1.0]

    def bounds(self, period, lower, upper):
        other_forward, other_reverse, dc_forward, dc_reverse = self.limits.loc[period, LIMIT_COLUMNS]
        lower[self.border_index], upper[self.border_index] = -other_reverse, other_forward
        return np.append(lower, -dc_reverse), np.append(upper, dc_forward)
