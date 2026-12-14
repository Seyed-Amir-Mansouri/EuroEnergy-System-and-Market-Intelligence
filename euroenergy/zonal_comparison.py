"""Paired national and bidding-zone reconstruction scores on identical observations."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.sources import PRICE_ZONES, _sha256
from euroenergy.zonal_inputs import STEP, read_zonal_archive


def _scores(actual, model):
    if (actual.empty or not actual.index.equals(model.index) or not np.isfinite(actual).all()
            or not np.isfinite(model).all()):
        raise ValueError("Scores require matching, complete observations and simulations")
    error = model - actual
    return {"count": len(error), "mae": float(error.abs().mean()), "bias": float(error.mean()),
            "rmse": float(np.sqrt(error.pow(2).mean()))}


def _prices(path, country, zones, study, split):
    rows = pd.read_csv(path / "price_comparison.csv")
    rows = rows.loc[rows.observed_zone.isin(zones)].copy()
    rows["utc_start"] = pd.to_datetime(rows.utc_start, utc=True)
    expected = rows.observed_zone if split else country
    if (not rows.model_market_area.eq(expected).all() or not rows.native_minutes.eq(15).all()
            or not rows.diagnostic_interval.isin([True, False]).all()):
        raise ValueError("Unexpected zone identity, native price cadence or diagnostic flag")
    def matrix(field):
        wide = rows.pivot(index="utc_start", columns="observed_zone", values=field)
        wide = wide.reindex(columns=zones)
        if not wide.index.equals(study) or not np.isfinite(wide.to_numpy()).all():
            raise ValueError("Price comparison requires complete area and quarter coverage")
        return wide
    actual = matrix("observed_price_eur_per_mwh")
    simulated = matrix("simulated_price_eur_per_mwh")
    if not split and not simulated.nunique(axis=1).eq(1).all():
        raise ValueError("Expected one national price per quarter in the control")
    return actual, simulated, matrix("diagnostic_interval").any(axis=1)


def _price_metrics(actual, prices, pairs, keep):
    actual, prices = actual.loc[keep], prices.loc[keep]
    observed_spread = pd.DataFrame({f"{a}--{b}": actual[a] - actual[b] for a, b in pairs})
    simulated_spread = pd.DataFrame({f"{a}--{b}": prices[a] - prices[b] for a, b in pairs})
    return {
        "quarters": len(actual),
        "price_eur_per_mwh": _scores(actual.stack(), prices.stack()),
        "by_zone": {z: _scores(actual[z], prices[z]) for z in actual},
        "spread_eur_per_mwh": _scores(observed_spread.stack(), simulated_spread.stack()),
        "by_border": {k: _scores(observed_spread[k], simulated_spread[k]) for k in observed_spread},
    }


def _generation(path, areas, actual):
    frame = pd.read_csv(path / "generation_dispatch.csv", usecols=["utc_start", "area", "offer", "generation_mw"])
    frame = frame.loc[frame.area.isin(areas)].copy()
    frame["utc_start"] = pd.to_datetime(frame.utc_start, utc=True)
    by_offer = frame.pivot(index="utc_start", columns="offer", values="generation_mw")
    if set(frame.area) != set(areas) or not np.isfinite(by_offer.to_numpy()).all():
        raise ValueError("Incomplete generation dispatch")
    return _scores(actual, by_offer.sum(axis=1))


def _external_exchanges(path, areas, schedules, study, *, period="h"):
    rows = pd.read_csv(path / "border_exchanges.csv")
    rows["utc_start"] = pd.to_datetime(rows.utc_start, utc=True)
    selected = rows.origin.isin(areas) ^ rows.destination.isin(areas)
    rows = rows.loc[selected & rows.fixed_trade.eq(False)].copy()
    origin = rows.origin.isin(areas)
    rows["remote"] = rows.destination.where(origin, rows.origin)
    rows["export"] = rows.simulated_exchange_mw.where(origin, -rows.simulated_exchange_mw)
    by_link = rows.pivot(index="utc_start", columns="border", values="export")
    if not by_link.index.equals(study) or not np.isfinite(by_link.to_numpy()).all():
        raise ValueError("Exchange comparison requires complete links")
    simulated = rows.groupby(["utc_start", "remote"]).export.sum().unstack()
    groups = {zone: country for country, zones in PRICE_ZONES.items() for zone in zones if country in simulated}
    domestic = set(PRICE_ZONES[areas[0]]) if len(areas) == 1 else set(areas)
    observed = {}
    for (a, b), power in schedules.items():
        if b in domestic:
            continue
        remote = groups.get(b, b)
        observed[remote] = observed.get(remote, 0) + power.loc[study]
    if set(observed) != set(simulated):
        raise ValueError("Different market boundaries in measured and simulated exchanges")
    if period == "h" and (len(study) % 4 or study[0] != study[0].floor("h")):
        raise ValueError("Use complete UTC hours for external exchange comparison")
    return {k: _scores(v.resample(period).mean(), simulated[k].resample(period).mean())
            for k, v in observed.items()}


def _internal_exchanges(path, pairs, schedules, study):
    rows = pd.read_csv(path / "border_exchanges.csv")
    rows["utc_start"] = pd.to_datetime(rows.utc_start, utc=True)
    scores = {}
    for a, b in pairs:
        selected = rows.loc[(rows.origin.eq(a) & rows.destination.eq(b))
                            | (rows.origin.eq(b) & rows.destination.eq(a))]
        flow = selected.set_index("utc_start", verify_integrity=True).sort_index()
        if not flow.index.equals(study) or flow.fixed_trade.any():
            raise ValueError(f"Expected a complete optimised internal schedule on {a}--{b}")
        simulated = flow.simulated_exchange_mw.where(flow.origin.eq(a), -flow.simulated_exchange_mw)
        scores[f"{a}--{b}"] = _scores(schedules[a, b].loc[study].resample("h").mean(),
                                      simulated.resample("h").mean())
    return scores


def compare_zonal_replays(baseline, candidate, registry, archive, output):
    paths = [Path(p) for p in (baseline, candidate)]
    summaries = [json.loads((p / "summary.json").read_bytes()) for p in paths]
    base, trial = summaries
    for field in ("start", "end_exclusive", "calibration_start", "market_input_manifest_sha256",
                  "grid_interval", "bus_country_assignments", "transfer_case", "offer_case",
                  "day_ahead_exchange_overrides", "hvdc_ratings_sha256", "alegro_route_limits"):
        if base.get(field) != trial.get(field):
            raise ValueError(f"Unmatched replay settings for {field}")
    if not base.get("market_input_manifest_sha256") or "zonal_reconstruction" in base:
        raise ValueError("Expected a national control with a recorded market input manifest")
    study = pd.date_range(base["start"], base["end_exclusive"], freq=STEP, inclusive="left")
    timeline = pd.date_range(base["calibration_start"], base["end_exclusive"], freq=STEP, inclusive="left")
    actuals, schedules, provenance = read_zonal_archive(registry, archive, timeline)
    spec = provenance["registry"]
    if any(trial["zonal_reconstruction"][k] != provenance[k] for k in ("registry_sha256", "source_receipt_sha256")):
        raise ValueError("Zonal replay and evaluation input hashes disagree")
    country, zones = spec["country"], spec["zones"]
    pairs = [(a, b) for a, b in spec["borders"] if b in zones]
    quarter_hour_external = all(
        provenance["schedule_resolutions"][f"A09-{i}-to-{j}"] == ["PT15M"]
        for a, b in spec["borders"] if b not in zones for i, j in ((a, b), (b, a))
    )
    actual, national, base_flags = _prices(paths[0], country, zones, study, False)
    check, zonal, trial_flags = _prices(paths[1], country, zones, study, True)
    if not actual.equals(check):
        raise ValueError("Observed zonal prices changed between cases")
    generation = sum(v.loc[study].drop(columns=["load", "pumping"], errors="ignore").sum(axis=1)
                     for v in actuals.values())
    result = {
        "study": "national_vs_zonal_reconstruction", "country": country,
        "start": base["start"], "end_exclusive": base["end_exclusive"], "quarters": len(study),
        "price_weighting": "equal across common native quarter-hours and zones",
        "internal_exchange_hourly_mw": _internal_exchanges(paths[1], pairs, schedules, study),
        "registry_sha256": provenance["registry_sha256"], "source_receipt_sha256": provenance["source_receipt_sha256"],
        "best_single_price_mae_eur_per_mwh": float(actual.sub(actual.median(axis=1), axis=0).abs().mean().mean()),
    }
    clean = ~(base_flags | trial_flags)
    for i, (name, prices, areas) in enumerate((("national", national, [country]), ("zonal", zonal, zones))):
        folder, summary = paths[i], summaries[i]
        elapsed = folder / "replay_seconds.txt"
        result[name] = {
            "all": _price_metrics(actual, prices, pairs, pd.Series(True, index=study)),
            "excluding_diagnostics_in_either_run": _price_metrics(actual, prices, pairs, clean) if clean.any() else None,
            "total_domestic_generation_mw": _generation(folder, areas, generation),
            "commercial_exchange_hourly_mw": _external_exchanges(folder, areas, schedules, study),
            "elapsed_seconds": float(elapsed.read_text(encoding="ascii")) if elapsed.exists() else None,
            "replay_checks": {k: summary[k] for k in (
                "market_unserved_mwh", "market_unmodelled_balance_mwh", "market_diagnostic_intervals",
                "grid_unserved_mw", "grid_unmodelled_mw", "grid_balance_max_abs_mw", "constrained_overloaded_branches",
            )},
            "input_sha256": {f: _sha256(folder / f) for f in (
                "summary.json", "price_comparison.csv", "generation_dispatch.csv", "border_exchanges.csv",
            )},
        }
        if quarter_hour_external:
            result[name]["commercial_exchange_quarter_hour_mw"] = _external_exchanges(
                folder, areas, schedules, study, period="15min",
            )
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result


def _national_exchanges(path, country, study, *, observed=False):
    """Align free simulated border flows with the identical signed country-level observations."""
    frame = pd.read_csv(path / "border_exchanges.csv", parse_dates=["utc_start"])
    aliases = {z: c for c, zones in PRICE_ZONES.items() if len(zones) > 1 for z in zones}
    origin = frame.origin.replace(aliases)
    destination = frame.destination.replace(aliases)
    chosen = (origin.eq(country) ^ destination.eq(country)) & frame.fixed_trade.eq(False)
    data = frame.loc[chosen].copy()
    outward = origin.loc[chosen].eq(country)
    data["remote"] = destination.loc[chosen].where(outward, origin.loc[chosen])
    field = "observed_exchange_mw" if observed else "simulated_exchange_mw"
    data["power"] = data[field].where(outward, -data[field])
    matrix = data.pivot(index="utc_start", columns="border", values="power")
    if matrix.empty or not matrix.index.equals(study) or not np.isfinite(matrix.to_numpy()).all():
        raise ValueError(f"Incomplete {country} national border series")
    return data.groupby(["utc_start", "remote"]).power.sum().unstack()


def compare_settlement_replays(baseline, candidate, registry, archive, output):
    """Score paired dispatch and exchanges with a common retrospective observation set."""
    from euroenergy.settlement import read_settlement

    folders = [Path(baseline), Path(candidate)]
    summaries = [json.loads((folder / "summary.json").read_bytes()) for folder in folders]
    base, trial = summaries
    for field in ("market_input_manifest_sha256", "start", "end_exclusive", "calibration_start", "grid_interval",
                  "transfer_case", "offer_case", "bus_country_assignments", "day_ahead_exchange_overrides",
                  "hvdc_ratings_sha256", "alegro_route_limits", "excluded_price_units"):
        if base.get(field) != trial.get(field):
            raise ValueError(f"Unmatched settlement comparison parameter {field}")
    if not base.get("market_input_manifest_sha256") or "zonal_reconstruction" in base:
        raise ValueError("A national replay with a market manifest is required")
    study = pd.date_range(base["start"], base["end_exclusive"], freq=STEP, inclusive="left")
    timeline = pd.date_range(base["calibration_start"], base["end_exclusive"], freq=STEP, inclusive="left")
    actuals, source = read_settlement(registry, archive, timeline)
    spec = source["registry"]
    country, zones = spec["country"], spec["zones"]
    splits = [trial["zonal_reconstruction"], *trial.get("additional_zonal_reconstructions", [])]
    matches = [item for item in splits if item["registry"]["country"] == country]
    if len(matches) != 1 or any(matches[0][key] != source[key] for key in ("registry_sha256", "source_receipt_sha256")):
        raise ValueError("No matching settlement source in candidate replay")
    actual, national, flags = _prices(folders[0], country, zones, study, False)
    check, zonal, diagnostics = _prices(folders[1], country, zones, study, True)
    if not actual.equals(check):
        raise ValueError("Replayed prices must share observations")
    clean = ~(flags | diagnostics)
    pairs = [(a, b) for a, b in spec["borders"] if b in zones]
    generation = sum(frame.drop(columns="load").sum(axis=1).loc[study] for frame in actuals.values())
    exchange = _national_exchanges(folders[0], country, study, observed=True)
    result = {
        "schema_version": 1, "study": "settlement_allocation", "country": country,
        "split_countries": [item["registry"]["country"] for item in splits],
        "start": base["start"], "end_exclusive": base["end_exclusive"], "quarters": len(study),
        "registry_sha256": source["registry_sha256"], "source_receipt_sha256": source["source_receipt_sha256"],
        "settlement_demand": matches[0]["settlement_demand"],
        "exchange_reference": "National Energy-Charts series, excluding fixed trades",
    }
    reference_supply = None
    for i, (name, prices, areas) in enumerate((("national", national, [country]), ("zonal", zonal, zones))):
        folder, summary = folders[i], summaries[i]
        simulated = _national_exchanges(folder, country, study)
        if not exchange.columns.equals(simulated.columns):
            raise ValueError("Commercial exchange endpoints differ")
        supply = pd.read_csv(folder / "generation_dispatch.csv", parse_dates=["utc_start"])
        supply = supply.loc[supply.area.isin(areas)]
        if (not np.isfinite(supply[["generation_mw", "available_mw"]]).all().all()
                or supply.generation_mw.lt(-1e-5).any() or (supply.generation_mw - supply.available_mw).gt(1e-5).any()):
            raise ValueError("Invalid generation dispatch or violated offer limits")
        capacity = supply.groupby(["utc_start", "fuel"]).available_mw.sum().unstack()
        if reference_supply is None:
            reference_supply = capacity
        if (not capacity.index.equals(study) or not capacity.columns.equals(reference_supply.columns)
                or not np.allclose(capacity, reference_supply, atol=1e-5, rtol=0)):
            raise ValueError(f"Different aggregate offered capacity for {country}")
        elapsed = folder / "replay_seconds.txt"
        result[name] = {
            "all": _price_metrics(actual, prices, pairs, pd.Series(True, index=study)),
            "excluding_diagnostics": _price_metrics(actual, prices, pairs, clean) if clean.any() else None,
            "total_domestic_generation_mw": _generation(folder, areas, generation),
            "exchange_mw": _scores(exchange.stack(), simulated.stack()),
            "exchange_by_neighbour_mw": {area: _scores(exchange[area], simulated[area]) for area in exchange},
            "elapsed_seconds": float(elapsed.read_text(encoding="ascii")) if elapsed.exists() else None,
            "replay_checks": {k: summary[k] for k in (
                "market_unserved_mwh", "market_unmodelled_balance_mwh", "market_diagnostic_intervals",
                "grid_unserved_mw", "grid_unmodelled_mw", "grid_balance_max_abs_mw", "constrained_overloaded_branches",
            )},
            "input_sha256": {file: _sha256(folder / file) for file in (
                "summary.json", "price_comparison.csv", "generation_dispatch.csv", "border_exchanges.csv",
            )},
        }
    with Path(output).open("x", encoding="utf-8") as file:
        file.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result
