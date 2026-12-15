"""Audit European historical market coverage without reading forecast inputs."""

import json
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.grid import MARKET_AREA
from euroenergy.history import OFFER_PRICES, OUTSIDE_GRID
from euroenergy.sources import COUNTRIES, PRICE_ZONES, _sha256


def _catalog(path, start, end):
    """Count delivery starts by EIC, native resolution and currency, never price values."""
    fields = ["DateTime(UTC)", "ResolutionCode", "AreaCode", "AreaTypeCode", "ContractType", "Currency"]
    with ZipFile(path) as source:
        files = [f for f in source.namelist() if f.lower().endswith(".csv")]
        if len(files) != 1:
            raise ValueError("Supply one ENTSO-E day-ahead price archive containing one CSV")
        with source.open(files[0]) as stream:
            rows = pd.read_csv(stream, sep="\t", usecols=fields, dtype="string")
    rows = rows[rows.ContractType.eq("Day-ahead") & rows.AreaTypeCode.eq("BZN")].copy()
    rows["start"] = pd.to_datetime(rows["DateTime(UTC)"], utc=True)
    if rows.empty or rows.isna().any().any():
        raise ValueError("No complete day-ahead zone metadata in the catalog")
    rows = rows[rows.start.between(start, end, inclusive="left")]
    if rows.empty:
        raise ValueError("The price catalog does not intersect the replay")
    lookup = {code: name for name, code in BIDDING_ZONE_EIC.items()}
    result = {}
    for code, subset in rows.groupby("AreaCode"):
        check_zone_delivery_window(code, start, end)
        result[lookup.get(code, code)] = {
            "eic": code, "recognised": code in lookup,
            "series": [
                {"resolution": resolution, "currency": currency, "distinct_starts": int(group.start.nunique()),
                 "rows": len(group)}
                for (resolution, currency), group in subset.groupby(["ResolutionCode", "Currency"])
            ],
        }
    return result


def _market_map(coverage, summary):
    if (coverage.duplicated(["country", "model_market_area"]).any()
            or set(coverage.country) != set(COUNTRIES).union(OUTSIDE_GRID)
            or set(coverage.loc[coverage.market_status.eq("modelled"), "model_market_area"]) != set(summary["market_areas"])
            or coverage.grid_buses.sum() != summary["network_buses"]):
        raise ValueError("Coverage rows do not reconcile to the declared market and grid")
    countries, mapping = {}, {}
    for country, rows in coverage.groupby("country"):
        if country in OUTSIDE_GRID:
            if len(rows) != 1 or rows.iloc[0].market_status != "outside_source_grid" or rows.grid_buses.sum():
                raise ValueError(f"Inconsistent outside-grid coverage for {country}")
            countries[country] = {"scope": "outside_source_grid", "grid_buses": 0, "markets": []}
            continue
        zones = ("DE-LU",) if country == "LU" else PRICE_ZONES.get(country, (country,))
        aggregate = MARKET_AREA.get(country, country)
        split = set(rows.model_market_area) == set(zones)
        if not split and set(rows.model_market_area) != {aggregate}:
            raise ValueError(f"Incomplete or inconsistent market topology for {country}")
        markets = []
        for row in rows.itertuples():
            area = row.model_market_area
            if row.market_status not in ("modelled", "grid_only") or row.load_total_intervals != summary["replay_intervals"]:
                raise ValueError(f"Unknown status or delivery window for {area}")
            expected = (area,) if split else zones
            present = set(str(row.price_series).split("|")) if pd.notna(row.price_series) else set()
            if not present.issubset(expected):
                raise ValueError(f"Unexpected price zone for {area}")
            markets.append({
                "area": area, "scope": row.market_status, "grid_buses": int(row.grid_buses),
                "load_source": None if pd.isna(row.demand_and_generation_source) else row.demand_and_generation_source,
                "load_minutes": None if pd.isna(row.native_load_minutes) else int(row.native_load_minutes),
                "observed_load_quarters": int(row.load_observed_intervals),
                "interpolated_load_quarters": int(row.load_interpolated_intervals),
                "expected_price_zones": list(expected),
            })
            for zone in expected:
                info = (area, row.market_status, zone in present)
                if mapping.setdefault(zone, info) != info:
                    raise ValueError(f"Inconsistent common market mapping for {zone}")
        countries[country] = {"scope": rows.market_status.iloc[0] if rows.market_status.nunique() == 1 else "mixed",
                              "grid_buses": int(rows.grid_buses.sum()), "markets": markets}
    return countries, mapping


