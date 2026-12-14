"""Summarise the frozen market and meter studies without exporting any raw observations."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.history import OFFER_PRICES
from euroenergy.independent_panel import PLAN
from euroenergy.sources import _sha256
from euroenergy.validation_plan import read_plan
from scripts.run_independent_meters import METER_SHA, _design, _models


def _shortfall(zones, offers, trades):
    """Lower bound on unserved load if every eligible path could import simultaneously."""
    available = offers.groupby(["utc_start", "area"]).available_mw.sum()
    incoming = trades.groupby(["utc_start", "destination"]).upper_mw.sum()
    outgoing = trades.groupby(["utc_start", "origin"]).lower_mw.sum()
    index = zones.set_index(["utc_start", "area"]).index
    capacity = available.reindex(index, fill_value=0).to_numpy()
    upper = incoming.reindex(index, fill_value=0).to_numpy() - outgoing.reindex(index, fill_value=0).to_numpy()
    deficit = (zones.demand_mw - capacity - upper).clip(lower=0)
    if (deficit - zones.unserved_mw - zones.unmodelled_generation_mw).max() > 1e-5:
        raise ValueError("Impossible market balance at the maximum available supply and imports")
    details = {}
    for area, group in zones.loc[zones.unserved_mw.gt(1e-5)].groupby("area"):
        borders = trades[trades.origin.eq(area) | trades.destination.eq(area)]
        details[area] = {
            "quarters": len(group), "unserved_mwh": float(group.unserved_mw.sum()/4),
            "peak_unserved_mw": float(group.unserved_mw.max()),
            "shortfall_even_at_maximum_imports_mwh": float(deficit.loc[group.index].sum()/4),
            "fixed_borders": sorted(borders.loc[borders.fixed_trade, "border"].unique()),
            "free_borders": sorted(borders.loc[~borders.fixed_trade, "border"].unique()),
        }
    return details


def _contiguous(stamps, minutes):
    if not stamps:
        return []
    delta = pd.Timedelta(minutes=minutes)
    times = pd.to_datetime(stamps, utc=True)
    breaks = times[1:] - times[:-1] != delta
    starts = times[np.r_[True, breaks]]
    ends = times[np.r_[breaks, True]] + delta
    return [[a.isoformat(), b.isoformat()] for a, b in zip(starts, ends, strict=True)]


def _meter_reports(directory, window, comparison):
    result = {}
    for country, source in _design()["meters"].items():
        folder = directory / "meters" / country
        path = folder / "report.json"
        report = json.loads(path.read_bytes())
        if (report["country"] != country or report["window"] != window or report["plan_sha256"] != METER_SHA
                or report["comparison_sha256"] != _sha256(directory / "comparison.json")
                or report["start"] != comparison["start"] or report["end_exclusive"] != comparison["end_exclusive"]
                or report["traces_sha256"] != _sha256(folder / "traces.csv")
                or report["native_minutes"] != source["native_minutes"]):
            raise ValueError("Meter report no longer matches regional traces, dates or market study")
        counts = {"NO": 1, "DK": 2, "SE": 3, "IT": 7}
        if len(report["scores_mw"]) != counts[country]:
            raise ValueError("Missing validation boundary or terminal")
        for item in report["scores_mw"].values():
            expected = 672 * 15 // source["native_minutes"] - len(item["missing_utc"])
            if (not expected or set(item["runs"]) != set(report["runs"])
                    or any(v["all"]["count"] != expected for v in item["runs"].values())):
                raise ValueError("Incomplete native meter panel")
        result[country] = {
            "report_sha256": _sha256(path),
            **{k: report[k] for k in ("native_minutes", "source", "meter_evidence", "common_clean_quarters",
                                     "scores_mw", "traces_sha256")},
            "runs": {k: {field: value for field, value in run.items()
                         if field not in ("signed_branches", "original_boundary_limits")}
                     for k, run in report["runs"].items()},
            "simulated_schedule_above_model_rating": {
                name: {border: item for border, item in run["original_boundary_limits"].items()
                       if item["quarter_hours_over_rating"]}
                for name, run in report["runs"].items()
            },
        }
    return result


def _differences(results, control):
    """Retain the signed change in error for every zone and domestic price spread."""
    baseline = results[control]["all"]
    changes = {}
    for case, record in results.items():
        if case == control:
            continue
        changes[case] = {}
        for field in ("by_zone", "by_border"):
            candidate = record["all"][field]
            if (set(candidate) != set(baseline[field]) or any(
                    x["count"] != 672 or baseline[field][key]["count"] != 672 for key, x in candidate.items())):
                raise ValueError("Incomplete paired error differences")
            changes[case][field] = {
                key: value["mae"] - baseline[field][key]["mae"] for key, value in candidate.items()
            }
    return changes


def _price_diagnostics(prices, overall):
    """Descriptive only. Use the existing generic offer schedule as a fixed price scale."""
    observed = prices.observed_price_eur_per_mwh
    predicted = prices.simulated_price_eur_per_mwh
    error = (predicted - observed).abs()
    if (len(prices) != overall["count"] or not np.isfinite(error).all()
            or not np.isclose(error.mean(), overall["mae"], atol=1e-6, rtol=0)):
        raise ValueError("Different observations in the price diagnosis")
    threshold = max(OFFER_PRICES.values())
    high = observed > threshold
    return {
        "generic_offer_max_eur_per_mwh": threshold, "observed_above_generic_max": int(high.sum()),
        "modelled_above_generic_max": int(predicted.gt(threshold).sum()),
        "fraction_of_absolute_error_above_generic_max": float(error[high].sum()/error.sum()) if error.sum() else None,
        "observed_mean_eur_per_mwh": float(observed.mean()), "modelled_mean_eur_per_mwh": float(predicted.mean()),
        "daily_mae_eur_per_mwh": error.groupby(prices.utc_start.str[:10]).mean().to_dict(),
    }


def _support(folder, run):
    coverage = json.loads((folder / "coverage.json").read_bytes())
    if (coverage["catalog_zone_counts"] != run["catalog_zone_counts"]
            or any(run["sha256"].get(file) != digest or _sha256(folder / file) != digest
                   for file, digest in coverage["replay_sha256"].items())):
        raise ValueError("Coverage report no longer agrees with the comparison")
    statuses = ("supported", "approximated", "unsupported")
    groups = {key: sorted(zone for zone, row in coverage["price_zones"].items() if row["status"] == key)
              for key in statuses}
    if {key: len(rows) for key, rows in groups.items() if rows} != coverage["zone_counts"]:
        raise ValueError("Unexpected price coverage classification")
    return groups


def _market_report(directory, window, plan):
    summaries, comparison = _models(directory, plan, window)
    result = {}
    for case, run in comparison["results"].items():
        folder = directory / case
        zones, offers, trades = [pd.read_csv(folder / file)
                                 for file in ("zonal_clearing.csv", "generation_dispatch.csv", "border_exchanges.csv")]
        shortfall = _shortfall(zones, offers, trades)
        if abs(sum(v["unserved_mwh"] for v in shortfall.values()) - run["market_unserved_mwh"]) > 1e-5:
            raise ValueError("Unserved energy differs from the original reconstruction")
        short = {"unserved_by_area": shortfall}
        short["price_zones_by_status"] = _support(folder, run)
        prices = pd.read_csv(folder / "price_comparison.csv")
        short["price_diagnostics"] = _price_diagnostics(prices, run["all"]["price_eur_per_mwh"])
        fixed = trades[trades.fixed_trade]
        short["conditioned_trade_quarters_by_border"] = {
            border: dict(group.fixed_trade_source.value_counts().astype(int).items())
            for border, group in fixed.groupby("border")
        }
        for label in ("all", "common_without_diagnostics"):
            short[label] = ({k: v for k, v in run[label].items() if k not in ("by_zone", "by_border")}
                            if run[label] else None)
        result[case] = {**run, **short}
    reference = directory / plan["reference"]
    coverage = json.loads((reference / "coverage.json").read_bytes())
    summary = summaries[plan["reference"]]
    if (coverage["replay_sha256"]["summary.json"] != _sha256(reference / "summary.json")
            or coverage["price_evidence"]["first_publication_verified"]
            or coverage["price_evidence"]["complete_revision_history"]):
        raise ValueError("Expected historical price evidence from the same reconstruction")
    inventory = reference / "base_sources.json"
    if _sha256(inventory) != summary["base_sources_sha256"]:
        raise ValueError("Source inventory has changed")
    gaps = {row["source_id"]: _contiguous(row["missing_native_starts"], row["native_minutes"])
            for row in json.loads(inventory.read_bytes())["sources"] if row.get("missing_native_starts")}
    splits = [summary["zonal_reconstruction"], *summary["additional_zonal_reconstructions"]]
    sources = {s["registry"]["country"]: {field: s[field] for field in (
        "registry_sha256", "source_receipt_sha256", "energinet_sha256", "inferred_production",
        "unreported_components") if field in s} for s in splits}
    return {
        "comparison_sha256": _sha256(directory / "comparison.json"),
        "coverage_sha256": _sha256(reference / "coverage.json"),
        "market": {**comparison, "results": result},
        "change_in_mae_from_national_eur_per_mwh": _differences(comparison["results"], "national-eur"),
        "source_quality": coverage["source_quality"], "missing_native_periods_utc_exclusive_end": gaps,
        "price_evidence": coverage["price_evidence"], "regional_sources": sources,
        "danish_replacement": summary.get("danish_replacement"),
        "prices_by_zone": {z: {"status": v["status"], "reasons": v["reasons"],
                               "matched_quarters": v["matched_quarters"], "eic": v["eic"]}
                           for z, v in coverage["price_zones"].items()},
    }


def report(root):
    plan = read_plan(PLAN)
    results = {}
    for window in _design()["windows"]:
        directory = root / window
        study = _market_report(directory, window, plan)
        study["meters"] = _meter_reports(directory, window, study["market"])
        results[window] = study
    return {
        "schema_version": 1, "study": "Frozen independent historical reconstructions",
        "unit": "Price and spread errors in EUR/MWh. Flow, generation and exchange errors in MW.",
        "meter_plan_sha256": METER_SHA, "intervals": "UTC start inclusive, end exclusive",
        "scope": "The catalog is restricted to the 38 preset EICs. Unsupported means outside this comparison.",
        "measurements": "National net exchanges constrained to the simulation. No validation flow targets.",
        "unserved": "Maximum imports respect fixed trades and assume all other borders can import at their limits.",
        "forecast_validation": False, "independent_windows": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("outputs/data-foundation/independent-2026"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    encoded = json.dumps(report(args.root), indent=2, allow_nan=False)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        file.write(encoded + "\n")
