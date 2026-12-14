"""Check chronological dispatch on the existing nodal model."""

import csv
import gzip
import hashlib
import json
from contextlib import closing
from io import BytesIO
from itertools import repeat
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from euroenergy.clearing import ClearingResult
from euroenergy.grid import apply_hvdc_ratings, bus_weights, load_grid
from euroenergy.price_drivers import _read_replay
from euroenergy.replay import _grid_interval, _quarter_hour


def seed_scenario_from_replay(replay_dir, template_date, scenario_start, output, *, template_days=1):
    """Make an illustrative planning input by repeating a UTC replay day or week."""
    root = Path(replay_dir)
    original = json.loads((root / "summary.json").read_text(encoding="utf-8"))
    start, stop = map(_quarter_hour, (original["start"], original["end_exclusive"]))
    date, first = map(_quarter_hour, (template_date, scenario_start))
    if template_days not in (1, 7):
        raise ValueError("Use one template day or one template week")
    template_end = date + pd.Timedelta(days=template_days)
    if (date != date.floor("D") or not start <= date < template_end <= stop
            or (template_days == 7 and date.dayofweek != 0)):
        raise ValueError("Select a complete UTC replay day or a complete Monday-starting UTC replay week")
    timeline = pd.date_range(start, stop, freq="15min", inclusive="left", name="utc_start")
    template = (timeline >= date) & (timeline < template_end)
    loads, demand = _read_replay(root / "zonal_clearing.csv", timeline, "area", ["demand_mw"])
    offers, supply = _read_replay(root / "generation_dispatch.csv", timeline, "offer",
                                  ["available_mw", "price"], ["area", "fuel"])
    borders, trade = _read_replay(root / "border_exchanges.csv", timeline, "border",
                                  ["lower_mw", "upper_mw"], ["origin", "destination"])

    def profile(column, attributes):
        return dict(zip(attributes.index, column[template].T.tolist(), strict=True))

    period = "day" if template_days == 1 else "week"
    profile_name = f"replay_{period}"
    config = {
        "name": f"repeated_{profile_name}",
        "basis": f"Illustrative planning input using the UTC {period} beginning {date:%Y-%m-%d}. Repeats historical-reconstruction "
                 "assumptions including fixed exchange schedules. Fuel offers are proxies. No growth or storage assumptions.",
        "market": {
            "available_at_utc": first.isoformat(), "areas": loads.index.tolist(), "offers": offers.area.to_dict(),
            "corridors": borders[["origin", "destination"]].T.to_dict(orient="list"),
        },
        "technology": offers.fuel.replace({"Wind onshore": "wind", "Wind offshore": "wind", "Solar": "solar"}).to_dict(),
        "profiles": {profile_name: {
            "demand_mw": profile(demand["demand_mw"], loads), "available_mw": profile(supply["available_mw"], offers),
            "offer_eur_per_mwh": profile(supply["price"], offers), "lower_mw": profile(trade["lower_mw"], borders),
            "upper_mw": profile(trade["upper_mw"], borders), "inflow_mw": {},
        }},
        "phases": [{"from_utc": first.isoformat(), "profiles_by_month": [profile_name] * 12}],
    }
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(config, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
    return {"areas": len(loads), "offers": len(offers), "corridors": len(borders), "template_day_utc": date.isoformat(),
            "template_days": template_days,
            "market_archive_sha256": original.get("market_input_manifest_sha256")}


def _export_groups(source, periods, key, columns):
    start, stop = periods[0], periods[-1] + pd.Timedelta(minutes=15)
    fields = ["utc_start", key, *columns]
    identifiers = {name: "string" for name in ("utc_start", key, "area") if name in fields}
    with pd.read_csv(source, usecols=fields, dtype=identifiers, chunksize=48_000) as batches:
        remaining = None
        for batch in batches:
            batch["utc_start"] = pd.to_datetime(batch.utc_start, format="ISO8601", utc=True)
            selected = batch.loc[batch.utc_start.ge(start) & batch.utc_start.lt(stop)]
            if not selected.empty:
                selected = pd.concat([remaining, selected], ignore_index=True)
                last = selected.utc_start.iat[-1]
                complete = selected.utc_start.ne(last)
                yield from selected.loc[complete].groupby("utc_start", sort=False)
                remaining = selected.loc[~complete]
            if batch.utc_start.ge(stop).any():
                break
        if remaining is not None:
            yield remaining.utc_start.iat[0], remaining


def _dispatch_slices(path, periods, key, entities, numbers, *, area_by_offer=None, contents=None):
    columns = numbers if area_by_offer is None else (*numbers, "area")
    groups = _export_groups(path if contents is None else BytesIO(contents), periods, key, columns)
    with closing(groups):
        if not entities:
            if next(groups, None) is not None:
                raise ValueError(f"{path.name} contains unexpected {key} identifiers")
            empty = pd.DataFrame(columns=numbers, dtype=float).rename_axis(key)
            for _ in periods:
                yield empty
            return
        expected = set(entities)
        for at in periods:
            timestamp, frame = next(groups, (None, None))
            if timestamp != at:
                raise ValueError(f"{path.name} is missing the grid interval at {at.isoformat()}")
            rows = frame.set_index(key, verify_integrity=True)
            if set(rows.index) != expected or not np.isfinite(rows[list(numbers)].to_numpy(dtype=float)).all():
                raise ValueError(f"{path.name} has incomplete or invalid data at {at.isoformat()}")
            if area_by_offer is not None and not rows.area.eq(rows.index.map(area_by_offer)).fillna(False).all():
                raise ValueError(f"{path.name} has incorrect offer areas at {at.isoformat()}")
            yield rows
        if next(groups, None) is not None:
            raise ValueError(f"{path.name} has unexpected delivery intervals")


def _check_dispatch(grid, prices, generation, stores, locations):
    demand = prices.demand_mw
    dispatch = generation[["area", "available_mw", "generation_mw"]]
    if not stores.empty:
        charge = stores.charge_mw.groupby(locations).sum()
        demand = demand + charge.reindex(prices.index, fill_value=0)
        storage_supply = stores[["discharge_mw"]].rename(columns={"discharge_mw": "generation_mw"}).assign(
            area=locations, available_mw=stores.discharge_mw,
        )
        storage_supply.index = "storage:" + storage_supply.index
        dispatch = pd.concat([dispatch, storage_supply], verify_integrity=True)
    cleared_areas = prices.assign(
        demand_mw=demand,
        unmodelled_generation_mw=prices.get("unmodelled_generation_mw", 0.0),
        unmodelled_absorption_mw=prices.get("unmodelled_absorption_mw", 0.0),
    )
    cleared = ClearingResult(cleared_areas, dispatch.generation_mw, pd.Series(dtype=float))
    lines, buses = _grid_interval(grid, dispatch, cleared, dispatch.available_mw)
    if not np.isfinite(lines.constrained_flow_mw).all():
        raise ValueError("Scenario grid check returned an invalid physical flow")
    return lines, buses, {
        "market_unserved_mw": float(prices.unserved_mw.sum()),
        "market_artificial_balance_mw": float(
            cleared_areas.unmodelled_generation_mw.sum() + cleared_areas.unmodelled_absorption_mw.sum()
        ),
        "overloaded_branches_before_redispatch": int(lines.unconstrained_excess_mw.gt(1e-5).sum()),
        "overloaded_branches_after_redispatch": int(lines.constrained_excess_mw.gt(1e-5).sum()),
        "redispatch_up_mw": float(buses.up_mw.sum()), "redispatch_down_mw": float(buses.down_mw.sum()),
        "nodal_unserved_mw": float(buses.unserved_mw.sum()),
        "artificial_nodal_balance_mw": float(buses.unmodelled_injection_mw.sum() + buses.unmodelled_withdrawal_mw.sum()),
        "max_nodal_balance_residual_mw": float(buses.balance_residual_mw.abs().max()),
    }


def run_scenario_grid_check(scenario_dir, input_path, grid_dir, interval, output, *, end_exclusive=None,
                            hvdc_ratings=None):
    root, output = Path(scenario_dir), Path(output)
    if output.resolve() == root.resolve():
        raise ValueError("The grid output must differ from the solved scenario directory")
    input_bytes = Path(input_path).read_bytes()
    metadata = json.loads((root / "summary.json").read_text(encoding="utf-8"))
    if metadata.get("export_format") == "window_archive_v1":
        raise ValueError("Use scenario-export to extract the requested grid window from the compact archive")
    if hashlib.sha256(input_bytes).hexdigest() != metadata["scenario_sha256"]:
        raise ValueError("The input configuration must match the solved scenario")
    at = _quarter_hour(interval)
    single = end_exclusive is None
    stop = at + pd.Timedelta(minutes=15) if single else _quarter_hour(end_exclusive)
    start, end = map(_quarter_hour, (metadata["start"], metadata["end_exclusive"]))
    if not start <= at < stop <= end:
        raise ValueError("The grid window must be nonempty and within the solved scenario")
    periods = pd.date_range(at, stop, freq="15min", inclusive="left")
    config = json.loads(input_bytes)
    if any(config["market"].get(name) for name in ("hydrogen_areas", "synthetic_fuel_areas", "heat_areas", "prosumer_parent_areas")):
        raise ValueError("A coupled grid check requires allocating prosumer and converter injections and withdrawals to buses")
    areas = metadata["areas"]
    offers = config["market"]["offers"]
    locations = pd.Series({name: row["area"] for name, row in config.get("storage", {}).items()}, dtype="string")
    grid, rating_provenance = apply_hvdc_ratings(_checked_grid(grid_dir, areas), hvdc_ratings, at, stop)
    prices_path = root / "prices.csv.gz"
    price_columns = pd.read_csv(prices_path, nrows=0).columns
    artificial_fields = ("unmodelled_generation_mw", "unmodelled_absorption_mw")
    if price_columns.isin(artificial_fields).any() and not set(artificial_fields).issubset(price_columns):
        raise ValueError("Scenario price exports need both artificial balance columns together")
    metrics = ("demand_mw", "unserved_mw", *(name for name in artificial_fields if name in price_columns))
    prices = _dispatch_slices(prices_path, periods, "area", areas, metrics)
    generation = _dispatch_slices(root / "generation.csv.gz", periods, "offer", offers,
                                  ("available_mw", "generation_mw"), area_by_offer=offers)
    storage = _dispatch_slices(root / "storage.csv.gz", periods, "store", locations.index.tolist(),
                               ("charge_mw", "discharge_mw"))
    report = {
        "scenario_sha256": metadata["scenario_sha256"], "scenario_variants": metadata.get("variants", []),
        "market_areas": areas, **rating_provenance,
    }
    with closing(prices), closing(generation), closing(storage):
        return _write_grid_check(output, grid, periods, prices, generation, storage, locations, report, single=single)


def _checked_grid(grid_dir, areas):
    grid = load_grid(grid_dir)
    mapped_areas = grid.buses.loc[bus_weights(grid).index, "area"]
    missing = set(areas) - set(mapped_areas)
    if missing:
        raise ValueError(f"No physical substations for market areas: {', '.join(sorted(missing))}")
    return grid


def run_forecast_grid_check(forecast_dir, grid_dir, output, *, start=None, end_exclusive=None, hvdc_ratings=None):
    """Run physical checks on the dispatch of one pre-auction forecast."""
    root, output = Path(forecast_dir), Path(output)
    if output.resolve() == root.resolve():
        raise ValueError("The grid output must differ from the forecast directory")
    manifest_path = root / "day_ahead_summary.json"
    manifest_bytes = manifest_path.read_bytes()
    metadata = json.loads(manifest_bytes)
    if metadata.get("study") != "day_ahead_forecast":
        raise ValueError("A day-ahead forecast manifest is required")
    first, end, cutoff, gate = map(pd.Timestamp, (metadata["start"], metadata["end_exclusive"],
                                                metadata["as_of_utc"], metadata["auction_close_utc"]))
    start = first if start is None else _quarter_hour(start)
    stop = end if end_exclusive is None else _quarter_hour(end_exclusive)
    if not cutoff < gate < first <= start < stop <= end:
        raise ValueError("The grid window must be within delivery for a pre-auction forecast")
    periods = pd.date_range(start, stop, freq="15min", inclusive="left")
    prices_path, dispatch_path = (root / name for name in ("day_ahead_prices.csv", "day_ahead_dispatch.csv"))
    price_bytes, dispatch_bytes = prices_path.read_bytes(), dispatch_path.read_bytes()
    hashes = {
        prices_path.name: hashlib.sha256(price_bytes).hexdigest(),
        dispatch_path.name: hashlib.sha256(dispatch_bytes).hexdigest(),
    }
    for name, expected in metadata.get("output_sha256", {}).items():
        if name in hashes and hashes[name] != expected:
            raise ValueError(f"{name} does not match the forecast manifest")
    areas = metadata["market_areas"]
    offers = metadata.get("market_offer_areas")
    if offers is None:
        columns = ["offer", "area"]
        rows = pd.read_csv(BytesIO(dispatch_bytes), usecols=columns, dtype="string").drop_duplicates()
        offers = rows.set_index("offer", verify_integrity=True).area.to_dict()
    if len(offers) != metadata["offers"] or not set(offers.values()).issubset(areas):
        raise ValueError("The forecast dispatch has inconsistent market offers")
    grid, rating_provenance = apply_hvdc_ratings(_checked_grid(grid_dir, areas), hvdc_ratings, start, stop)
    prices = _dispatch_slices(prices_path, periods, "area", areas,
                              ("demand_mw", "unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw"),
                              contents=price_bytes)
    generation = _dispatch_slices(dispatch_path, periods, "offer", offers,
                                  ("available_mw", "generation_mw"), area_by_offer=offers, contents=dispatch_bytes)
    report = {
        "study": "forecast_grid_check", "market_areas": areas,
        **rating_provenance,
        "as_of_utc": cutoff.isoformat(), "auction_close_utc": gate.isoformat(),
        "forecast_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "forecast_output_sha256": hashes,
    }
    with closing(prices), closing(generation):
        return _write_grid_check(
            output, grid, periods, prices, generation, repeat(pd.DataFrame(), len(periods)),
            pd.Series(dtype="string"), report,
        )


def _write_grid_check(output, grid, periods, prices, generation, storage, locations, report, *, single=False):
    report.update(network_countries=sorted(grid.buses.country.dropna().unique()),
                  network_branches=len(grid.branches), network_buses=len(grid.buses))
    at = periods[0]
    stop = periods[-1] + pd.Timedelta(minutes=15)
    if single:
        filenames = ("grid_branches.csv", "grid_redispatch.csv")
    else:
        filenames = ("grid_branches.csv.gz", "grid_redispatch.csv.gz", "grid_intervals.csv")
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="grid-check-", dir=output) as temp:
        temp = Path(temp)
        if single:
            lines, buses, metrics = _check_dispatch(grid, next(prices), next(generation), next(storage), locations)
            lines.to_csv(temp / filenames[0])
            buses.to_csv(temp / filenames[1])
            report.update(utc_start=at.isoformat(), **metrics)
        else:
            metrics = _write_grid_window(temp, filenames, periods, grid, prices, generation, storage, locations)
            report.update(start=at.isoformat(), end_exclusive=stop.isoformat(), intervals=len(periods), **metrics)
        (temp / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        for name in (*filenames, "summary.json"):
            (temp / name).replace(output / name)
    return report


def _write_grid_window(folder, filenames, periods, grid, prices, generation, storage, locations):
    totals = {
        "overloaded_branch_intervals_before_redispatch": 0, "overloaded_branch_intervals_after_redispatch": 0,
        "market_unserved_mwh": 0.0, "market_artificial_balance_mwh": 0.0,
        "nodal_unserved_mwh": 0.0, "artificial_nodal_balance_mwh": 0.0,
        "redispatch_up_mwh": 0.0, "redispatch_down_mwh": 0.0, "max_nodal_balance_residual_mw": 0.0,
    }
    with (gzip.open(folder / filenames[0], "wt", encoding="utf-8", newline="", compresslevel=3) as branch_file,
          gzip.open(folder / filenames[1], "wt", encoding="utf-8", newline="", compresslevel=3) as bus_file,
          (folder / filenames[2]).open("w", encoding="utf-8", newline="") as interval_file):
        for index, (at, demand, supply, stores) in enumerate(zip(periods, prices, generation, storage, strict=True)):
            lines, buses, metrics = _check_dispatch(grid, demand, supply, stores, locations)
            stamp = at.strftime("%Y-%m-%dT%H:%M:%SZ")
            lines.assign(utc_start=stamp).to_csv(branch_file, header=index == 0)
            buses.assign(utc_start=stamp).to_csv(bus_file, header=index == 0)
            row = {"utc_start": stamp, **metrics}
            if index == 0:
                writer = csv.DictWriter(interval_file, fieldnames=list(row))
                writer.writeheader()
            writer.writerow(row)
            totals["overloaded_branch_intervals_before_redispatch"] += metrics["overloaded_branches_before_redispatch"]
            totals["overloaded_branch_intervals_after_redispatch"] += metrics["overloaded_branches_after_redispatch"]
            for name in ("market_unserved", "market_artificial_balance", "nodal_unserved", "artificial_nodal_balance",
                         "redispatch_up", "redispatch_down"):
                totals[f"{name}_mwh"] += metrics[f"{name}_mw"] / 4
            totals["max_nodal_balance_residual_mw"] = max(totals["max_nodal_balance_residual_mw"],
                                                        metrics["max_nodal_balance_residual_mw"])
    return totals