def _price_support(zone, mapping, records, timeline):
    area, status, present = mapping.get(zone, (None, "outside_replay", False))
    reasons = []
    if status != "modelled":
        reasons.append(status)
    if not present:
        reasons.append("no_replay_observations")
    result = {"market_area": area, "status": "unsupported", "reasons": reasons,
              "replay_price_minutes": None, "observed_quarters": 0, "matched_quarters": 0,
              "matched_excluding_diagnostics": 0}
    if not present:
        return result
    group = records.set_index("utc_start", verify_integrity=True).sort_index()
    relation = "aggregated_area_proxy" if len(PRICE_ZONES.get(area, ())) > 1 else "same_area"
    if zone == "IE(SEM)":
        relation = "partial_area_proxy"
    if (not group.index.equals(timeline) or not group.model_market_area.eq(area).all()
            or not group.geography_match.eq(relation).all() or group.native_minutes.nunique(dropna=False) != 1
            or not group.native_minutes.isin([15, 30, 60]).all()
            or not group.diagnostic_interval.isin([True, False]).all()):
        raise ValueError(f"Invalid price geography, native interval or timeline for {zone}")
    minutes = int(group.native_minutes.iloc[0])
    actual = group.observed_price_eur_per_mwh
    model = group.simulated_price_eur_per_mwh
    if (np.isinf(actual).any() or np.isinf(model).any()
            or model.count() != (len(timeline) if status == "modelled" else 0)):
        raise ValueError(f"Unexpected simulated price coverage or nonfinite value for {zone}")
    matched = actual.notna() & model.notna()
    if relation != "same_area":
        reasons.append(relation)
    if minutes > 15:
        reasons.append("coarser_native_price")
    hourly = actual.groupby(actual.index.floor("h")).agg(["count", "nunique"])
    complete = hourly.loc[hourly["count"].eq(4)]
    result["complete_price_hours"] = len(complete)
    result["hours_with_one_price"] = int(complete["nunique"].eq(1).sum())
    if minutes == 15 and len(complete) and result["hours_with_one_price"] == len(complete):
        reasons.append("no_within_hour_variation")
    if actual.count() < len(timeline):
        reasons.append("missing_price_quarters")
    if matched.any():
        result["status"] = "approximated" if reasons else "supported"
    result.update(replay_price_minutes=minutes, observed_quarters=int(actual.count()),
                  matched_quarters=int(matched.sum()),
                  matched_excluding_diagnostics=int((matched & ~group.diagnostic_interval).sum()))
    return result


def _validate_panel(root, panel, groups, start, end, price_catalog):
    """Reconcile the comparison values with the independently keyed native delivery clock."""
    from euroenergy.replay_prices import MONTH_SHA, _overlap
    from euroenergy.independent_panel import INVENTORY, INVENTORY_SHA, SOURCE_ID, _inventory
    from euroenergy.nordic_plan import NORDIC_SHA256
    from euroenergy import routing_plan
    from euroenergy.validation_plan import PLAN_SHA256

    path = root / "native_prices.csv"
    first, last = pd.Timestamp(panel["start_utc"]), pd.Timestamp(panel["end_exclusive_utc"])
    independent = panel["schema_version"] == 2
    expected_source = MONTH_SHA
    if independent:
        from euroenergy import external_validation_plan as external, italian_validation_plan, nordic_panel

        archives = {NORDIC_SHA256: nordic_panel, routing_plan.PLAN_DIGEST: routing_plan,
                    italian_validation_plan.PIN: italian_validation_plan}
        if panel["plan_sha256"] == external.PIN:
            inventory, expected_source = external.inventory(panel["window"], price_catalog)
            hashes = {key: doc["metadata"]["sha256"] for key, doc in inventory["prices"]["documents"].items()}
        elif panel["plan_sha256"] in archives:
            source = archives[panel["plan_sha256"]]
            expected_source = source.INVENTORY_SHA
            inventory = source.inventory(price_catalog or source.INVENTORY)[panel["window"]]
            hashes = {key: doc["metadata"]["sha256"] for key, doc in inventory["prices"]["documents"].items()}
        elif panel["plan_sha256"] == PLAN_SHA256:
            expected_source = INVENTORY_SHA
            inventory = _inventory(price_catalog or INVENTORY)[panel["window"]]
            hashes = inventory["prices"]["original_document_sha256"]
        else:
            raise ValueError("Unknown frozen validation design")
        if (panel["source_id"] != SOURCE_ID
                or first != pd.Timestamp(inventory["calibration_start"]) or start != pd.Timestamp(inventory["start"])
                or last != end or last != pd.Timestamp(inventory["end_exclusive"]) or set(groups) != set(hashes)):
            raise ValueError("Wrong independent delivery dates, source or area inventory")
    if (panel["native_prices_sha256"] != _sha256(path)
            or panel["source_sha256"] != expected_source
            or first > start or last < end or panel["schema_version"] not in (1, 2) or panel["unit"] != "EUR/MWh"
            or panel["first_publication_verified"] or panel["complete_revision_history"]
            or set(panel["zones"]) != set(groups) or panel["role"] != "retrospective_validation_only"
            or (not independent and price_catalog and panel["source_sha256"] != _sha256(Path(price_catalog)))):
        raise ValueError("Historical price validation inputs disagree with the replay")
    native = pd.read_csv(path, parse_dates=["utc_start", "utc_end"],
                         dtype={"sequence": str, "revision": str, "source_instance_id": str})
    if (native.isna().any().any() or set(native.area) != set(groups)
            or not native.unit.eq("EUR/MWh").all()
            or not np.isfinite(native.value).all()):
        raise ValueError("Incomplete native price source evidence")
    for zone, rows in native.groupby("area"):
        meta = panel["zones"][zone]
        minutes = meta["native_minutes"]
        rows = rows.set_index("utc_start", verify_integrity=True).sort_index()
        if independent and (meta["sha256"] != hashes[zone] or minutes != 15
                            or not rows.document_created_utc.eq(meta["created_utc"]).all()
                            or not rows.revision.astype(str).eq(meta["revision"]).all()
                            or not rows.source_instance_id.astype(str).eq(meta["document_id"]).all()):
            raise ValueError(f"Unmatched A44 document for {zone}")
        if (not rows.source_sha256.eq(hashes[zone] if independent else MONTH_SHA).all()
                or minutes not in (15, 30, 60) or not rows.native_minutes.eq(minutes).all()
                or not rows.bidding_zone_eic.eq(BIDDING_ZONE_EIC[zone]).all()
                or not rows.sequence.eq(meta["sequence"]).all() or len(rows) != meta["native_intervals"]
                or not rows.index.equals(pd.date_range(first, last, freq=f"{minutes}min", inclusive="left"))
                or not rows.utc_end.eq(rows.index + pd.Timedelta(minutes=minutes)).all()):
            raise ValueError(f"Native price interval or source mismatch for {zone}")
        observed = groups[zone].set_index("utc_start", verify_integrity=True).observed_price_eur_per_mwh
        if independent:
            if not np.allclose(rows.value.reindex(observed.index), observed, rtol=0, atol=1e-6):
                raise ValueError(f"Different independent observations for {zone}")
        else:
            _overlap(zone, rows.value.reindex(observed.index, method="ffill"), observed)


