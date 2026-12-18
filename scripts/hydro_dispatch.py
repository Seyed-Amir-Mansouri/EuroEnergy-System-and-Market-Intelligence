"""Meter-free G04 replays on the exact archived daily physical inputs."""

import json
import mmap
from io import BytesIO

import numpy as np
import pandas as pd

from euroenergy.chronological import ChronologicalMarket, DailyWeightedActivationLimit, POWER_TOLERANCE
from euroenergy.scenario_run import (
    WINDOW_FIELDS, _daily_activation_limits, _profile_clocks, _profiles, _response_budgets, _scenario_market,
    _slice_inputs, _solve_identical_hours, _stores, _timeline_profiles,
)
from scripts.hydro_ledger import STEP, check, require
from scripts.hydro_reference import CONFIG, HARD


PRICE = "offer_eur_per_mwh"
ROLES = ("control", "water_value", "soft_stock")


def metadata():
    """For the pinned layout only. All other physical inputs come from the verified windows."""
    with CONFIG.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as buf:
        begin = buf.find(b',"profiles":')
        end = buf.rfind(b',"phases":')
        require(0 < begin < end, "Unknown planning case")
        meta = json.loads(buf[:begin]+buf[end:])
        profiles = meta["profiles"] = {}
        for phase in meta["phases"]:
            label, = set(phase["profiles_by_month"])
            offset = buf.find(f'"{label}":{{"demand_mw":'.encode(), begin, end)
            token = f'"{PRICE}":'.encode()
            marker = buf.find(token, offset, end)
            start = marker + len(token)
            stop = buf.find(b"}", start, end)
            require(begin < offset < marker < start < stop < end, "Missing declared costs")
            curves = json.loads(buf[start:stop+1])
            require(set(curves) == set(meta["market"]["offers"]), "Inconsistent cost inventory")
            profiles[label] = {PRICE: curves}
            begin = stop
    require(meta["aggregate_identical_hours"] and not meta.get("certify_demand_response_with_lp")
            and not meta.get("demand_response_max_daily_hours_by_profile"), "Unsupported response formulation")
    return meta


def payload(archive, number, book):
    with np.load(BytesIO(archive.read(f"windows/{number}.npz")), allow_pickle=False) as f:
        block = {k: f[k] for k in ("initial_mwh", *book.widths)}
    require(block["initial_mwh"].shape == (len(book.names),) and all(
        block[k].shape == (192, w) for k, w in book.widths.items()), "Incomplete 48-hour source window")
    require(all(np.isfinite(v).all() for v in block.values()), "Non-finite source window")
    return block


def committed(block):
    return {k: v if k == "initial_mwh" else v[:96] for k, v in block.items()}


def carried(stock, ceiling):
    """Match the original handoff including the solver's numerical snapping rule."""
    next_stock = np.clip(stock, 0., ceiling)
    next_stock[abs(next_stock) <= 1e-8] = 0.
    full = abs(next_stock-ceiling) <= 1e-8
    next_stock[full] = ceiling[full]
    check("closing stock roundoff", abs(next_stock-stock))
    return next_stock


def previous_usage(block, budgets):
    """The first 92 quarters since UTC midnight are in the preceding committed window."""
    return {col: DailyWeightedActivationLimit(4, 96, col, hours).used_hours(
        block["generation"], block["available"], STEP) for col, hours in budgets.items()}


def verify_response(generation, available, limits):
    for limit in limits:
        output = generation[limit.start:limit.stop, limit.offer]
        total = available[limit.start:limit.stop, limit.offer]
        fraction = np.divide(output, total, out=np.zeros_like(output), where=total > POWER_TOLERANCE)
        require(fraction.sum()*STEP <= limit.hours + 1e-6, "Exceeded weighted response hours")


def guidance(optimizer, role, clock, labels, curves):
    """Use only the last lookahead interval for water value and actual hourly endpoints for stock."""
    require(role in ROLES, "Unregistered role")
    if role == "control":
        return None, None
    clocks = _profile_clocks(clock, annual_days=True)
    if role == "water_value":
        terminal = optimizer.retained_value.copy()
        for store, (rates, _) in curves[labels[-1]].items():
            terminal[optimizer.stores.index.get_loc(store)] = rates[clocks[len(rates)][-1]]
        return terminal, None
    targets = np.zeros((len(clock), optimizer.storage_count))
    penalty = np.zeros(optimizer.storage_count)
    for label in np.unique(labels):
        indices = np.flatnonzero(labels == label)
        for store, (_, levels) in curves[label].items():
            col = optimizer.stores.index.get_loc(store)
            penalty[col] = optimizer.retained_value[col]
            require(penalty[col] == 30., "Different retained stock cost")
            targets[indices, col] = levels[clocks[len(levels)][indices]]
    return None, (targets, penalty)


class Replay:
    def __init__(self, config, curves, start):
        self.config = config
        self.curves = curves
        market = _scenario_market(config, start)
        self.optimizer = ChronologicalMarket(market, _stores(config["storage"]))
        self.costs = _profiles(config["profiles"], {PRICE: market.offers.index})
        self.offers = market.offers.index

    def inputs(self, start):
        times = pd.date_range(start, periods=192, freq="15min")
        clocks = _profile_clocks(times)
        labels = _timeline_profiles(self.config["phases"], self.config["profiles"], times)
        price, = _slice_inputs(np.arange(len(times)), labels, self.costs, clocks)
        duration, budgets = _response_budgets(self.config, self.offers, self.config["profiles"], times,
                                              labels, clocks[96])
        require(not duration and times[0].hour == 23 and times[0].minute == 0, "Different commitment schedule")
        return times, labels, price, budgets

    def clear(self, inputs, source, role, initial, used):
        times, labels, price, budgets = inputs
        quarters = _profile_clocks(times)[96]
        for col, amount in used.items():
            require(amount <= budgets[labels[0]][col]+1e-6, "Invalid opening usage")
        limits = _daily_activation_limits(labels, quarters, budgets, used, DailyWeightedActivationLimit)
        terminal, targets = guidance(self.optimizer, role, times, labels, self.curves)
        arrays = (source["demand"], source["available"], price, source["lower"], source["upper"], source["inflow_mw"])
        bounds = [source[k] for k in ("charge_limit_mw", "discharge_limit_mw", "minimum_energy_mwh", "maximum_energy_mwh")]
        result = _solve_identical_hours(self.optimizer, arrays, initial, bounds, targets, terminal,
                                        daily_weighted_activation_limits=limits)
        expanded = result is not None
        if result is None:
            result = self.optimizer.solve(*arrays, initial, storage_bounds=bounds, reservoir_targets=targets,
                                          terminal_value=terminal, daily_weighted_activation_limits=limits)
        verify_response(result["generation"], source["available"], limits)
        block = {k: result[k] for k in WINDOW_FIELDS}
        block.update({k: source[k] for k in HARD})
        block["initial_mwh"] = initial.copy()
        extras = {}
        if targets is not None:
            deficit = np.maximum(0., targets[0]-result["energy"])
            deficit[targets[0] == 0] = 0
            check("checkpoint deficit", abs(deficit-result["reservoir_minimum_deficit_mwh"]))
            extras.update(target_mwh=targets[0][:96], deficit_mwh=deficit[:96])
        if terminal is not None:
            extras["terminal_value"] = terminal
        return committed(block), extras, expanded
