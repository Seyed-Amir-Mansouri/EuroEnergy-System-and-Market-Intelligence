"""Preserve zonal balances while relocating Swiss nuclear offers and served demand."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.entsoe_outages import ARCHIVE_ITEM, _notice_snapshots, _read_month, outage_unit_caps
from euroenergy.grid import bus_weights
from euroenergy.nordic_archive import CLOCK
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256
from euroenergy.swiss_balance import _read_swissgrid_power
from euroenergy.swiss_configuration import build
from euroenergy.swiss_spatial import CANTON_GROUPS, _group_weights, _match_cantons
from euroenergy.swiss_unit_inventory import GOSGEN


CONFIG = Path("docs/benchmarks/march-2026-swiss-configuration.json")
CONFIG_DIGEST = "fe1b6aa7f03ffe06aa75cfda7bd601ceb6cad6098d2620bbbd99e38818c90ba8"
OUTAGES = Path("data/raw/entsoe/generation-outages")/f"2026_03_{ARCHIVE_ITEM}.zip"
OUTAGE_SHA = "c390323b25b306f2e5b4edef73b2f110d37df6e5992288b2d5f379942c1bd892"
WORKBOOK = Path("data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx")
WORKBOOK_SHA = "318631e66852431a7d1ddd662375e55b69b7d79d6cd7cc68a70502d15ce801b7"
CANTONS = Path("data/raw/swissgrid/cantons-2025.geojson")
BOUNDARIES_SHA = "d63e9f8e1798b8878c5f6e9e8fb143e7f1e85dbce4db0261ac65c3b63852ceb1"
CASES = ("high_voltage", "documented", "canton", "combined")
BASE_OFFER = 1753.73


def limits(assets):
    if _sha256(OUTAGES) != OUTAGE_SHA:
        raise ValueError("Different March outage archive")
    frame = _read_month(OUTAGES, OUTAGES.read_bytes(), "CH", include_flags=True)
    records = frame.loc[frame.production_type.eq("Nuclear")]
    if (len(records) != 8 or not records.area_type.eq("BZN/CTA").all()
            or not records.asset_code.isin(assets.index).all()):
        raise ValueError("Different Swiss generation notice population")
    clock = pd.DataFrame({"utc_start": CLOCK, "as_of_utc": CLOCK.floor("D")-pd.Timedelta(days=1)})
    visible = _notice_snapshots(clock, records)
    values = outage_unit_caps(clock, visible)
    caps = values.pivot(index="utc_start", columns="asset_code", values="available_capacity_mw")
    result = caps.reindex(index=CLOCK, columns=assets.index).fillna(assets.capacity_mw)
    if (not result["12W-0000000431-4"].eq(0.).all() or not result[GOSGEN].eq(0.).equals(
            pd.Series(CLOCK < pd.Timestamp("2026-03-23T12Z"), index=CLOCK))
            or result.gt(assets.capacity_mw).any().any()):
        raise ValueError("Unverified Swiss outage timing")
    evidence = {"outage_sha256": OUTAGE_SHA, "cutoff": "previous_utc_midnight",
                "versions_applied": {asset: sorted(set(map(int, group.version)))
                                     for asset, group in visible.groupby("asset_code")},
                "units_at_zero_quarters": result.eq(0.).sum().to_dict(),
                "cap_sha256": digest(result.to_numpy().tolist())}
    return result, evidence


def nuclear_shares(assets, caps, indices, column, base):
    """Allocate up to the static offer pro rata to notice-adjusted capacity. Leave any excess on base weights."""
    if (not caps.columns.equals(assets.index) or not np.isfinite(caps.values).all() or (caps.values < 0.).any()
            or not indices.is_unique or not np.isfinite(base).all() or base.min() < 0.
            or not np.isclose(base.sum(), 1., atol=1e-10, rtol=0)):
        raise ValueError("Invalid unit schedules or bus weights")
    dest = indices.get_indexer(assets[column])
    if np.any(dest < 0):
        raise ValueError("Unmatched Swiss bus")
    scale = np.maximum(BASE_OFFER, caps.sum(axis=1).values)
    fractions = caps.to_numpy()/scale[:, None]
    residual = np.maximum(0., 1.-fractions.sum(axis=1))
    weights = residual[:, None]*base
    for j, k in enumerate(dest):
        weights[:, k] += fractions[:, j]
    if not np.allclose(weights.sum(axis=1), 1., atol=1e-10, rtol=0):
        raise ValueError("Nonconserving unit weights")
    return weights, residual


def demand_shares(buses, base, served):
    if _sha256(WORKBOOK) != WORKBOOK_SHA or _sha256(CANTONS) != BOUNDARIES_SHA:
        raise ValueError("Different Swissgrid or cantonal evidence")
    columns = {f"Consumption Canton{'s' if ', ' in group else ''} {group}": group for group in CANTON_GROUPS}
    columns.update({"Consumption across Cantons": "across cantons",
                    "Consumption control area CH - foreign territories": "foreign territories"})
    reported = _read_swissgrid_power(WORKBOOK, CLOCK, list(columns)).rename(columns=columns)
    membership = _match_cantons(buses, json.loads(CANTONS.read_bytes()))
    weights, fallback = _group_weights(reported, membership, base)
    matched = [g for g in reported if base[membership.isin(g.split(", "))].sum() > 0.]
    share = (reported[matched].sum(axis=1)/reported.sum(axis=1)).to_numpy()
    if (not np.allclose(weights.sum(axis=1), 1., atol=1e-10, rtol=0)
            or abs(1.-share.mean()-fallback) > 1e-10 or not weights.columns.equals(buses.index)):
        raise ValueError("Invalid cantonal shares")
    return weights.values, {"workbook_sha256": WORKBOOK_SHA, "boundary_sha256": BOUNDARIES_SHA,
                            "groups": len(columns), "matched_groups": matched,
                            "unmatched_groups": [g for g in reported if g not in matched],
                            "matched_buses": int(membership.notna().sum()), "buses": len(membership),
                            "served_mwh": float(served.sum()/4), "allocated_mwh": float(served @ share/4),
                            "fallback_mwh": float(served @ (1.-share)/4)}


def prepare(case, grid, powers, runs):
    if case not in CASES or len(powers) != len(CLOCK):
        raise ValueError("Unknown placement case or incomplete March grid")
    selected = grid.buses.area.eq("CH")
    buses = grid.buses.loc[selected]
    positions = np.flatnonzero(selected)
    base = bus_weights(grid).reindex(buses.index, fill_value=0.)
    baseline = base.to_numpy()
    spec = {"case": case, "market_changed": False, "quarters": len(powers)}
    served = np.array([a[0][positions].sum() for a in powers])
    if case in ("canton", "combined"):
        demand, spec["demand"] = demand_shares(buses, base, served)
    if case != "canton":
        from hashlib import sha256

        raw = CONFIG.read_bytes().replace(b"\r\n", b"\n")
        _, _, config = build()
        saved = json.loads(raw)
        saved.pop("files")
        if sha256(raw).hexdigest() != CONFIG_DIGEST or saved != config:
            raise ValueError("Swiss assignment evidence changed")
        assets = pd.DataFrame(config["nuclear"]).set_index("asset_id", verify_integrity=True)
        caps, spec["availability"] = limits(assets)
        field = "high_voltage_bus" if case == "high_voltage" else "candidate_bus"
        w, residual = nuclear_shares(assets, caps, buses.index, field, baseline)
        gen = pd.read_csv(runs/"reference/dispatch.csv", parse_dates=["utc_start"], float_precision="round_trip")
        nuclear = gen.set_index("utc_start", verify_integrity=True)["CH/Nuclear"]
        if (not nuclear.index.equals(CLOCK) or not np.isfinite(nuclear).all()
                or nuclear.min() < 0. or nuclear.max() > BASE_OFFER+1e-6):
            raise ValueError("Invalid nuclear dispatch")
        n = nuclear.values
        spec["nuclear"] = {"config_sha256": CONFIG_DIGEST, "bus_choice": field,
                           "generation_mwh": float(n.sum()/4), "fallback_mwh": float(n @ residual/4),
                           "allocated_mwh": float(n @ (1.-residual)/4), "weights_sha256": digest(w.tolist())}
    changed = []
    for i, original in enumerate(powers):
        result = [v.copy() for v in original]
        if case in ("canton", "combined"):
            result[0][positions] = demand[i]*served[i]
        if case != "canton":
            result[1][positions] += (w[i]-baseline)*n[i]
            result[2][positions] += (w[i]-baseline)*max(0., BASE_OFFER-n[i])
        for a, b in zip(original, result, strict=True):
            if not np.isfinite(b).all() or np.min(b) < -1e-7 or abs(a[positions].sum()-b[positions].sum()) > 1e-6:
                raise ValueError("Changed Swiss market quantities")
            b[b < 0.] = 0.
        changed.append(tuple(result))
    return changed, spec
