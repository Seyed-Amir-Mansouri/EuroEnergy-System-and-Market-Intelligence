"""Reconstruct scheduled reservoir targets and audit their committed deficits."""

from math import isclose

import numpy as np
import pandas as pd

from euroenergy.scenario_run import (
    RESERVOIR_DEFICIT_FIELD, _profile_clocks, _profiles, _slice_inputs, _storage_interpolation, _timeline_profiles,
)


TARGET = "reservoir_minimum_target_mwh"
PENALTY = "reservoir_minimum_penalty_eur_per_mwh"
TOLERANCE = 1e-6


class ReservoirTargetAudit:
    """Use the original input policy and committed end-of-quarter energy states."""

    def __init__(self, config, stores):
        costs = config[PENALTY]
        self.names = stores.index[stores.index.isin(costs)]
        self.columns = stores.index.isin(self.names)
        self.base_costs = np.array([costs[name] for name in self.names], dtype=float)
        target_profiles = config.get(f"{TARGET}_by_profile", {})
        explicit = {name for targets in target_profiles.values() for name in targets}
        self.legacy = ~self.names.isin(explicit)
        self.phases = config["phases"]
        self.profiles = _profiles({
            label: {TARGET: {
                name: (profile["minimum_energy_mwh"][name] if name not in explicit
                       else target_profiles.get(label, {}).get(name, 0.0))
                for name in self.names
            }}
            for label, profile in config["profiles"].items()
        }, {TARGET: self.names})
        self.interpolate = self.legacy.any() and config.get("interpolate_dated_storage", False)
        self.years = config.get("reservoir_minimum_target_year_by_profile", {})
        self.overrides = {
            label: np.array([values.get(name, costs[name]) for name in self.names])
            for label, values in config.get(f"{PENALTY}_by_profile", {}).items()
        }
        self.archive_fields = (TARGET, RESERVOIR_DEFICIT_FIELD)
        if self.overrides:
            self.archive_fields += (PENALTY,)
        self.active = np.zeros(len(self.names), dtype=int)
        self.total_deficit = np.zeros(len(self.names))
        self.peak_deficit = np.zeros(len(self.names))
        self.total_cost = np.zeros(len(self.names))

    def payload(self, data):
        for field in self.archive_fields:
            if np.any(np.abs(data[field][:, ~self.columns]) > TOLERANCE):
                raise ValueError(f"{field} records a reservoir without a configured target penalty")
        return {key: data[key][:, self.columns] for key in (*self.archive_fields, "energy")}

    def append(self, start, data):
        timeline = pd.date_range(start, periods=len(data["energy"]), freq="15min")
        labels = _timeline_profiles(self.phases, self.profiles, timeline)
        indices = np.arange(len(timeline))
        clocks = _profile_clocks(timeline)
        (target,) = _slice_inputs(indices, labels, self.profiles, clocks)
        if self.interpolate:
            following, (_, weights) = _storage_interpolation(self.phases, timeline)
            (following_target,) = _slice_inputs(indices, following, self.profiles, clocks)
            target[:, self.legacy] += weights[:, None] * (following_target[:, self.legacy] - target[:, self.legacy])
        # Legacy penalties apply to the nominal dated floor at hourly checkpoints.
        target[np.ix_(timeline.minute != 45, self.legacy)] = 0
        for label, year in self.years.items():
            target[np.ix_((labels == label) & (timeline.year != year), ~self.legacy)] = 0
        active = target > 0
        costs = np.broadcast_to(self.base_costs, target.shape).copy()
        for label in self.overrides.keys() & set(labels):
            costs[labels == label] = self.overrides[label]
        deficit = np.where(active, np.maximum(0, target - data["energy"]), 0)
        self._check(TARGET, data[TARGET], target, timeline)
        self._check(RESERVOIR_DEFICIT_FIELD, data[RESERVOIR_DEFICIT_FIELD], deficit, timeline)
        if self.overrides:
            self._check(PENALTY, data[PENALTY], np.where(active, costs, 0), timeline)
        self.active += active.sum(axis=0)
        self.total_deficit += deficit.sum(axis=0)
        np.maximum(self.peak_deficit, deficit.max(axis=0), out=self.peak_deficit)
        self.total_cost += (costs * deficit).sum(axis=0)

    def _check(self, field, actual, expected, timeline):
        differences = np.abs(actual - expected)
        if differences.max(initial=0) > TOLERANCE:
            row, col = np.unravel_index(differences.argmax(), differences.shape)
            raise ValueError(f"{field} for {self.names[col]} at {timeline[row].isoformat()} "
                             f"is {actual[row, col]:g}, expected {expected[row, col]:g}")

    def report(self, summary):
        reserves = {
            name: {"checkpoints": int(self.active[col]), "penalty_eur_per_mwh": float(self.base_costs[col]),
                   "total_checkpoint_deficit_mwh": float(self.total_deficit[col]),
                   "maximum_checkpoint_deficit_mwh": float(self.peak_deficit[col]),
                   "checkpoint_penalty_eur": float(self.total_cost[col])}
            for col, name in enumerate(self.names)
        }
        declared = summary.get("reservoir_minimum_targets")
        if declared is not None:
            fields = ("penalty_eur_per_mwh", "total_checkpoint_deficit_mwh", "maximum_checkpoint_deficit_mwh")
            if declared.keys() != reserves.keys():
                raise ValueError("Recomputed reservoir target assets differ from the scenario summary")
            for name in reserves:
                if any(not isclose(reserves[name][field], declared[name][field], rel_tol=1e-12, abs_tol=TOLERANCE)
                       for field in fields):
                    raise ValueError(f"Recomputed reservoir targets for {name} differ from the scenario summary")
        return reserves
