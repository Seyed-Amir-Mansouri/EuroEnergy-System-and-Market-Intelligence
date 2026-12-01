"""Audit the supply and trade balance behind modelled scarcity prices."""

import hashlib
import json
from pathlib import Path

import pandas as pd

from euroenergy.clearing import VALUE_OF_LOST_LOAD
from euroenergy.history import _read, _series_frame
from euroenergy.sources import market_folder


KEYS = ["area", "utc_start"]
TOLERANCE_MW = 1e-5


def _net_exports(borders, column):
    outbound = borders.groupby(["origin", "utc_start"])[column].sum().rename_axis(KEYS)
    inbound = borders.groupby(["destination", "utc_start"])[column].sum().rename_axis(KEYS)
    return outbound.sub(inbound, fill_value=0)


def _shortfall(demand, availability, exports):
    return (demand + exports - availability).clip(lower=0)


def run_scarcity_audit(root, replay_dir, source_start, source_end, areas):
    replay_dir = Path(replay_dir)
    archive = market_folder(root, source_start, source_end)
    replay = _read(replay_dir / "summary.json")
    if pd.Timestamp(source_start) != pd.Timestamp(replay["calibration_start"]) or (
        pd.Timestamp(source_end) != pd.Timestamp(replay["input_archive_end_exclusive"])
    ):
        raise ValueError("The scarcity audit archive must match the replay source window")
    manifest = archive / "sources.json"
    expected_hash = replay.get("market_input_manifest_sha256")
    if expected_hash and (
        not manifest.is_file() or hashlib.sha256(manifest.read_bytes()).hexdigest() != expected_hash
    ):
        raise ValueError("The market archive manifest has changed. Rerun the replay before auditing.")

    zonal = pd.read_csv(replay_dir / "zonal_clearing.csv", parse_dates=["utc_start"])
    unavailable = set(areas) - set(zonal.area)
    if unavailable:
        raise ValueError(f"Market areas absent from the replay: {', '.join(sorted(unavailable))}")
    selected = zonal.loc[zonal.area.isin(areas) & ~zonal.diagnostic_interval
                         & zonal.simulated_price_eur_per_mwh.ge(VALUE_OF_LOST_LOAD - TOLERANCE_MW)
                         & zonal.unserved_mw.gt(TOLERANCE_MW)].set_index(KEYS, verify_integrity=True).sort_index()
    details = selected[["demand_mw", "unserved_mw", "simulated_price_eur_per_mwh"]].copy()

    borders = pd.read_csv(replay_dir / "border_exchanges.csv", usecols=[
        "origin", "destination", "utc_start", "simulated_exchange_mw", "fixed_trade",
    ], parse_dates=["utc_start"])
    column = "simulated_exchange_mw"
    details["net_export_mw"] = _net_exports(borders, column).reindex(details.index, fill_value=0)
    details["fixed_net_export_mw"] = _net_exports(borders.loc[borders.fixed_trade], column).reindex(
        details.index, fill_value=0,
    )
    dispatch = pd.read_csv(replay_dir / "generation_dispatch.csv", usecols=[
        "area", "country", "fuel", "utc_start", "available_mw",
    ], parse_dates=["utc_start"])
    dispatch = dispatch.loc[dispatch.area.isin(areas)].groupby([*KEYS, "country", "fuel"], as_index=False).available_mw.sum()
    details["available_mw"] = dispatch.groupby(KEYS).available_mw.sum().reindex(details.index)
    demand = details.demand_mw
    available = details.available_mw
    exports = details.net_export_mw
    expected = _shortfall(demand, available, exports)
    if available.isna().any() or (expected - details.unserved_mw).abs().gt(TOLERANCE_MW).any():
        raise ValueError("Reported scarcity intervals do not balance at full available generation")

    fixed_export_relief = details.fixed_net_export_mw.clip(lower=0)
    details["shortfall_without_positive_fixed_net_exports_mw"] = _shortfall(
        demand, available, exports - fixed_export_relief,
    )
    details["shortfall_at_zero_net_trade_mw"] = _shortfall(demand, available, 0)
    details["reported_generation_excess_mw"] = 0.0
    details["reported_nuclear_excess_mw"] = 0.0
    details["reported_generation_pairs"] = 0
    active = dispatch.merge(details.reset_index()[KEYS], on=KEYS, validate="many_to_one")
    for country, offers in active.groupby("country"):
        source = _read(archive / "public_power" / f"{country}.json")
        fuels = offers.fuel.unique()
        payload = {item["name"]: item["data"] for item in source.get("production_types", []) if item["name"] in fuels}
        timeline = pd.DatetimeIndex(offers.utc_start.unique()).sort_values()
        observed, _ = _series_frame(source, payload, timeline)
        observed = observed.reindex(columns=fuels).rename_axis("utc_start").reset_index().melt(
            id_vars="utc_start", var_name="fuel", value_name="reported_mw",
        )
        matched = offers.merge(observed, on=["utc_start", "fuel"], validate="many_to_one")
        excess = (matched.reported_mw - matched.available_mw).clip(lower=0)
        matched = matched.assign(excess=excess.fillna(0), matched=matched.reported_mw.notna().astype(int))
        by_area = matched.groupby(KEYS)
        details["reported_generation_excess_mw"] += by_area.excess.sum().reindex(details.index, fill_value=0)
        details["reported_generation_pairs"] += by_area.matched.sum().reindex(details.index, fill_value=0)
        nuclear = matched.loc[matched.fuel.eq("Nuclear")].groupby(KEYS).excess.sum()
        details["reported_nuclear_excess_mw"] += nuclear.reindex(details.index, fill_value=0)

    details["shortfall_with_reported_generation_floor_mw"] = _shortfall(
        demand, available + details.reported_generation_excess_mw, exports,
    )
    details["shortfall_with_both_adjustments_mw"] = _shortfall(
        demand, available + details.reported_generation_excess_mw, exports - fixed_export_relief,
    )
    summaries = {}
    for area in areas:
        rows = details.loc[details.index.get_level_values("area") == area]
        summaries[area] = {
            "scarcity_pairs": len(rows),
            "modelled_unserved_mwh": float(rows.unserved_mw.sum() / 4),
            "pairs_resolved_without_positive_fixed_net_exports": int(
                rows.shortfall_without_positive_fixed_net_exports_mw.le(TOLERANCE_MW).sum(),
            ),
            "pairs_with_reported_nuclear_above_model_cap": int(rows.reported_nuclear_excess_mw.gt(1).sum()),
            "max_reported_nuclear_excess_mw": float(rows.reported_nuclear_excess_mw.max()) if len(rows) else 0,
            "pairs_resolved_with_reported_generation_floor": int(
                rows.shortfall_with_reported_generation_floor_mw.le(TOLERANCE_MW).sum(),
            ),
            "pairs_resolved_with_both_adjustments": int(
                rows.shortfall_with_both_adjustments_mw.le(TOLERANCE_MW).sum(),
            ),
        }
    summary = {"start": replay["start"], "end_exclusive": replay["end_exclusive"], "areas": summaries}
    details.to_csv(replay_dir / "scarcity_audit.csv")
    (replay_dir / "scarcity_audit.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
