"""Compare modeled delivery quarters with a published NT+ weather case."""

import json
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.chronological import HOURS
from euroenergy.replay import _quarter_hour
from euroenergy.scenario_run import ARCHIVE_NAME, INDEX_NAME, _load_archive_window, _read_archive_index
from euroenergy.sources import _sha256
from euroenergy.tyndp_reference import published_weather


EU27 = set("AT BE BG CY CZ DE DK EE ES FI FR GR HR HU IE IT LT LU LV MT NL PL PT RO SE SI SK".split())
KPI_ROWS = {69: ("ENS", "unserved_mwh", 1_000_000), 75: ("DSR", "demand_response_mwh", 1_000_000),
            142: ("Native Demand (E-Market)", "native_demand_mwh", 1_000_000),
            144: ("Charging Station Load (E-Market)", "ev_charging_mwh", 1_000_000),
            161: ("Load-Weighted Average", "load_weighted_price_eur_per_mwh", 1)}
PRICE_BAND_EDGES = (0, 100, 250, 1000, 2800)
PRICE_BAND_LABELS = ("below_0", "0_to_100", "100_to_250", "250_to_1000", "1000_to_2800", "2800_and_above")
PRICE_ERROR_COLUMNS = ("native_load_mwh", "signed_error_eur", "absolute_error_eur")
SHORTFALL_TOLERANCE_MW = 1e-5


class _PriceErrorBreakdown:
    """Accumulate comparable errors over source hours and published price bands."""

    def __init__(self, zones):
        self.by_hour = {zone: np.zeros((8760, 3)) for zone in zones}
        self.by_band = {zone: np.zeros((len(PRICE_BAND_LABELS), 3)) for zone in zones}

    def add(self, zone, offsets, prices, weights, difference):
        signed = weights * difference
        values = np.column_stack((weights.ravel(), signed.ravel(), np.abs(signed).ravel()))
        np.add.at(self.by_hour[zone], offsets, values)
        bands = np.searchsorted(PRICE_BAND_EDGES, prices.ravel(), side="right")
        np.add.at(self.by_band[zone], bands, values)

    def write(self, output, total_error, quarters_per_hour):
        complete = quarters_per_hour == 4
        zones, bands = [], []
        complete_totals = np.zeros(3)
        for zone, hours in sorted(self.by_hour.items()):
            load, signed, absolute = hours.sum(axis=0)
            if not load:
                continue
            hourly_covered = complete & (hours[:, 0] > 0)
            complete_load, _, complete_quarter_error = hours[hourly_covered].sum(axis=0)
            complete_hour_error = np.abs(hours[hourly_covered, 1]).sum()
            complete_totals += complete_load, complete_quarter_error, complete_hour_error
            zones.append({
                "zone": zone, **dict(zip(PRICE_ERROR_COLUMNS, (load, signed, absolute), strict=True)),
                "native_load_weighted_mae_eur_per_mwh": absolute / load,
                "mean_error_eur_per_mwh": signed / load,
                "share_of_absolute_error": absolute / total_error if total_error else 0.0,
                "complete_hours_with_native_load": int(hourly_covered.sum()),
                "complete_hour_native_load_mwh": complete_load,
                "quarter_mae_on_complete_hours_eur_per_mwh": complete_quarter_error / complete_load if complete_load else None,
                "native_hour_mae_eur_per_mwh": complete_hour_error / complete_load if complete_load else None,
            })
            for label, totals in zip(PRICE_BAND_LABELS, self.by_band[zone], strict=True):
                if totals[0]:
                    bands.append({
                        "zone": zone, "published_price_band_eur_per_mwh": label,
                        **dict(zip(PRICE_ERROR_COLUMNS, totals, strict=True)),
                        "native_load_weighted_mae_eur_per_mwh": totals[2] / totals[0],
                    })
        if not zones:
            raise ValueError("The price error breakdown needs matched official native load")
        by_zone = output / "native_load_price_error_by_zone.csv"
        by_band = output / "native_load_price_error_by_band.csv"
        pd.DataFrame(zones).sort_values(["share_of_absolute_error", "zone"], ascending=[False, True]).to_csv(by_zone, index=False)
        pd.DataFrame(bands).to_csv(by_band, index=False)
        load, quarter_error, hour_error = complete_totals
        return {
            "by_zone_sha256": _sha256(by_zone), "by_published_price_band_sha256": _sha256(by_band),
            "published_price_band_edges_eur_per_mwh": PRICE_BAND_EDGES,
            "complete_utc_hours": int(complete.sum()),
            "complete_hour_native_load_mwh": load,
            "quarter_mae_on_complete_hours_eur_per_mwh": quarter_error / load if load else None,
            "native_hour_mae_eur_per_mwh": hour_error / load if load else None,
        }


