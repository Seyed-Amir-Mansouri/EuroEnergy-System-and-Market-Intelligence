"""Italian geographic market areas and directional SDAC offer limits, March 2026."""

import hashlib
from io import BytesIO
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.sources import PRICE_ZONES

PRICE = "prices/2026_03_EnergyPrices_12.1.D_r3.1.zip"
LIMITS = "implicit-capacity/2026_03_OfferedTransferCapacitiesImplicit_11.1_r3.1.zip"
TRANSIT = "IT-SACODC"
SACOI = frozenset(("IT-Centre-North", "IT-Sardinia"))
ZONES = PRICE_ZONES["IT"]
EIC = {BIDDING_ZONE_EIC[area]: area for area in (*ZONES, TRANSIT)}


def _archive(root, name, timeline):
    raw = (Path(root) / "raw/entsoe" / name).read_bytes()
    identifiers = ["Area"] if name == PRICE else ["OutArea", "InArea"]
    value = "Price[Currency/MWh]" if name == PRICE else "Capacity[MW]"
    columns = ["DateTime(UTC)", "ContractType", "ResolutionCode", "Sequence", "UpdateTime(UTC)", value]
    columns += [prefix + field for prefix in identifiers for field in ("Code", "TypeCode")]
    if name == PRICE:
        columns.append("Currency")
    rows = pd.read_csv(BytesIO(raw), sep="\t", compression="zip", usecols=columns, dtype={"Sequence": "string"})
    rows = rows.loc[rows.ContractType.eq("Day-ahead")].copy()
    for prefix in identifiers:
        rows[prefix] = rows[prefix + "Code"].map(EIC)
        rows = rows.loc[rows[prefix].isin(ZONES if name == PRICE else EIC.values())]
    rows["utc"] = pd.to_datetime(rows["DateTime(UTC)"], utc=True)
    rows = rows.loc[rows.utc.ge(timeline[0]) & rows.utc.lt(timeline[-1] + pd.Timedelta(minutes=15))]
    if (rows.empty or any(not rows[k + "TypeCode"].eq("BZN").all() for k in identifiers)
            or not rows.ResolutionCode.eq("PT15M").all() or not rows.Sequence.fillna("").str.strip().eq("").all()
            or (name == PRICE and not rows.Currency.eq("EUR").all()) or not np.isfinite(rows[value]).all()):
        raise ValueError(f"Unexpected ENTSO-E area type, delivery resolution, sequence, value or unit in {name}")
    updates = pd.to_datetime(rows["UpdateTime(UTC)"], utc=True)
    if updates.isna().any():
        raise ValueError("Missing ENTSO-E update timestamp")
    matrix = rows.pivot(index="utc", columns=identifiers, values=value).sort_index()
    if name == PRICE:
        matrix.columns = matrix.columns.get_level_values(0)
    if not matrix.index.equals(timeline) or not np.isfinite(matrix.to_numpy()).all():
        raise ValueError(f"Missing ENTSO-E quarters for {name}")
    return matrix, {"archive": name, "sha256": hashlib.sha256(raw).hexdigest(),
                    "min_update_utc": updates.min().isoformat(), "max_update_utc": updates.max().isoformat(),
                    "native_minutes": 15, "unit": "EUR/MWh" if name == PRICE else "MW",
                    "use": "retrospective only, updates are not first-publication records"}


def italian_prices(root, timeline):
    matrix, receipt = _archive(root, PRICE, timeline)
    if set(matrix) != set(ZONES):
        raise ValueError("Expected seven Italian geographic bidding-zone prices")
    return {zone: (matrix[zone], 15, "ENTSO-E 12.1.D, see ENTSO-E reuse terms") for zone in ZONES}, receipt


def internal_pairs(spec):
    return [(a, b) for a, b in spec["borders"] if b in ZONES]


def _bounds(matrix, pairs):
    """SACOI is a lossless through-transfer limited by the weaker of its two directed legs."""
    expected = set()
    values = {}
    for a, b in pairs:
        for origin, target in ((a, b), (b, a)):
            path = [(origin, TRANSIT), (TRANSIT, target)] if {a, b} == SACOI else [(origin, target)]
            expected.update(path)
            if set(path).difference(matrix.columns):
                raise ValueError(f"Missing directional capacity for {origin} to {target}")
            values[origin, target] = matrix[path].min(axis=1)
    if (set(matrix.columns) != expected or matrix.columns.has_duplicates or matrix.lt(0).any().any()
            or not np.isfinite(matrix.to_numpy()).all()):
        raise ValueError("Invalid Italian commercial transfer inventory or capacity")
    forward, reverse = {}, {}
    for pair in pairs:
        a, b = sorted(pair)
        key = f"{a}--{b}"
        forward[key], reverse[key] = values[a, b], values[b, a]
    return pd.DataFrame(reverse), pd.DataFrame(forward)


def transfer_limits(root, timeline, spec):
    matrix, receipt = _archive(root, LIMITS, timeline)
    reverse, forward = _bounds(matrix, internal_pairs(spec))
    receipt.update(commercial_legs=len(matrix.columns) // 2, sacoi="Minimum directional offer across IT-SACODC")
    return (reverse, forward), receipt
