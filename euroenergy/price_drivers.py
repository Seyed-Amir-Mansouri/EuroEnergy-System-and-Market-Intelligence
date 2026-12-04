"""Re-clear a common historical market under paired price-driver assumptions."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.clearing import Market
from euroenergy.flow_based import FlowBasedDomain
from euroenergy.grid import load_grid
from euroenergy.replay import _grid_interval, _quarter_hour


TIME = "utc_start"
PRICE = "simulated_price_eur_per_mwh"
FIELDS = {
    "demand_mw": ("area", "load"),
    "available_mw": ("offer", "supply"),
    "price": ("offer", "supply"),
    "lower_mw": ("border", "trade"),
    "upper_mw": ("border", "trade"),
}
LIMIT_TOLERANCE = 1e-5


def _read_replay(path, timeline, key, columns, metadata=()):
    frame = pd.read_csv(path, usecols=[TIME, key, *columns, *metadata], dtype={key: "string"})
    frame[TIME] = pd.to_datetime(frame[TIME], format="ISO8601", utc=True)
    if frame[key].isna().any():
        raise ValueError(f"{path.name} contains missing {key} identifiers")
    keys = pd.Index(frame[key].unique(), name=key)
    attributes = frame[[key, *metadata]].drop_duplicates().set_index(key, verify_integrity=True).reindex(keys)
    expected = pd.MultiIndex.from_product([timeline, keys], names=[TIME, key])
    values = frame.set_index([TIME, key], verify_integrity=True)[list(columns)]
    if not values.index.isin(expected).all() or len(values) != len(expected):
        raise ValueError(f"{path.name} must cover every replay interval and {key}")
    values = values.reindex(expected).apply(pd.to_numeric)
    if not np.isfinite(values.to_numpy(dtype=float)).all():
        raise ValueError(f"{path.name} contains non-finite market inputs")
    return attributes, {col: values[col].to_numpy(dtype=float).reshape(len(timeline), len(keys)) for col in columns}


def _apply_changes(tables, drivers, assumptions, timelines, attributes):
    adjusted = {column: values.copy() for column, values in tables.items()}
    for driver in drivers:
        for change in assumptions[driver]:
            field = change["field"]
            _, component = FIELDS[field]
            labels = attributes[component]
            if "ids" in change and (unknown := set(change["ids"]) - set(labels.index)):
                raise ValueError(f"{driver}: unknown {field} identifiers {', '.join(sorted(unknown))}")
            include = labels.index.isin(change["ids"]) if "ids" in change else np.ones(len(labels), dtype=bool)
            for name in ("area", "fuel"):
                if name in change:
                    include &= labels[name].eq(change[name]).to_numpy(dtype=bool)
            if not include.any():
                raise ValueError(f"{driver}: no inputs match the selector for {field}")
            within = timelines >= _quarter_hour(change["from_utc"]) if "from_utc" in change else np.ones(len(timelines), bool)
            if "until_utc" in change:
                within &= timelines < _quarter_hour(change["until_utc"])
            if not within.any():
                raise ValueError(f"{driver}: date range selects no delivery intervals")
            selection = np.ix_(within, include)
            adjusted[field][selection] = (
                adjusted[field][selection] * change.get("multiply", 1.0) + change.get("add", 0.0)
            )
    return adjusted


def _case_plan(config):
    assumptions = config["drivers"]
    if not isinstance(assumptions, dict) or not assumptions or "baseline" in assumptions:
        raise ValueError("Provide a nonempty drivers object and reserve the baseline name")
    for name, changes in assumptions.items():
        if not name or "+" in name or not isinstance(changes, list) or not changes:
            raise ValueError("Drivers need distinct names without '+' and a list of changes")
        for change in changes:
            if (not isinstance(change, dict) or change.get("field") not in FIELDS
                    or not {"multiply", "add"} & change.keys()
                    or change.keys() - {"field", "multiply", "add", "ids", "area", "fuel", "from_utc", "until_utc"}):
                raise ValueError(f"{name}: invalid driver change")
            if not all(isinstance(value, (int, float)) and np.isfinite(value)
                       for value in (change.get("multiply", 1), change.get("add", 0))):
                raise ValueError(f"{name}: changes require finite numeric multipliers and additions")
            if "ids" in change and (not isinstance(change["ids"], list) or not change["ids"]
                                     or not all(isinstance(item, str) for item in change["ids"])):
                raise ValueError(f"{name}: ids must be a nonempty list of identifiers")
            _, component = FIELDS[change["field"]]
            if (("area" in change and component != "supply") or ("fuel" in change and component != "supply")):
                raise ValueError(f"{name}: area and fuel selectors apply to offers, use ids for demand or borders")
    combinations = config.get("combinations", [])
    for combination in combinations:
        if (not isinstance(combination, list) or len(combination) < 2
                or not all(isinstance(name, str) and name in assumptions for name in combination)
                or len(set(combination)) != len(combination)):
            raise ValueError("Each combination needs at least two distinct declared drivers")
    cases = [(), *((name,) for name in assumptions), *(tuple(names) for names in combinations)]
    if len({frozenset(case) for case in cases}) != len(cases):
        raise ValueError("Duplicate driver combinations")
    return assumptions, cases


def run_price_driver_study(replay_dir, cases_path, output, *, flow_based=None, grid_dir=None, grid_interval=None):
    replay_dir, output = Path(replay_dir), Path(output)
    if output.resolve() == replay_dir.resolve():
        raise ValueError("The study output must differ from the input replay directory")
    config = json.loads(Path(cases_path).read_text(encoding="utf-8"))
    assumptions, cases = _case_plan(config)
    original = json.loads((replay_dir / "summary.json").read_text(encoding="utf-8"))
    start, end = map(_quarter_hour, (original["start"], original["end_exclusive"]))
    timeline = pd.date_range(start, end, freq="15min", inclusive="left", name=TIME)
    load, demand = _read_replay(replay_dir / "zonal_clearing.csv", timeline, "area", ["demand_mw"])
    offers, supply = _read_replay(replay_dir / "generation_dispatch.csv", timeline, "offer",
                                  ["available_mw", "price"], ["area", "fuel"])
    corridors, trade = _read_replay(replay_dir / "border_exchanges.csv", timeline, "border",
                                    ["lower_mw", "upper_mw"], ["origin", "destination", "fixed_trade"])
    market = Market(load.index, offers.assign(price=0.0), corridors)
    domain = FlowBasedDomain(flow_based, timeline, market.flow_based_areas) if flow_based is not None else None
    constraints = [domain.at(period) for period in timeline] if domain else [None] * len(timeline)
    if (grid_dir is None) != (grid_interval is None):
        raise ValueError("Provide both a grid directory and an interval for physical checks")
    grid = load_grid(grid_dir) if grid_dir is not None else None
    grid_period = _quarter_hour(grid_interval) if grid is not None else None
    if grid is not None and grid_period not in timeline:
        raise ValueError("Physical study interval must fall within the replay")

    tables = demand | supply | trade
    attributes = {"load": load, "supply": offers, "trade": corridors}
    fixed = corridors.fixed_trade.to_numpy(dtype=bool)
    net_export = market.net_exports
    all_prices, all_dispatch, all_trade, domain_outputs, physical = [], [], [], [], []
    summary, effects = {}, {}
    for names in cases:
        case = "+".join(names) if names else "baseline"
        inputs = _apply_changes(tables, names, assumptions, timeline, attributes)
        if (not np.array_equal(inputs["lower_mw"][:, fixed], tables["lower_mw"][:, fixed])
                or not np.array_equal(inputs["upper_mw"][:, fixed], tables["upper_mw"][:, fixed])):
            raise ValueError(f"{case}: observed fixed exchanges must stay fixed in the controlled study")
        prices, dispatches, exchanges, balances = [], [], [], []
        for i, (period, flow_limits) in enumerate(zip(timeline, constraints, strict=True)):
            try:
                result = market.clear(
                    inputs["demand_mw"][i], inputs["available_mw"][i], inputs["lower_mw"][i], inputs["upper_mw"][i],
                    offer_prices=inputs["price"][i], flow_based=flow_limits,
                )
            except ValueError as error:
                raise ValueError(f"{case} at {period.isoformat()}: {error}") from error
            prices.append(result.areas[PRICE].to_numpy())
            dispatches.append(result.dispatch.to_numpy())
            exchanges.append(result.exchanges.to_numpy())
            balances.append(result.areas[["unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw"]].to_numpy())
            if result.flow_based is not None:
                domain_outputs.append(result.flow_based.assign(case=case, utc_start=period).reset_index())
            if period == grid_period:
                branches, buses = _grid_interval(grid, offers, result, pd.Series(inputs["available_mw"][i], index=offers.index))
                physical.append((case, branches, buses))
        price, dispatch, exchange, balance = map(np.asarray, (prices, dispatches, exchanges, balances))
        at_lower = (np.abs(exchange - inputs["lower_mw"]) <= LIMIT_TOLERANCE) & ~fixed
        at_upper = (np.abs(exchange - inputs["upper_mw"]) <= LIMIT_TOLERANCE) & ~fixed
        if not names:
            baseline_price, baseline_dispatch, baseline_exchange = price, dispatch, exchange
            baseline_lower, baseline_upper = at_lower, at_upper
        new_touch = (at_lower & ~baseline_lower) | (at_upper & ~baseline_upper)
        price_delta = price - baseline_price
        effects[case] = price_delta
        interaction = price_delta - sum(effects[name] for name in names) if len(names) > 1 else np.zeros_like(price)
        area_index = pd.MultiIndex.from_product([timeline, load.index], names=[TIME, "area"])
        offer_index = pd.MultiIndex.from_product([timeline, offers.index], names=[TIME, "offer"])
        border_index = pd.MultiIndex.from_product([timeline, corridors.index], names=[TIME, "border"])
        all_prices.append(pd.DataFrame({
            "case": case, "price_eur_per_mwh": price.ravel(), "price_change_eur_per_mwh": price_delta.ravel(),
            "interaction_eur_per_mwh": interaction.ravel(), "demand_mw": inputs["demand_mw"].ravel(),
            "net_import_mw": -(net_export @ exchange.T).T.ravel(),
            "net_import_change_mw": -(net_export @ (exchange - baseline_exchange).T).T.ravel(),
            "unserved_mw": balance[:, :, 0].ravel(), "artificial_balance_mw": balance[:, :, 1:].sum(axis=2).ravel(),
        }, index=area_index).reset_index())
        all_dispatch.append(pd.DataFrame({
            "case": case, "generation_mw": dispatch.ravel(), "generation_change_mw": (dispatch - baseline_dispatch).ravel(),
            "available_mw": inputs["available_mw"].ravel(), "offer_eur_per_mwh": inputs["price"].ravel(),
        }, index=offer_index).reset_index().join(offers, on="offer"))
        all_trade.append(pd.DataFrame({
            "case": case, "exchange_mw": exchange.ravel(), "exchange_change_mw": (exchange - baseline_exchange).ravel(),
            "lower_mw": inputs["lower_mw"].ravel(), "upper_mw": inputs["upper_mw"].ravel(),
            "touches_lower_limit": at_lower.ravel(), "touches_upper_limit": at_upper.ravel(),
            "new_limit_touch": new_touch.ravel(),
        }, index=border_index).reset_index().join(corridors, on="border"))
        summary[case] = {
            "drivers": list(names),
            "zone_mean_price_change_eur_per_mwh": dict(zip(load.index, price_delta.mean(axis=0).tolist(), strict=True)),
            "changed_zone_intervals": int((np.abs(price_delta) > 1e-5).sum()),
            "new_corridor_limit_touches": int(new_touch.sum()),
            "unserved_mwh": float(balance[:, :, 0].sum() / 4),
            "artificial_balance_mwh": float(balance[:, :, 1:].sum() / 4),
        }

    output.mkdir(parents=True, exist_ok=True)
    for name, rows in (("prices", all_prices), ("dispatch", all_dispatch), ("exchanges", all_trade)):
        pd.concat(rows, ignore_index=True).to_csv(output / f"{name}.csv", index=False)
    if domain_outputs:
        rows = pd.concat(domain_outputs, ignore_index=True)
        rows["touches_limit"] = rows.slack_mw.le(LIMIT_TOLERANCE)
        reference = rows.loc[rows.case.eq("baseline")].set_index([TIME, "constraint"]).touches_limit
        rows["new_limit_touch"] = rows.touches_limit & ~rows.join(reference.rename("previous"), on=[TIME, "constraint"]).previous
        rows.to_csv(output / "flow_based_constraints.csv", index=False)
    if physical:
        for name, table in (("grid_branches", 1), ("grid_redispatch", 2)):
            pd.concat([entry[table].assign(case=entry[0], utc_start=grid_period) for entry in physical]).to_csv(output / f"{name}.csv")
    report = {
        "study": "controlled_historical_sensitivity", "input_study": original.get("study"),
        "start": start.isoformat(), "end_exclusive": end.isoformat(), "intervals": len(timeline),
        "assumptions": assumptions, "cases": summary,
        "flow_based_domain_sha256": domain.sha256 if domain else None,
        "physical_interval": grid_period.isoformat() if grid_period is not None else None,
        "source_sha256": {name: hashlib.sha256((replay_dir / name).read_bytes()).hexdigest() for name in (
            "summary.json", "zonal_clearing.csv", "generation_dispatch.csv", "border_exchanges.csv",
        )},
    }
    (output / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report