def _official_kpis(path, year, weather):
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise ValueError('Install the workbook reader with pip install -e ".[metered]"') from None
    result = {}
    with closing(load_workbook(path, read_only=True, data_only=True)) as book:
        for region in ("EU27", "TR"):
            rows = list(book[region].iter_rows(max_row=max(KPI_ROWS), values_only=True))
            columns = [i for i, value in enumerate(rows[3]) if value == weather]
            if len(columns) != 1:
                raise ValueError(f"{region}: missing unique KPI column for {year}/{weather}")
            column = columns[0]
            if next(value for value in reversed(rows[2][:column + 1]) if value is not None) != year:
                raise ValueError(f"{region}: KPI column for {weather} has the wrong year")
            values = {}
            for index, (label, name, factor) in KPI_ROWS.items():
                row = rows[index - 1]
                if row[1] != label:
                    raise ValueError(f"{region}: unexpected KPI row {index}")
                values[name] = float(row[column]) * factor if isinstance(row[column], (float, int)) else None
            result[region] = values
    return result


def _reference_area_indices(zone, areas):
    if zone in areas:
        return [areas.index(zone)]
    return [i for i, area in enumerate(areas) if len(zone) == 2 and area.startswith(zone)]


def _hourly_price_references(path, year, areas, *, weather=None):
    profile = Path(path)
    receipts = json.loads((profile.parent / "summary.json").read_text(encoding="utf-8"))
    if (receipts["year"], receipts["weather_scenario"]) != (year, published_weather(year, weather)):
        raise ValueError("The hourly price reference has a different planning year or weather scenario")
    mappings, prices, native_load = {}, {}, {}
    with np.load(profile, allow_pickle=False) as archive:
        for key in archive:
            zone, kind = key.split(":")
            if kind == "native_load" and zone[:2] in EU27:
                weights = archive[key]
                if weights.shape != (8760,) or not np.isfinite(weights).all() or (weights < 0).any():
                    raise ValueError(f"{zone}: expected 8,760 finite and nonnegative native load values")
                native_load[zone] = weights
            if kind != "price":
                continue
            indices = _reference_area_indices(zone, areas)
            if indices:
                values = archive[key]
                if values.shape != (8760,) or not np.isfinite(values).all():
                    raise ValueError(f"{zone}: expected 8,760 finite published hourly prices")
                mappings[zone] = indices
                prices[zone] = values
    weighted_load, unmatched = {}, np.zeros(8760)
    for zone, weights in native_load.items():
        if len(zone) == 2 and any(area != zone and area.startswith(zone) for area in native_load):
            continue
        price_zone = zone if zone in mappings else zone[:2]
        if price_zone in mappings:
            weighted_load[price_zone] = weighted_load.get(price_zone, 0.0) + weights
        else:
            unmatched += weights
    return mappings, prices, weighted_load, unmatched


def _other_non_res_references(path, areas, offers, technologies):
    matches, unmatched = {}, []
    with np.load(path, allow_pickle=False) as archive:
        for key in archive:
            zone, kind = key.split(":")
            if kind != "other_non_res_output":
                continue
            modeled_areas = {areas[i] for i in _reference_area_indices(zone, areas)}
            indices = [i for i, (offer, area) in enumerate(offers.items())
                       if area in modeled_areas and technologies[offer] == "other non-RES"]
            values = archive[key]
            if values.shape != (8760,) or not np.isfinite(values).all():
                raise ValueError(f"{zone}: expected 8,760 finite published hourly Other Non-RES values")
            if indices:
                matches[zone] = (indices, values)
            else:
                unmatched.append(zone)
    return matches, sorted(unmatched)


