"""Compare interval cash flows for solar and solar-plus-storage sites."""

import hashlib
import io
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import sparse
from scipy.optimize import Bounds, LinearConstraint, milp

from euroenergy.replay import _quarter_hour
from euroenergy.scorecard import OBSERVED


HOURS_PER_INTERVAL = 0.25
INPUTS = [
    "available_solar_mw", "import_limit_mw", "export_limit_mw",
    "import_tariff_eur_per_mwh", "export_tariff_eur_per_mwh",
]


@dataclass(frozen=True)
class Battery:
    power_mw: float
    energy_mwh: float
    charge_efficiency: float = 0.95
    discharge_efficiency: float = 0.95
    discharge_cost_eur_per_mwh: float = 2.0

    def __post_init__(self):
        if (not np.isfinite(list(asdict(self).values())).all() or self.power_mw <= 0 or self.energy_mwh <= 0
                or not 0 < self.charge_efficiency <= 1 or not 0 < self.discharge_efficiency <= 1
                or self.discharge_cost_eur_per_mwh < 0):
            raise ValueError("Battery power and energy must be positive, efficiencies in (0, 1], and cost nonnegative")


def _battery_dispatch(site, price, battery):
    """Keep inverter modes and grid import/export mutually exclusive."""
    n = len(site)
    identity = sparse.eye(n, format="csc")
    previous = sparse.diags(np.ones(n - 1), -1, shape=(n, n), format="csc") if n > 1 else sparse.csc_matrix((1, 1))
    available = site.available_solar_mw.to_numpy()
    import_limit = site.import_limit_mw.to_numpy()
    export_limit = site.export_limit_mw.to_numpy()
    imported = price + site.import_tariff_eur_per_mwh.to_numpy()
    exported = price - site.export_tariff_eur_per_mwh.to_numpy()
    p, dt = battery.power_mw, HOURS_PER_INTERVAL
    charge_in = -dt * battery.charge_efficiency * identity
    # Columns are solar export, solar charge, grid charge, discharge, end SoC,
    # battery charging mode and connection importing mode.
    matrix = sparse.bmat([
        [identity, identity, None, None, None, None, None],
        [None, identity, identity, None, None, -p * identity, None],
        [None, None, None, identity, None, p * identity, None],
        [identity, None, None, identity, None, None, sparse.diags(export_limit)],
        [None, None, identity, None, None, None, -sparse.diags(import_limit)],
        [None, charge_in, charge_in, dt / battery.discharge_efficiency * identity, identity - previous, None, None],
    ], format="csc")
    zeros = np.zeros(n)
    upper = np.r_[available, zeros, np.full(n, p), export_limit, zeros, zeros]
    lower = np.r_[np.full(5 * n, -np.inf), zeros]
    energy = np.full(n, battery.energy_mwh)
    energy[-1] = 0.0
    limits = Bounds(0, np.r_[
        np.minimum(available, export_limit), np.minimum(available, p), np.minimum(import_limit, p),
        np.minimum(export_limit, p), energy, np.ones(2 * n),
    ])
    objective = dt * np.r_[-exported, zeros, imported, battery.discharge_cost_eur_per_mwh - exported, np.zeros(3 * n)]
    result = milp(
        objective, integrality=np.r_[np.zeros(5 * n, dtype=int), np.ones(2 * n, dtype=int)],
        bounds=limits, constraints=LinearConstraint(matrix, lower, upper),
        options={"mip_rel_gap": 1e-7},
    )
    if not result.success:
        raise ValueError(f"Battery dispatch failed: {result.message}")
    return np.maximum(0, result.x.reshape(7, n)[:5])


def _dispatch_case(site, price, battery=None):
    dt = HOURS_PER_INTERVAL
    if battery is None:
        solar_export = np.where(
            price >= site.export_tariff_eur_per_mwh, np.minimum(site.available_solar_mw, site.export_limit_mw), 0.0,
        )
        solar_charge = grid_charge = discharge = state = np.zeros(len(site))
        wear_rate = 0.0
    else:
        solar_export, solar_charge, grid_charge, discharge, state = _battery_dispatch(site, price, battery)
        wear_rate = battery.discharge_cost_eur_per_mwh
    export = solar_export + discharge
    sales = export * price * dt
    purchases = grid_charge * price * dt
    grid_fees = (export * site.export_tariff_eur_per_mwh + grid_charge * site.import_tariff_eur_per_mwh) * dt
    wear = discharge * wear_rate * dt
    intervals = site.assign(
        **{OBSERVED: price}, solar_export_mw=solar_export, solar_charge_mw=solar_charge,
        grid_import_mw=grid_charge, battery_discharge_mw=discharge, end_soc_mwh=state,
        export_mw=export, unused_solar_mw=(site.available_solar_mw - solar_export - solar_charge).clip(lower=0),
        market_sales_eur=sales, market_purchases_eur=purchases, grid_tariff_eur=grid_fees,
        battery_discharge_cost_eur=wear, operating_margin_eur=sales - purchases - grid_fees - wear,
    )
    direct_solar = float(solar_export.sum() * dt)
    summary = {
        "potential_solar_mwh": float(site.available_solar_mw.sum() * dt),
        "unused_solar_mwh": float(intervals.unused_solar_mw.sum() * dt),
        "direct_solar_export_mwh": direct_solar,
        "solar_to_battery_mwh": float(solar_charge.sum() * dt),
        "battery_discharge_mwh": float(discharge.sum() * dt),
        "grid_import_mwh": float(grid_charge.sum() * dt),
        "grid_export_mwh": float(export.sum() * dt),
        "direct_solar_capture_price_eur_per_mwh": (
            float(np.dot(solar_export, price) * dt / direct_solar) if direct_solar else None
        ),
        **{column: float(intervals[column].sum()) for column in (
            "market_sales_eur", "market_purchases_eur", "grid_tariff_eur",
            "battery_discharge_cost_eur", "operating_margin_eur",
        )},
    }
    return intervals, summary


