"""Compare how two market replays reproduce cross-border price separation."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.scorecard import OBSERVED, RECONSTRUCTION, SPREAD_DIRECTION_THRESHOLD


EXCHANGE = "simulated_exchange_mw"
REFERENCE_EXCHANGE = "observed_exchange_mw"
BOUND_TOLERANCE_MW = 1e-5


def _quarter_hour_spreads(replay_dir):
    prices = pd.read_csv(replay_dir / "price_comparison.csv", parse_dates=["utc_start"])
    eligible = (
        prices.geography_match.eq("same_area") & prices.native_minutes.eq(15)
        & prices.diagnostic_interval.eq(False)
        & np.isfinite(prices[OBSERVED]) & np.isfinite(prices[RECONSTRUCTION])
    )
    prices = prices.loc[eligible, ["model_market_area", "utc_start", OBSERVED, RECONSTRUCTION]]
    prices = prices.set_index(["model_market_area", "utc_start"], verify_integrity=True)
    columns = ["border", "origin", "destination", "utc_start", "fixed_trade",
               EXCHANGE, REFERENCE_EXCHANGE, "lower_mw", "upper_mw"]
    borders = pd.read_csv(replay_dir / "border_exchanges.csv", usecols=columns, parse_dates=["utc_start"])
    optimized = borders.loc[borders.fixed_trade.eq(False)]
    joined = optimized.join(prices.add_suffix("_origin"), on=["origin", "utc_start"], how="inner")
    joined = joined.join(prices.add_suffix("_destination"), on=["destination", "utc_start"], how="inner")
    return joined.assign(
        observed_spread=joined[f"{OBSERVED}_origin"] - joined[f"{OBSERVED}_destination"],
        simulated_spread=joined[f"{RECONSTRUCTION}_origin"] - joined[f"{RECONSTRUCTION}_destination"],
        touches_limit=(
            joined[EXCHANGE].sub(joined.lower_mw).abs().le(BOUND_TOLERANCE_MW)
            | joined.upper_mw.sub(joined[EXCHANGE]).abs().le(BOUND_TOLERANCE_MW)
        ),
    ).set_index(["border", "origin", "destination", "utc_start"], verify_integrity=True)


def _metrics(frame, case):
    observed = frame.observed_spread_reference
    predicted = frame[f"simulated_spread_{case}"]
    touches = frame[f"touches_limit_{case}"]
    separated = observed.abs().gt(SPREAD_DIRECTION_THRESHOLD)
    direction = predicted.abs().gt(SPREAD_DIRECTION_THRESHOLD)
    hits = int((separated & direction & np.sign(observed).eq(np.sign(predicted))).sum())
    exchange_error = frame[f"{EXCHANGE}_{case}"].sub(frame[f"{REFERENCE_EXCHANGE}_reference"]).abs()
    return {
        "common_quarter_hours": len(frame),
        "observed_separated_quarter_hours": int(separated.sum()),
        "modelled_separated_quarter_hours": int(direction.sum()),
        "observed_separated_with_modelled_spare_capacity": int((separated & ~touches).sum()),
        "observed_separated_with_modelled_spare_capacity_and_no_modelled_spread": int(
            (separated & ~touches & ~direction).sum()
        ),
        "limit_touch_quarter_hours": int(touches.sum()),
        "direction_hits": hits,
        "direction_accuracy_on_separated_periods": hits / int(separated.sum()) if separated.any() else None,
        "spread_mae_eur_per_mwh": float(predicted.sub(observed).abs().mean()),
        "matched_exchange_quarter_hours": int(exchange_error.count()),
        "exchange_mae_mw": float(exchange_error.mean()) if exchange_error.notna().any() else None,
    }


def run_transfer_audit(reference_dir, experiment_dir, output):
    reference_dir, experiment_dir = Path(reference_dir), Path(experiment_dir)
    replays = {
        case: json.loads((path / "summary.json").read_text(encoding="utf-8"))
        for case, path in (("reference", reference_dir), ("experiment", experiment_dir))
    }
    keys = ("start", "end_exclusive", "calibration_start", "input_archive_end_exclusive",
            "market_input_manifest_sha256", "offer_case", "offer_assumptions")
    shared = {key: replays["reference"].get(key) for key in keys}
    optional_inputs = ("flow_based_domain", "alegro_route_limits")
    checksums = {
        case: {key: replay.get(key, {}).get("sha256") for key in optional_inputs} for case, replay in replays.items()
    }
    if (checksums["reference"] != checksums["experiment"]
            or any(replays["experiment"].get(key) != value for key, value in shared.items())):
        raise ValueError("Transfer audit requires the same window, market archive, supply assumptions and Core inputs")
    reference, experiment = map(_quarter_hour_spreads, (reference_dir, experiment_dir))
    columns = ["observed_spread", "simulated_spread", EXCHANGE, REFERENCE_EXCHANGE, "touches_limit"]
    paired = reference[columns].join(experiment[columns], how="inner", lsuffix="_reference", rsuffix="_experiment")
    if paired.empty:
        raise ValueError("No common optimized-border periods with quarter-hour prices at both endpoints")
    for column in ("observed_spread", REFERENCE_EXCHANGE):
        if not np.allclose(paired[f"{column}_reference"], paired[f"{column}_experiment"], equal_nan=True):
            raise ValueError("Observed spreads and trade must agree across the two replays")
    rows = []
    for (border, origin, destination), frame in paired.groupby(level=["border", "origin", "destination"]):
        for case in replays:
            rows.append({"border": border, "origin": origin, "destination": destination,
                         "case": case, **_metrics(frame, case)})
    metrics = {}
    for case, replay in replays.items():
        metrics[case] = {
            "transfer_case": replay.get("transfer_case", "symmetric_peak"),
            **_metrics(paired, case),
            "market_unserved_mwh": replay.get("market_unserved_mwh"),
            "market_diagnostic_intervals": replay.get("market_diagnostic_intervals"),
        }
    result = {
        **shared,
        "study": "paired_optimized_border_transfer_sensitivity",
        "price_spread_convention": "origin_price_minus_destination_price",
        "direction_threshold_eur_per_mwh": SPREAD_DIRECTION_THRESHOLD,
        "flow_based_domain_sha256": checksums["reference"]["flow_based_domain"],
        "alegro_route_limits_sha256": checksums["reference"]["alegro_route_limits"],
        "included_borders": sorted(paired.index.get_level_values("border").unique().tolist()),
        "eligible_before_matching": {"reference": len(reference), "experiment": len(experiment)},
        "case_metrics": metrics,
    }
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(output / "transfer_audit.csv", index=False)
    (output / "transfer_audit.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result