def _unserved_energy_references(path, areas):
    matches, unmatched = {}, []
    with np.load(path, allow_pickle=False) as archive:
        for key in archive:
            zone, kind = key.split(":")
            if kind != "unserved":
                continue
            values = archive[key]
            if values.shape != (8760,) or not np.isfinite(values).all() or (values < 0).any():
                raise ValueError(f"{zone}: expected 8,760 finite and nonnegative published unserved load values")
            indices = _reference_area_indices(zone, areas)
            if indices:
                matches[zone] = (indices, values)
            else:
                unmatched.append(zone)
    return matches, sorted(unmatched)


def _calendar_year_windows(index, start, stop):
    """Select delivery quarters with a matching standard weather hour."""
    if index.utc_start.iat[0] > start or index.utc_end.iat[-1] < stop:
        raise ValueError("The archive must cover the requested UTC window")
    if start.is_leap_year:
        leap_day = pd.Timestamp(year=start.year, month=2, day=29, tz="UTC")
        periods = ((start, min(stop, leap_day)), (max(start, leap_day + pd.Timedelta(days=1)), stop))
    else:
        periods = ((start, stop),)
    quarter = pd.Timedelta(minutes=15)
    parts = []
    for first, last in periods:
        if first >= last:
            continue
        match = index.loc[index.utc_start.lt(last) & index.utc_end.gt(first)].copy()
        beginning = match.utc_start.clip(lower=first)
        ending = match.utc_end.clip(upper=last)
        match["quarter_offset"] = ((beginning - match.utc_start) / quarter).astype(int)
        match["intervals"] = ((ending - beginning) / quarter).astype(int)
        match["utc_start"] = beginning
        match["utc_end"] = ending
        parts.append(match)
    if not parts:
        raise ValueError("The scenario and the standard weather year have no overlapping quarters")
    return pd.concat(parts, ignore_index=True)