def _aligned_index(rows, timeline, label):
    timestamps = rows.utc_start.astype("string")
    if not timestamps.str.endswith(("Z", "+00:00"), na=False).all():
        raise ValueError(f"{label} needs explicit UTC timestamps")
    index = pd.DatetimeIndex(pd.to_datetime(timestamps, format="ISO8601", utc=True))
    if not index.equals(index.floor("15min")):
        raise ValueError(f"{label} timestamps must be on the UTC quarter-hour clock")
    aligned = rows.set_index(index.rename("utc_start")).drop(columns="utc_start")
    aligned = aligned.loc[(aligned.index >= timeline[0]) & (aligned.index <= timeline[-1])].sort_index()
    if not aligned.index.equals(timeline):
        raise ValueError(f"{label} must contain exactly one record for each requested quarter-hour")
    return aligned


def run_site_comparison(replay_dir, profiles_path, output, zone, start, end, battery):
    first, last = map(_quarter_hour, (start, end))
    if first >= last:
        raise ValueError("The study start must precede the exclusive end")
    timeline = pd.date_range(first, last, freq="15min", inclusive="left", name="utc_start")
    replay_dir = Path(replay_dir)
    price_source = (replay_dir / "price_comparison.csv").read_bytes()
    prices = pd.read_csv(io.BytesIO(price_source))
    section = prices.loc[prices.observed_zone.eq(zone) & prices.geography_match.eq("same_area")]
    section = _aligned_index(section, timeline, f"Observed prices for {zone}")
    price = section[OBSERVED].to_numpy(dtype=float)
    if not np.isfinite(price).all() or not section.native_minutes.isin((15, 30, 60)).all():
        raise ValueError(f"Observed prices for {zone} must be finite and have a supported source resolution")

    profiles_source = Path(profiles_path).read_bytes()
    profiles = pd.read_csv(io.BytesIO(profiles_source), usecols=["utc_start", "site", *INPUTS], dtype={"site": "string"})
    if profiles.site.isna().any() or profiles.site.nunique() < 2:
        raise ValueError("The comparison needs named profiles for at least two sites")
    values = profiles[INPUTS].apply(pd.to_numeric)
    if not np.isfinite(values.to_numpy(dtype=float)).all() or values.lt(0).any().any():
        raise ValueError("Solar availability, connection limits and tariffs must be finite and nonnegative")
    profiles[INPUTS] = values

    rows, counts = [], []
    for name, records in profiles.groupby("site", sort=True):
        site = _aligned_index(records[["utc_start", *INPUTS]], timeline, f"Site {name}")
        for design, storage in (("solar", None), ("solar_plus_battery", battery)):
            intervals, metrics = _dispatch_case(site, price, storage)
            rows.append(intervals.assign(site=name, design=design).reset_index())
            counts.append({"site": name, "design": design, **metrics})
    summary = {
        "study": "historical_site_operating_margin_with_perfect_foresight",
        "zone": zone, "start": first.isoformat(), "end_exclusive": last.isoformat(), "intervals": len(timeline),
        "market_price_native_minutes": sorted(int(value) for value in section.native_minutes.unique()),
        "market_price_source_license": sorted(section.source_license.dropna().unique().tolist()),
        "market_prices_sha256": hashlib.sha256(price_source).hexdigest(),
        "site_profiles_sha256": hashlib.sha256(profiles_source).hexdigest(),
        "battery": asdict(battery), "results": counts,
    }
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    pd.concat(rows, ignore_index=True).to_csv(output / "site_dispatch.csv", index=False)
    pd.DataFrame(counts).to_csv(output / "site_comparison.csv", index=False)
    (output / "site_comparison.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