def _source_quality(inventory):
    files = inventory["sources"]
    profiles = [s for s in files if s["dataset"] == "country_demand_and_generation"]
    missing = Counter()
    for row in profiles:
        missing.update(row.get("series_with_null_values", {}))
    return {
        "start_utc": inventory["start_utc"], "end_exclusive_utc": inventory["end_exclusive_utc"],
        "unavailable": {s["source_id"]: s["issue"] for s in files if s["status"] == "unavailable"},
        "missing_timestamp_quarters": {
            s["source_id"]: s["missing_timestamp_quarters"] for s in files if s.get("missing_timestamp_quarters")
        },
        "generation_and_load_null_native_values": {
            "load_mw": missing["Load"], "offer_fuel_mw": sum(missing[name] for name in OFFER_PRICES),
            "all_fields_including_auxiliary_series": sum(missing.values()),
            "by_file": {s["source_id"]: s["series_with_null_values"]
                        for s in profiles if s.get("series_with_null_values")},
        },
        "base_price_notices": {s["geography"]: s["reuse"] for s in files
                               if s["dataset"] == "bidding_zone_day_ahead_price" and s["status"] == "available"},
    }


def replay_coverage(replay_dir, output, *, price_catalog=None):
    """Report support for comparing simulated and observed 15-minute prices in a historical run."""
    root = Path(replay_dir)
    summary = json.loads((root / "summary.json").read_bytes())
    start, end = pd.Timestamp(summary["start"]), pd.Timestamp(summary["end_exclusive"])
    timeline = pd.date_range(start, end, freq="15min", inclusive="left")
    if (summary["study"] != "historical_reconstruction" or not len(timeline) or start.tz is None
            or len(timeline) != summary["replay_intervals"] or start != start.floor("15min") or end != end.floor("15min")):
        raise ValueError("Expected a complete historical replay window")
    coverage = pd.read_csv(root / "coverage.csv")
    countries, mapping = _market_map(coverage, summary)
    prices = pd.read_csv(root / "price_comparison.csv", parse_dates=["utc_start"])
    groups = {zone: group for zone, group in prices.groupby("observed_zone")}
    if (prices.observed_zone.isna().any() or set(groups) != {z for z, (_, _, present) in mapping.items() if present}
            or len(groups) != summary["observed_price_zones"]):
        raise ValueError("Price comparison does not match the replay inventory")
    panel = summary.get("price_panel")
    if panel is not None:
        _validate_panel(root, panel, groups, start, end, price_catalog)
    independent = panel is not None and panel["schema_version"] == 2
    if independent:
        source = {
            zone: {"eic": meta["eic"], "recognised": True, "series": [{
                "resolution": meta["resolution"], "currency": "EUR",
                "distinct_starts": len(timeline), "rows": len(timeline),
            }]} for zone, meta in panel["zones"].items()
        }
    else:
        source = _catalog(price_catalog, start, end) if price_catalog else {}
    excluded = summary.get("excluded_price_units", {})
    if set(groups).intersection(excluded):
        raise ValueError("An excluded price unit appears in the comparison")
    zones = {}
    for zone in sorted(set(mapping).union(source, excluded)):
        record = _price_support(zone, mapping, groups.get(zone), timeline)
        if panel and zone in panel["zones"]:
            meta = panel["zones"][zone]
            if (meta["eic"] != BIDDING_ZONE_EIC[zone] or record["replay_price_minutes"] != meta["native_minutes"]):
                raise ValueError(f"Incorrect source area or price resolution for {zone}")
            record["validation_source"] = panel["source_id"]
            record["comparison_basis"] = {
                "Energy-Charts": "compared_with_energy_charts", "same_catalog": "same_catalog",
                None: "archived_a44" if independent else "added_from_catalog",
            }[meta.get("previous_source")]
            record["source_sequence"] = meta["sequence"]
        if zone in excluded:
            record["excluded_price_unit"] = excluded[zone]
            record["reasons"].append("missing_or_unsupported_price_unit")
        if zone in source and zone in groups:
            series = source[zone]["series"]
            if {s["resolution"] for s in series} != {f"PT{record['replay_price_minutes']}M"}:
                record["reasons"].append("catalog_resolution_differs")
            if {s["currency"] for s in series} != {"EUR"}:
                record["reasons"].append("catalog_currency_differs")
            if record["reasons"] and record["status"] == "supported":
                record["status"] = "approximated"
        record["eic"] = BIDDING_ZONE_EIC.get(zone, source.get(zone, {}).get("eic"))
        record["catalog"] = source.get(zone)
        zones[zone] = record
    if sum(row["matched_excluding_diagnostics"] for row in zones.values()) != summary["matched_price_intervals"]:
        raise ValueError("Price counts differ from the original replay")
    report = {
        "schema_version": 1, "scope": "historical_quarter_hour_price_comparison",
        "start": start.isoformat(), "end_exclusive": end.isoformat(), "quarters": len(timeline),
        "replay_sha256": {file: _sha256(root / file) for file in ("coverage.csv", "price_comparison.csv", "summary.json")},
        "price_catalog_sha256": _sha256(Path(price_catalog)) if price_catalog else None,
        "market_input_manifest_sha256": summary["market_input_manifest_sha256"],
        "zonal_registry_sha256": summary.get("zonal_reconstruction", {}).get("registry_sha256"),
        "additional_registry_sha256": {
            entry["registry"]["country"]: entry["registry_sha256"]
            for entry in summary.get("additional_zonal_reconstructions", [])
        },
        "market_areas": len(summary["market_areas"]), "country_and_territory_count": len(countries),
        "zone_counts": dict(Counter(item["status"] for item in zones.values())),
        "catalog_zone_counts": dict(Counter(zones[z]["status"] for z in source)),
        "countries_and_territories": countries, "price_zones": zones,
    }
    if "base_sources_sha256" in summary:
        audit = root / "base_sources.json"
        if _sha256(audit) != summary["base_sources_sha256"]:
            raise ValueError("Base source inventory changed since replay")
        inventory = json.loads(audit.read_bytes())
        if inventory["manifest_sha256"] != summary["market_input_manifest_sha256"]:
            raise ValueError("Base source inventory refers to a different archive")
        report["source_quality"] = _source_quality(inventory)
        report["base_source_status"] = inventory["status_counts"]
        report["base_price_reuse"] = inventory["price_reuse_counts"]
        report["replay_sha256"]["base_sources.json"] = summary["base_sources_sha256"]
    if panel:
        report["price_evidence"] = {
            "role": panel["role"], "first_publication_verified": panel["first_publication_verified"],
            "complete_revision_history": panel["complete_revision_history"],
            "start_utc": panel["start_utc"], "end_exclusive_utc": panel["end_exclusive_utc"],
            "native_intervals": sum(row["native_intervals"] for row in panel["zones"].values()),
            "updates_after_delivery_start": None if independent else sum(
                row["updates_after_delivery_start"] for row in panel["zones"].values()),
            "catalog_sha256": panel["source_sha256"], "energinet": panel.get("energinet"),
        }
        if independent:
            report["price_catalog_sha256"] = panel["source_sha256"]
            report["price_evidence"]["source"] = panel["source_id"]
            report["price_evidence"]["selection"] = "Frozen 38-zone panel only"
        report["replay_sha256"]["native_prices.csv"] = panel["native_prices_sha256"]
    if output is None:
        return report
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
    return report