def compare_tyndp_kpis(scenario_dir, input_path, workbook, year, output, *, hourly_reference=None, overlap_only=False,
                      price_error_breakdown=False, start=None, end=None, weather=None):
    """Score demand, price, unserved energy and activated DSR on common official regions."""
    if price_error_breakdown and hourly_reference is None:
        raise ValueError("The price error breakdown requires an hourly reference")
    if (start is None) != (end is None) or (start is not None and overlap_only):
        raise ValueError("Specify both UTC comparison bounds together and use them without overlap-only")
    root, input_path, workbook, output = map(Path, (scenario_dir, input_path, workbook, output))
    summary = json.loads((root / "summary.json").read_text(encoding="utf-8"))
    if _sha256(input_path) != summary["scenario_sha256"]:
        raise ValueError("Scenario and archive checksums differ")
    config = json.loads(input_path.read_text(encoding="utf-8"))
    scenario_weather = published_weather(year, config.get("weather_scenarios", {}).get(str(year)))
    if weather is not None and published_weather(year, weather) != scenario_weather:
        raise ValueError(f"The modeled scenario uses {year}/{scenario_weather}, but the comparison requests {weather}")
    weather = scenario_weather
    index = _read_archive_index(root, summary)
    year_start, year_end = pd.Timestamp(f"{year}-01-01", tz="UTC"), pd.Timestamp(f"{year + 1}-01-01", tz="UTC")
    first, last = year_start, year_end
    if start is not None:
        first, last = _quarter_hour(start), _quarter_hour(end)
        if not year_start <= first < last <= year_end:
            raise ValueError("The comparison bounds must define a nonempty period within the UTC planning year")
    if overlap_only:
        first, last = max(first, index.utc_start.iat[0]), min(last, index.utc_end.iat[-1])
    if first >= last:
        raise ValueError("The archive does not overlap the UTC planning year")
    full_year = first == year_start and last == year_end
    # The published KPI runs use 8,760-hour weather years, including in the 2040 study.
    scenario_quarters = int((last - first) / pd.Timedelta(minutes=15))
    index = _calendar_year_windows(index, first, last)
    matched_quarters = int(index.intervals.sum())
    if full_year and matched_quarters != 35_040:
        raise ValueError("The annual KPI comparison requires each quarter of the standard weather year")
    actual = _official_kpis(workbook, year, weather)
    hydrogen = set(config["market"].get("hydrogen_areas", ()))
    synthetic = set(config["market"].get("synthetic_fuel_areas", ()))
    heat = set(config["market"].get("heat_areas", ()))
    if any(areas != set(summary.get(name, ())) for areas, name in (
        (hydrogen, "hydrogen_areas"), (synthetic, "synthetic_fuel_areas"), (heat, "heat_areas"),
    )):
        raise ValueError("The archive carrier areas differ from its configuration")
    non_electric = hydrogen | synthetic | heat
    prosumer = config["market"].get("prosumer_parent_areas", {})
    if prosumer != summary.get("prosumer_parent_areas", {}):
        raise ValueError("The archive prosumer areas differ from its configuration")
    # Keep array offsets while limiting published price comparisons to wholesale electricity areas.
    area_names = [name if name not in non_electric and name not in prosumer else "" for name in summary["areas"]]
    area_positions = {name: index for index, name in enumerate(summary["areas"])}
    links = list(config["market"].get("corridors", {}).values())
    conversion_load_columns = {
        kind: [
            (column, area_positions[origin]) for column, (origin, destination) in enumerate(links)
            if origin not in non_electric and destination in targets
        ] for kind, targets in (("grid_electrolyzer_input_mwh", hydrogen), ("heat_pump_input_mwh", heat)) if targets
    }
    conversion_load_columns = {kind: links for kind, links in conversion_load_columns.items() if links}
    distribution_load = []
    for i, (origin, target) in enumerate(links):
        if prosumer.get(target) == origin:
            distribution_load.append((i, area_positions[origin], 1))
        elif prosumer.get(origin) == target:
            distribution_load.append((i, area_positions[target], -1))
    areas = np.array([prosumer.get(name, name)[:2] if name not in non_electric else "" for name in summary["areas"]])
    offers = config["market"]["offers"]
    response_types = {"demand response", "administrative demand response"}
    response_areas = np.array([area[:2] if area not in non_electric and config["technology"][offer] in response_types else ""
                               for offer, area in offers.items()])
    columns = {region: (np.isin(areas, countries), np.isin(response_areas, countries))
               for region, countries in (("EU27", sorted(EU27)), ("TR", ["TR"]))}
    modeled = {region: dict.fromkeys(("demand_mwh", "net_export_mwh", "unserved_mwh", "demand_response_mwh", "load_value_eur"), 0.0)
               for region in columns}
    for totals in modeled.values():
        totals.update(dict.fromkeys(conversion_load_columns, 0.0))
        if distribution_load:
            totals["prosumer_net_grid_import_mwh"] = 0.0
    mappings, reference_prices, native_weights, unmatched_native = (
        _hourly_price_references(hourly_reference, year, area_names, weather=weather)
        if hourly_reference else ({}, {}, {}, np.zeros(8760))
    )
    quantities = {}
    if hourly_reference:
        quantities = {
            "other_non_res": ("generation", *_other_non_res_references(hourly_reference, area_names, offers, config["technology"])),
            "unserved_energy": ("unserved", *_unserved_energy_references(hourly_reference, area_names)),
        }
    modeled_hourly = {
        kind: {zone: np.zeros(8760) for zone in matched} for kind, (_, matched, _) in quantities.items()
    }
    has_hourly_quantities = any(modeled_hourly.values())
    paired_hourly = bool(mappings) or has_hourly_quantities
    quarters_per_hour = np.zeros(8760, dtype=int)
    errors = {zone: np.zeros(3) for zone in mappings}
    breakdown = _PriceErrorBreakdown(native_weights) if price_error_breakdown else None
    weighted_prices = np.zeros(4)
    unmatched_mwh = 0.0
    if paired_hourly:
        hour_index = pd.date_range(year_start, year_end, freq="h", inclusive="left")
        hour_index = hour_index[(hour_index.month != 2) | (hour_index.day != 29)]
    fields = ("demand", "price", "unserved", "generation")
    if conversion_load_columns or distribution_load:
        fields = (*fields, "exchange")
    with ZipFile(root / ARCHIVE_NAME) as archive:
        for (window, offset, intervals), repeats in index.groupby(["window", "quarter_offset", "intervals"], sort=False):
            extracts = _load_archive_window(archive, window, fields, True)
            extracts = {field: values[offset:offset + intervals] for field, values in extracts.items()}
            conversion_loads = {kind: np.zeros_like(extracts["demand"]) for kind in conversion_load_columns}
            for kind, links in conversion_load_columns.items():
                for corridor, origin in links:
                    conversion_loads[kind][:, origin] += extracts["exchange"][:, corridor]
                extracts["demand"] = extracts["demand"] + conversion_loads[kind]
            wholesale_load = extracts["demand"]
            if distribution_load:
                distribution = np.zeros_like(wholesale_load)
                for corridor, parent, sign in distribution_load:
                    distribution[:, parent] += sign * extracts["exchange"][:, corridor]
                wholesale_load = wholesale_load + distribution
            weight = HOURS * len(repeats)
            for region, (area_columns, response_columns) in columns.items():
                totals = modeled[region]
                net_demand = extracts["demand"][:, area_columns]
                demand = np.maximum(net_demand, 0)
                totals["demand_mwh"] += weight * demand.sum()
                totals["net_export_mwh"] += weight * np.maximum(-net_demand, 0).sum()
                totals["unserved_mwh"] += weight * extracts["unserved"][:, area_columns].sum()
                totals["load_value_eur"] += weight * (demand * extracts["price"][:, area_columns]).sum()
                totals["demand_response_mwh"] += weight * extracts["generation"][:, response_columns].sum()
                for kind, load in conversion_loads.items():
                    totals[kind] += weight * load[:, area_columns].sum()
                if distribution_load:
                    totals["prosumer_net_grid_import_mwh"] += weight * distribution[:, area_columns].sum()
            if paired_hourly:
                quarters = repeats.utc_start.to_numpy(dtype="datetime64[ns]")[:, None] + np.arange(intervals) * np.timedelta64(15, "m")
                offsets = hour_index.get_indexer(pd.to_datetime(quarters.ravel(), utc=True).floor("h"))
                if (offsets < 0).any():
                    raise ValueError("An archived quarter has no matching published weather hour")
                if has_hourly_quantities or breakdown is not None:
                    quarters_per_hour += np.bincount(offsets, minlength=len(hour_index))
                for kind, (field, matched, _) in quantities.items():
                    for zone, (indices, _) in matched.items():
                        power = extracts[field][:, indices].sum(axis=1)
                        modeled_hourly[kind][zone] += np.bincount(
                            offsets, weights=np.tile(power, len(repeats)) * HOURS, minlength=len(hour_index),
                        )
            if mappings:
                unmatched_mwh += float(unmatched_native[offsets].sum()) * HOURS
                for zone, indices in mappings.items():
                    forecast = extracts["price"][:, indices]
                    demand = np.maximum(wholesale_load[:, indices], 0)
                    total_demand = demand.sum(axis=1)
                    modeled_price = np.divide((forecast * demand).sum(axis=1), total_demand,
                                              out=forecast.mean(axis=1), where=total_demand > 0)
                    published_price = reference_prices[zone][offsets].reshape(quarters.shape)
                    difference = modeled_price - published_price
                    errors[zone] += (difference.size, np.abs(difference).sum(), difference.sum())
                    if zone in native_weights:
                        weights = native_weights[zone][offsets].reshape(quarters.shape) * HOURS
                        weighted_prices += (weights.sum(), (weights * modeled_price).sum(),
                                            (weights * published_price).sum(), (weights * np.abs(difference)).sum())
                        if breakdown is not None:
                            breakdown.add(zone, offsets, published_price, weights, difference)
    for totals in modeled.values():
        value = totals.pop("load_value_eur")
        totals["load_weighted_price_eur_per_mwh"] = value / totals["demand_mwh"] if totals["demand_mwh"] else None
    if full_year:
        reference_scope = {"official": actual}
    else:
        reference_scope = {"score_period": {"start": first.isoformat(), "end_exclusive": last.isoformat()},
                           "official_full_calendar_year": actual}
    checks = {"planning_year": year, "weather_scenario": weather, "matched_quarters": matched_quarters,
              "scenario_quarters": scenario_quarters, "excluded_leap_day_quarters": scenario_quarters - matched_quarters,
              **reference_scope, "modeled": modeled, "official_workbook_sha256": _sha256(workbook),
              "scenario_sha256": summary["scenario_sha256"], "window_archive_sha256": _sha256(root / ARCHIVE_NAME),
              "window_index_sha256": _sha256(root / INDEX_NAME)}
    output.mkdir(parents=True, exist_ok=True)
    reference_hash = _sha256(Path(hourly_reference)) if hourly_reference else None
    if mappings:
        paired = pd.DataFrame(
            [(zone, int(count), absolute / count, signed / count) for zone, (count, absolute, signed) in errors.items()],
            columns=["zone", "quarters", "mae_eur_per_mwh", "mean_error_eur_per_mwh"],
        ).sort_values("zone")
        table = output / "hourly_price_comparison.csv"
        paired.to_csv(table, index=False)
        checks["hourly_price_reference"] = {"reference_sha256": reference_hash, "zones": len(paired),
                                          "comparison_sha256": _sha256(table),
                                          "pooled_mae_eur_per_mwh": float(np.average(paired.mae_eur_per_mwh, weights=paired.quarters))}
    complete = quarters_per_hour == 4
    for kind, (_, matched, unmatched) in quantities.items():
        if not matched and not unmatched:
            continue
        hours = int(complete.sum()) if matched else 0
        report = {"reference_sha256": reference_hash, "matched_zones": sorted(matched),
                  "unmatched_published_zones": unmatched, "complete_hours_per_matched_zone": hours}
        if kind == "unserved_energy":
            report["modeled_areas_by_zone"] = {
                zone: [area_names[i] for i in indices] for zone, (indices, _) in sorted(matched.items())
            }
            report["shortfall_tolerance_mw"] = SHORTFALL_TOLERANCE_MW
        if hours:
            rows = []
            for zone, (_, official) in sorted(matched.items()):
                model, observed = modeled_hourly[kind][zone][complete], official[complete]
                row = {"zone": zone, "hours": hours, "modeled_mwh": model.sum(), "published_mwh": observed.sum(),
                       "mae_mw": np.abs(model - observed).mean()}
                if kind == "unserved_energy":
                    row.update(modeled_shortfall_hours=int((model > SHORTFALL_TOLERANCE_MW).sum()),
                               published_shortfall_hours=int((observed > SHORTFALL_TOLERANCE_MW).sum()))
                rows.append(row)
            table = output / f"{kind}_hourly_comparison.csv"
            pd.DataFrame(rows).to_csv(table, index=False)
            report["comparison_sha256"] = _sha256(table)
        checks[f"{kind}_hourly_reference"] = report
    total, modeled_value, published_value, absolute_error = weighted_prices
    if breakdown is not None:
        checks["native_load_price_error_breakdown"] = breakdown.write(output, absolute_error, quarters_per_hour)
    if total:
        checks["matched_eu27_native_load_weighted_price"] = {
            "zones": sum(bool(load.any()) for load in native_weights.values()),
            "matched_official_native_load_mwh": float(total), "unmatched_official_native_load_mwh": unmatched_mwh,
            "modeled_eur_per_mwh": float(modeled_value / total), "published_eur_per_mwh": float(published_value / total),
            "mae_eur_per_mwh": float(absolute_error / total),
        }
    (output / "kpi.comparison.json").write_text(json.dumps(checks, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return checks
