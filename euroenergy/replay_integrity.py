"""Reconcile historical dispatch and compare only measurements shared by all market partitions."""

import json

import numpy as np
import pandas as pd

from euroenergy.history import AS_OBSERVED, OFFER_PRICES, _gb_history, _series_frame
from euroenergy.replay_archive import verify_replay_sources
from euroenergy.sources import _sha256, market_folder


TOLERANCE_MW = 1e-5


def _table(folder, name, key, attributes, values, timeline):
    frame = pd.read_csv(folder / name, parse_dates=["utc_start"])
    if (frame.empty or frame[[key, *attributes]].isna().any().any()
            or not np.isfinite(frame[values].to_numpy(dtype=float)).all()
            or frame.duplicated(["utc_start", key]).any()
            or len(frame) != len(timeline) * frame[key].nunique()
            or not frame.utc_start.isin(timeline).all()
            or frame[[key, *attributes]].drop_duplicates()[key].duplicated().any()):
        raise ValueError(f"{name} requires complete, stable keys and finite quarter-hour values")
    return frame


def _check_dispatch(folder, summary, timeline):
    zones = _table(folder, "zonal_clearing.csv", "area", [], [
        "demand_mw", "unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw", "balance_residual_mw",
    ], timeline)
    offers = _table(folder, "generation_dispatch.csv", "offer", ["area", "country", "fuel"],
                    ["generation_mw", "available_mw"], timeline)
    trades = _table(folder, "border_exchanges.csv", "border", ["origin", "destination", "fixed_trade"],
                    ["simulated_exchange_mw", "lower_mw", "upper_mw"], timeline)
    areas = set(summary["market_areas"])
    if (set(zones.area) != areas or not set(offers.area).union(trades.origin, trades.destination) <= areas
            or trades.origin.eq(trades.destination).any() or trades.border.nunique() != summary["market_corridors"]
            or not trades.fixed_trade.isin([True, False]).all() or np.isinf(trades.observed_exchange_mw).any()):
        raise ValueError("Invalid area or corridor inventory")
    fixed = trades.fixed_trade
    sources = trades.fixed_trade_source
    observed = sources.eq("observed")
    assumed = sources.eq("assumed_zero")
    if (not sources[fixed].isin(["observed", "assumed_zero", "supplied_day_ahead"]).all()
            or sources[~fixed].notna().any() or not np.allclose(trades.lower_mw[fixed], trades.upper_mw[fixed],
                                                              atol=TOLERANCE_MW, rtol=0)
            or not np.allclose(trades.observed_exchange_mw[observed], trades.simulated_exchange_mw[observed],
                               atol=TOLERANCE_MW, rtol=0)
            or trades.observed_exchange_mw[assumed].notna().any()
            or trades.simulated_exchange_mw[assumed].abs().gt(TOLERANCE_MW).any()):
        raise ValueError("Fixed trade disagrees with its claimed source")
    if (offers.generation_mw.lt(-TOLERANCE_MW).any()
            or (offers.generation_mw - offers.available_mw).gt(TOLERANCE_MW).any()
            or (trades.lower_mw - trades.simulated_exchange_mw).gt(TOLERANCE_MW).any()
            or (trades.simulated_exchange_mw - trades.upper_mw).gt(TOLERANCE_MW).any()
            or zones[["unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw"]].lt(-TOLERANCE_MW).any().any()
            or (zones.unserved_mw - zones.demand_mw).gt(TOLERANCE_MW).any()):
        raise ValueError("Generation, exchange or unserved load violates its bounds")
    zones = zones.set_index(["utc_start", "area"])
    produced = offers.groupby(["utc_start", "area"]).generation_mw.sum().reindex(zones.index, fill_value=0)

    def transfer(endpoint):
        rows = trades.groupby(["utc_start", endpoint]).simulated_exchange_mw.sum()
        return rows.rename_axis(zones.index.names).reindex(zones.index, fill_value=0)

    residual = (produced - zones.demand_mw + zones.unserved_mw + zones.unmodelled_generation_mw
                - zones.unmodelled_absorption_mw + transfer("destination") - transfer("origin"))
    artificial = zones.unmodelled_generation_mw + zones.unmodelled_absorption_mw
    flags = artificial.gt(TOLERANCE_MW).groupby(level="utc_start").any()
    if (residual.abs().max() > TOLERANCE_MW
            or not np.allclose(residual, zones.balance_residual_mw, atol=TOLERANCE_MW, rtol=0)
            or not np.isclose(artificial.sum()/4, summary["market_unmodelled_balance_mwh"], atol=1e-5, rtol=0)
            or not np.isclose(zones.unserved_mw.sum()/4, summary["market_unserved_mwh"], atol=1e-5, rtol=0)
            or not zones.diagnostic_interval.eq(flags.reindex(zones.index.get_level_values("utc_start")).to_numpy()).all()):
        raise ValueError("Reconstructed energy balance or diagnostic flags disagree with the replay")
    facts = {
        "max_abs_recomputed_balance_mw": float(residual.abs().max()),
        "area_quarters": len(zones), "offer_quarters": len(offers), "corridor_quarters": len(trades),
        "generation_mwh": float(produced.sum()/4), "demand_mwh": float(zones.demand_mw.sum()/4),
        "artificial_supply_mwh": float(zones.unmodelled_generation_mw.sum()/4),
        "artificial_absorption_mwh": float(zones.unmodelled_absorption_mw.sum()/4),
        "fixed_trade_quarters": int(fixed.sum()),
        "free_trade_quarters_without_observations": int(trades.observed_exchange_mw[~fixed].isna().sum()),
    }
    generation = offers.groupby(["utc_start", "country", "fuel"]).generation_mw.sum().unstack(["country", "fuel"])
    free = trades.loc[~fixed].set_index(["utc_start", "origin", "destination"])
    return (facts, generation, free.simulated_exchange_mw.unstack(["origin", "destination"]),
            free.observed_exchange_mw.unstack(["origin", "destination"]))


