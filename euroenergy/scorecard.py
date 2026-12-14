"""Compare reconstruction prices with daily and weekly price persistence."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.history import _load_prices
from euroenergy.replay import _quarter_hour
from euroenergy.sources import _sha256, market_folder


OBSERVED = "observed_price_eur_per_mwh"
RECONSTRUCTION = "simulated_price_eur_per_mwh"
PREDICTIONS = {
    "reconstruction": RECONSTRUCTION,
    "previous_day": "previous_day_eur_per_mwh",
    "previous_week": "previous_week_eur_per_mwh",
}
SPREAD_PREDICTIONS = {**PREDICTIONS, "zero_spread": "zero_spread_eur_per_mwh"}
SPREAD_DIRECTION_THRESHOLD = 1.0


def _lagged_prices(history, target, timezone):
    """Use the same local clock slot, dropping ambiguous reference slots."""
    local_source = history.index.tz_convert(timezone).tz_localize(None)
    unique = ~local_source.duplicated(keep=False)
    lookup = pd.Series(history.to_numpy()[unique], index=local_source[unique])
    local_target = target.tz_convert(timezone).tz_localize(None)
    return {
        column: lookup.reindex(local_target - pd.Timedelta(days=days)).to_numpy()
        for days, column in ((1, PREDICTIONS["previous_day"]), (7, PREDICTIONS["previous_week"]))
    }


def _metrics(comparable, coverage):
    rows = []
    actual = comparable[OBSERVED]
    actual_negative = actual.lt(0)
    native = None
    minutes = coverage["native_minutes"]
    if minutes in (15, 30, 60):
        blocks = comparable.resample(f"{minutes}min")
        complete = blocks.size().eq(minutes // 15)
        native = blocks.mean().loc[complete]
    for model, column in PREDICTIONS.items():
        estimate = comparable[column]
        error = estimate - actual
        estimated_negative = estimate.lt(0)
        hits = int((estimated_negative & actual_negative).sum())
        rows.append({
            **coverage,
            "model": model,
            "mae_eur_per_mwh": float(error.abs().mean()) if len(error) else None,
            "complete_native_periods": len(native) if native is not None else None,
            "native_mae_eur_per_mwh": (
                float((native[column] - native[OBSERVED]).abs().mean()) if native is not None and len(native) else None
            ),
            "rmse_eur_per_mwh": float(np.sqrt(error.pow(2).mean())) if len(error) else None,
            "bias_eur_per_mwh": float(error.mean()) if len(error) else None,
            "observed_negative_intervals": int(actual_negative.sum()),
            "estimated_negative_intervals": int(estimated_negative.sum()),
            "negative_price_hits": hits,
            "negative_price_recall": hits / int(actual_negative.sum()) if actual_negative.any() else None,
            "negative_price_precision": hits / int(estimated_negative.sum()) if estimated_negative.any() else None,
        })
    return rows


def _matched_spreads(origin, destination, minutes):
    spread = origin.subtract(destination).dropna()
    blocks = spread.resample(f"{minutes}min")
    return blocks.mean().loc[blocks.size().eq(minutes // 15)].assign(
        zero_spread_eur_per_mwh=0.0,
    )


def _spread_metrics(spreads, border, minutes, expected_periods):
    actual = spreads[OBSERVED]
    separated = actual.abs().gt(SPREAD_DIRECTION_THRESHOLD)
    observed_directions = np.sign(actual.loc[separated])
    for model, column in SPREAD_PREDICTIONS.items():
        estimate = spreads[column]
        distance = (estimate - actual).abs()
        direction = np.sign(estimate.where(estimate.abs().gt(SPREAD_DIRECTION_THRESHOLD), 0.0))
        hits = int(direction.loc[separated].eq(observed_directions).sum())
        yield {
            "border": border.border, "origin": border.origin, "destination": border.destination,
            "fixed_trade_in_replay": bool(border.fixed_trade),
            "native_minutes": minutes, "expected_periods": expected_periods,
            "common_periods": len(spreads), "model": model,
            "spread_mae_eur_per_mwh": float(distance.mean()) if len(spreads) else None,
            "observed_separated_periods": int(separated.sum()),
            "estimated_separated_periods": int(direction.ne(0).sum()),
            "direction_hits": hits,
            "direction_accuracy_on_separated_periods": hits / int(separated.sum()) if separated.any() else None,
        }


def _write_border_scorecard(replay_dir, by_area, expected_index, provenance):
    columns = ["border", "origin", "destination", "fixed_trade"]
    borders = pd.read_csv(replay_dir / "border_exchanges.csv", usecols=columns).drop_duplicates()
    if borders.border.duplicated().any():
        raise ValueError("Replay border definitions must be consistent across delivery periods")
    rows = []
    excluded = {}
    for border in borders.sort_values("border").itertuples(index=False):
        if border.origin not in by_area or border.destination not in by_area:
            excluded[border.border] = "missing_same_area_price_series"
            continue
        origin, origin_minutes = by_area[border.origin]
        destination, destination_minutes = by_area[border.destination]
        if origin_minutes not in (15, 30, 60) or destination_minutes not in (15, 30, 60):
            excluded[border.border] = "unsupported_native_resolution"
            continue
        minutes = max(origin_minutes, destination_minutes)
        expected_blocks = pd.Series(1, index=expected_index).resample(f"{minutes}min").count()
        expected_periods = int(expected_blocks.eq(minutes // 15).sum())
        spreads = _matched_spreads(origin, destination, minutes)
        if spreads.empty:
            excluded[border.border] = "no_complete_common_periods"
            continue
        rows.extend(_spread_metrics(spreads, border, minutes, expected_periods))
    if not rows:
        raise ValueError("No borders had complete periods with comparable prices at both endpoints")
    summary = {
        "study": "historical_border_price_spread_reconstruction",
        **provenance,
        "spread_convention": "origin_price_minus_destination_price",
        "direction_threshold_eur_per_mwh": SPREAD_DIRECTION_THRESHOLD,
        "replay_borders": len(borders),
        "matched_borders": len(rows) // len(SPREAD_PREDICTIONS),
        "excluded_borders": excluded,
    }
    pd.DataFrame(rows).to_csv(replay_dir / "border_spread_scorecard.csv", index=False)
    (replay_dir / "border_spread_scorecard.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def run_scorecard(root, replay_dir, source_start, source_end, *, border_spreads=False):
    replay_dir = Path(replay_dir)
    replay = json.loads((replay_dir / "summary.json").read_text(encoding="utf-8"))
    first, last = _quarter_hour(source_start), _quarter_hour(source_end)
    start, end = _quarter_hour(replay["start"]), _quarter_hour(replay["end_exclusive"])
    if first != _quarter_hour(replay["calibration_start"]) or last != _quarter_hour(replay["input_archive_end_exclusive"]):
        raise ValueError("The scorecard archive must match the source window in replay summary.json")
    archive = market_folder(root, source_start, source_end)
    manifest = archive / "sources.json"
    expected_hash = replay.get("market_input_manifest_sha256")
    if expected_hash and (
        not manifest.is_file() or hashlib.sha256(manifest.read_bytes()).hexdigest() != expected_hash
    ):
        raise ValueError("The market archive manifest has changed. Rerun the replay before scoring.")
    independent = replay.get("price_panel", {}).get("schema_version") == 2
    if "base_sources_sha256" in replay:
        from euroenergy.replay_archive import verify_replay_sources

        audit = replay_dir / "base_sources.json"
        verified = verify_replay_sources(root, source_start, source_end, separate_prices=independent)
        if _sha256(audit) != replay["base_sources_sha256"] or json.loads(audit.read_bytes()) != verified:
            raise ValueError("Archived source records changed since replay")
    timeline = pd.date_range(first, end, freq="15min", inclusive="left")
    history = _load_prices(archive, timeline)
    for split in [replay.get("zonal_reconstruction", {}), *replay.get("additional_zonal_reconstructions", [])]:
        if not independent and split.get("registry", {}).get("country") == "IT" and "prices" in split:
            from euroenergy.italian_market import italian_prices

            italian, evidence = italian_prices(root, pd.date_range(first, end, freq="15min", inclusive="left"))
            if evidence != split["prices"]:
                raise ValueError("Italian price archive changed since replay")
            history.update(italian)
    if independent:
        from euroenergy.independent_panel import recheck_panel

        history = recheck_panel(root, replay_dir, replay)
    elif "price_panel" in replay:
        from euroenergy.replay_prices import historical_panel

        history, _, _, evidence = historical_panel(root, history, pd.read_csv(replay_dir / "coverage.csv"), timeline)
        evidence["native_prices_sha256"] = _sha256(replay_dir / "native_prices.csv")
        if evidence != replay["price_panel"]:
            raise ValueError("Price panel or native observations changed since replay")
    prices = pd.read_csv(replay_dir / "price_comparison.csv")
    prices["utc_start"] = pd.to_datetime(prices.utc_start, utc=True)
    if "price_panel" in replay and set(prices.observed_zone) != set(history):
        raise ValueError("Observed zone inventory changed since replay")
    zones = pd.read_csv(replay_dir / "zonal_clearing.csv", usecols=["area", "delivery_timezone"])
    timezones = zones.drop_duplicates().set_index("area", verify_integrity=True).delivery_timezone
    expected_index = pd.date_range(start, end, freq="15min", inclusive="left")
    rows = []
    pooled = []
    counters = []
    by_area = {}
    for zone, records in prices.groupby("observed_zone", sort=True):
        records = records.set_index("utc_start", verify_integrity=True).sort_index()
        if not records.index.equals(expected_index):
            raise ValueError(f"Replay prices do not cover the expected timeline for {zone}")
        if zone not in history:
            continue
        archived_prices, native, _ = history[zone]
        if (("native_minutes" in records and not records.native_minutes.eq(native).all())
                or not np.allclose(archived_prices.reindex(records.index), records[OBSERVED],
                                   equal_nan=True, rtol=0, atol=1e-6)):
            raise ValueError(f"Archived observations for {zone} do not match the replay export")
        if not records.geography_match.eq("same_area").all() or not np.isfinite(records[RECONSTRUCTION]).any():
            continue
        (area,) = records.model_market_area.unique()
        timezone = timezones[area]
        estimates = records.assign(**_lagged_prices(archived_prices, records.index, timezone))
        eligible = (
            records.diagnostic_interval.eq(False)
            & np.isfinite(records[OBSERVED]) & np.isfinite(records[RECONSTRUCTION])
        )
        daily = np.isfinite(estimates[PREDICTIONS["previous_day"]])
        weekly = np.isfinite(estimates[PREDICTIONS["previous_week"]])
        comparable = estimates.loc[eligible & daily & weekly, [OBSERVED, *PREDICTIONS.values()]]
        if border_spreads:
            if area in by_area:
                raise ValueError(f"Multiple same-area price series for {area}")
            by_area[area] = (comparable, native)
        counts = {
            "replay_intervals": len(records),
            "diagnostic_intervals": int(records.diagnostic_interval.eq(True).sum()),
            "eligible_intervals": int(eligible.sum()),
            "missing_daily_reference_intervals": int((eligible & ~daily).sum()),
            "missing_weekly_reference_intervals": int((eligible & ~weekly).sum()),
            "common_intervals": len(comparable),
        }
        counters.append(counts)
        pooled.append(comparable)
        rows.extend(_metrics(comparable, {"zone": zone, "native_minutes": native, **counts}))

    if not pooled or not any(len(frame) for frame in pooled):
        raise ValueError("No same-area intervals were available for all three methods")
    totals = {key: sum(count[key] for count in counters) for key in counters[0]}
    combined = _metrics(pd.concat(pooled), {"zone": "ALL", "native_minutes": None, **totals})
    provenance = {
        "start": start.isoformat(), "end_exclusive": end.isoformat(),
        "market_input_manifest_sha256": expected_hash,
    }
    summary = {
        "study": "historical_reconstruction_and_persistence",
        **provenance,
        "matched_zones": sorted({row["zone"] for row in rows if row["common_intervals"]}),
        "pooled_metrics": combined,
    }
    if border_spreads:
        summary["border_spreads"] = _write_border_scorecard(replay_dir, by_area, expected_index, provenance)
    pd.DataFrame([*combined, *rows]).to_csv(replay_dir / "price_scorecard.csv", index=False)
    (replay_dir / "price_scorecard.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