def _observations(archive, countries, times):
    by_country = {}
    for country in sorted(countries):
        if country == "GB":
            frame, _ = _gb_history(archive, times)
        else:
            raw = json.loads((archive / "public_power" / f"{country}.json").read_bytes())
            series = {row["name"]: row["data"] for row in raw["production_types"] if row["name"] in OFFER_PRICES}
            frame, _ = _series_frame(raw, series, times)
        by_country[country] = frame.drop(columns=["Load"], errors="ignore")
    values = pd.concat(by_country, axis=1)
    # Negative net production (e.g. pumping) does not identify gross generation.
    return values.where(values >= 0)


def _metrics(model, observed, keep):
    estimates = model.loc[keep, observed.columns]
    expected = observed.loc[keep]
    errors = (estimates - expected).to_numpy()
    valid = np.isfinite(expected.to_numpy())
    if not valid.any():
        return None
    if not np.isfinite(errors[valid]).all():
        raise ValueError("Missing simulated values on the shared observations")
    return {"count": int(valid.sum()), "mae_mw": float(np.abs(errors[valid]).mean()),
            "bias_mw": float(errors[valid].mean())}


def compare_dispatch(data, folders, summaries, clean, results):
    """Attach energy checks and identical-panel errors to an audited historical comparison."""
    first = summaries[0]
    start, end = [pd.Timestamp(first[key]).strftime("%Y-%m-%dT%H:%MZ")
                  for key in ("calibration_start", "input_archive_end_exclusive")]
    independent = first.get("price_panel", {}).get("schema_version") == 2
    inventory = verify_replay_sources(data, start, end, separate_prices=independent)
    if (inventory["manifest_sha256"] != first["market_input_manifest_sha256"]
            or inventory != json.loads((folders[0] / "base_sources.json").read_bytes())):
        raise ValueError("Generation verification requires the replay's audited base archive")
    dispatch = {}
    for folder, summary in zip(folders, summaries, strict=True):
        if independent:
            from euroenergy.independent_panel import recheck_panel

            recheck_panel(data, folder, summary)
        facts, *frames = _check_dispatch(folder, summary, clean.index)
        results[folder.name]["energy_balance"] = facts
        results[folder.name]["sha256"].update({name: _sha256(folder / name)
                                               for name in ("generation_dispatch.csv", "border_exchanges.csv")})
        dispatch[folder.name] = frames
    common = set.intersection(*(set(g.columns) for g, _, _ in dispatch.values()))
    observed = _observations(market_folder(data, start, end), {country for country, _ in common}, clean.index)
    common_generation = sorted(common.intersection(observed.columns))
    actual = observed[common_generation].dropna(axis=1, how="all")
    common_trades = sorted(set.intersection(*(set(t.columns) for _, t, _ in dispatch.values())))
    exchanges = dispatch[folders[0].name][2][common_trades]
    for _, _, reported in dispatch.values():
        candidate = reported[common_trades]
        if not np.allclose(exchanges, candidate, equal_nan=True, rtol=0, atol=1e-6):
            raise ValueError("Different reported exchanges on the same corridors")
    exchanges = exchanges.dropna(axis=1, how="all")
    if actual.empty or exchanges.empty:
        raise ValueError("No common observed generation or free commercial trade")
    non_proxy = actual.loc[:, ~actual.columns.get_level_values(1).isin(AS_OBSERVED)]
    for name, (gen, trades, _) in dispatch.items():
        for label, keep in [("all", pd.Series(True, index=clean.index)), ("common_without_diagnostics", clean)]:
            if results[name][label] is not None:
                results[name][label].update({
                    "generation": _metrics(gen, actual, keep),
                    "generation_excluding_realised_output_proxies": _metrics(gen, non_proxy, keep),
                    "free_commercial_exchange": _metrics(trades, exchanges, keep),
                })
    return {
        "country_fuels": list(actual.columns), "excluded_country_fuels": sorted(
            set.union(*(set(g.columns) for g, _, _ in dispatch.values())) - set(actual.columns)),
        "commercial_corridors": list(exchanges.columns), "excluded_realised_proxy_fuels": sorted(AS_OBSERVED),
        "basis": "Nonnegative reported generation by country and fuel. Free commercial exchanges only, not metered flows.",
    }
