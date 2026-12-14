"""Sparse multi-period market dispatch with battery and reservoir continuity."""

from typing import NamedTuple

import numpy as np
from scipy import sparse
from scipy.optimize import Bounds, LinearConstraint, linprog, milp

from euroenergy.clearing import UNMODELLED_BALANCE_COST, VALUE_OF_LOST_LOAD


HOURS = 0.25
POWER_TOLERANCE = 1e-6
WEIGHTED_RESPONSE_HOURS_TOLERANCE = 1e-6
DEMAND_RESPONSE_MIP_REL_GAP = 1e-4
STORAGE_MODE_MIP_REL_GAP = 1e-8
CORRIDOR_BUDGET_TOLERANCE = 1e-5


class DailyActivationLimit(NamedTuple):
    start: int
    stop: int
    offer: int
    quarters: int

    def active_quarters(self, generation):
        return int(np.count_nonzero(generation[self.start:self.stop, self.offer] > POWER_TOLERANCE))


class DailyWeightedActivationLimit(NamedTuple):
    start: int
    stop: int
    offer: int
    hours: float

    def used_hours(self, generation, available, step_hours):
        dispatched = generation[self.start:self.stop, self.offer]
        capacity = available[self.start:self.stop, self.offer]
        fractions = np.divide(dispatched, capacity, out=np.zeros_like(dispatched), where=capacity > POWER_TOLERANCE)
        return float(fractions.sum() * step_hours)


class CorridorEnergyBudget(NamedTuple):
    remaining: float
    columns: tuple
    resource_per_mwh: tuple

    def used(self, exchange, step_hours):
        return float(np.sum(exchange[:, self.columns] @ self.resource_per_mwh) * step_hours)

    def constrain(self, matrix, rhs, cost, bounds, flow_offset, periods, width, step_hours):
        columns = np.asarray(self.columns)
        slots = np.arange(periods)[:, None] * width + flow_offset + columns
        if (np.any(bounds[slots, 0] < 0) or not np.isfinite(self.remaining) or self.remaining < 0):
            raise ValueError("A corridor resource budget requires nonnegative flows and remaining supply")
        rates = np.asarray(self.resource_per_mwh) * step_hours
        if np.sum(bounds[slots, 1] @ rates) <= self.remaining:
            return matrix, rhs, cost, bounds
        row = sparse.csc_matrix((np.tile(rates, periods), (np.zeros(slots.size, dtype=int), slots.ravel())),
                                shape=(1, len(cost)))
        constraint = sparse.bmat([[matrix, sparse.csc_matrix((len(rhs), 1))],
                                  [row, sparse.eye(1, format="csc")]], format="csc")
        return (constraint, np.r_[rhs, self.remaining], np.r_[cost, 0.0], np.vstack([bounds, (0.0, np.inf)]))


def _dispatch_modes(matrix, rhs, cost, bounds, charge, discharge, charge_limit, discharge_limit, groups):
    """Choose storage and demand-response modes, then fix them for LP pricing."""
    variables = len(cost)
    storage_modes = len(charge)
    counts = [len(columns) for columns, _ in groups]
    response = np.concatenate([columns for columns, _ in groups]) if groups else np.empty(0, dtype=int)
    response_modes = len(response)
    modes = storage_modes + response_modes
    power_rows = 2 * storage_modes + response_modes
    response_rows = np.arange(2 * storage_modes, power_rows)
    response_columns = np.arange(storage_modes, modes)
    power = sparse.csc_matrix(
        (np.ones(power_rows), (np.arange(power_rows), np.r_[charge, discharge, response])),
        shape=(power_rows + len(groups), variables),
    )
    mode_power = sparse.csc_matrix(
        (np.r_[-charge_limit, discharge_limit, -bounds[response, 1], np.ones(response_modes)],
         (np.r_[np.arange(2 * storage_modes), response_rows, power_rows + np.repeat(np.arange(len(groups)), counts)],
          np.r_[np.tile(np.arange(storage_modes), 2), response_columns, response_columns])),
        shape=(power_rows + len(groups), modes),
    )
    balance = sparse.hstack([matrix, sparse.csc_matrix((len(rhs), modes))], format="csc")
    exclusive = sparse.hstack([power, mode_power], format="csc")
    result = milp(
        np.r_[cost, np.zeros(modes)],
        integrality=np.r_[np.zeros(variables), np.ones(modes)],
        bounds=Bounds(np.r_[bounds[:, 0], np.zeros(modes)], np.r_[bounds[:, 1], np.ones(modes)]),
        constraints=[LinearConstraint(balance, rhs, rhs),
                     LinearConstraint(exclusive, -np.inf, np.r_[np.zeros(storage_modes), discharge_limit,
                                                                np.zeros(response_modes), [cap for _, cap in groups]])],
        options={"mip_rel_gap": DEMAND_RESPONSE_MIP_REL_GAP if groups else STORAGE_MODE_MIP_REL_GAP},
    )
    if result.status == 2:
        return None
    if not result.success:
        raise ValueError(f"Chronological integer dispatch failed: {result.message}")
    active = result.x[variables:] > 0.5
    charging = active[:storage_modes]
    bounds[charge[~charging], 1] = 0
    bounds[discharge[charging], 1] = 0
    bounds[response[~active[storage_modes:]], 1] = 0
    return max(0.0, float(result.fun - result.mip_dual_bound))


def _activation_groups(limits, bounds, width):
    groups = []
    for limit in limits:
        start, stop, offer, quarters = limit
        columns = np.arange(start, stop) * width + offer
        if quarters == 0:
            bounds[columns, 1] = 0
        else:
            columns = columns[bounds[columns, 1] > POWER_TOLERANCE]
            if len(columns) > quarters:
                groups.append((columns, quarters))
    return groups


def _activation_relaxation(groups, bounds):
    columns = np.concatenate([columns for columns, _ in groups])
    rows = np.repeat(np.arange(len(groups)), [len(columns) for columns, _ in groups])
    return (sparse.csc_matrix((1 / bounds[columns, 1], (rows, columns)), shape=(len(groups), len(bounds))),
            [cap for _, cap in groups])


def _include_weighted_activation(matrix, rhs, objective, bounds, limits, width, step_hours):
    groups = []
    for start, stop, offer, hours in limits:
        columns = np.arange(start, stop) * width + offer
        columns = columns[bounds[columns, 1] > POWER_TOLERANCE]
        if hours < len(columns) * step_hours:
            groups.append((columns, hours))
    if not groups:
        return matrix, rhs, objective, bounds
    rows, hours = _activation_relaxation(groups, bounds)
    count = len(groups)
    # Nonnegative slack keeps the budget in every LP and integer repricing path.
    matrix = sparse.bmat([[matrix, sparse.csc_matrix((len(rhs), count))],
                          [rows * step_hours, sparse.eye(count, format="csc")]], format="csc")
    return (matrix, np.r_[rhs, hours], np.r_[objective, np.zeros(count)],
            np.vstack([bounds, np.tile((0, np.inf), (count, 1))]))


def _rounded_activation_bounds(groups, bounds, solution):
    proposed = bounds.copy()
    for columns, cap in groups:
        fraction = solution[columns] / bounds[columns, 1]
        inactive = columns[np.argsort(-fraction, kind="stable")[cap:]]
        proposed[inactive, 1] = 0
    return proposed


class ChronologicalMarket:
    def __init__(self, market, stores):
        self.market = market
        self.stores = stores
        self.offer_count = len(market.offers)
        self.area_count = len(market.areas)
        self.market_count = len(market.objective)
        self.storage_count = len(stores)
        self.width = self.market_count + 4 * self.storage_count
        self._matrices = {}
        self.charge_limit = stores.charge_mw.to_numpy()
        self.discharge_limit = stores.discharge_mw.to_numpy()
        self.energy_limit = stores.energy_mwh.to_numpy()
        self.retained_value = stores.retained_value_eur_per_mwh.to_numpy()
        self.cycling_cost = stores.cycling_cost_eur_per_mwh.to_numpy()
        self.spill_limit = np.where(stores.kind.eq("reservoir"), np.inf, 0.0)
        zone_rows = market.areas.get_indexer(stores.area)
        if (zone_rows < 0).any():
            raise ValueError("Storage units must belong to known areas")
        self.storage_area = sparse.csc_matrix(
            (np.ones(self.storage_count), (zone_rows, np.arange(self.storage_count))),
            shape=(self.area_count, self.storage_count),
        )

    def _matrix(self, periods, step_hours):
        key = periods, step_hours
        if key in self._matrices:
            return self._matrices[key]
        count = self.storage_count
        zeros_zone = sparse.csc_matrix((self.area_count, count))
        zeros_base = sparse.csc_matrix((count, self.market_count))
        zeros_storage = sparse.csc_matrix((count, count))
        identity = sparse.eye(count, format="csc")
        market_rows = sparse.hstack(
            [self.market.balance, -self.storage_area, self.storage_area, zeros_zone, zeros_zone], format="csc",
        )
        current = sparse.hstack(
            [zeros_base, sparse.diags(-step_hours * self.stores.charge_efficiency.to_numpy()),
             sparse.diags(step_hours / self.stores.discharge_efficiency.to_numpy()), identity, identity],
            format="csc",
        ) if count else sparse.csc_matrix((0, self.width))
        previous = sparse.hstack(
            [zeros_base, zeros_storage, zeros_storage, -identity, zeros_storage], format="csc",
        )
        time = sparse.eye(periods, format="csc")
        lag = sparse.diags([np.ones(periods - 1)], [-1], shape=(periods, periods), format="csc")
        matrix = sparse.vstack(
            [sparse.kron(time, market_rows), sparse.kron(time, current) + sparse.kron(lag, previous)], format="csc",
        )
        self._matrices[key] = matrix
        return matrix

    def solve(self, demand, available, offer_price, lower, upper, inflow, initial, *, storage_bounds=None,
              reservoir_targets=None, terminal_value=None, step_hours=HOURS, allow_repricing=True,
              daily_activation_limits=(), certify_demand_response_with_lp=False, daily_weighted_activation_limits=(),
              corridor_budget=None, conversion_factors=None):
        if self.market.conversions.any() and np.any(np.asarray(lower)[:, self.market.conversions] < 0):
            raise ValueError("Conversion links require nonnegative input flow")
        if reservoir_targets is not None and storage_bounds is None:
            raise ValueError("Reservoir targets require dated storage bounds")
        periods = len(demand)
        variable = self.market.variable_columns
        if variable.size:
            conversion_factors = np.asarray(conversion_factors, dtype=float)
            if (conversion_factors.shape != (periods, len(variable)) or not np.isfinite(conversion_factors).all()
                    or (conversion_factors <= 0).any()):
                raise ValueError("Provide positive conversion factors for every variable link and interval")
        elif conversion_factors is not None:
            raise ValueError("Dated conversion factors require variable links")
        market_end = self.market_count
        offers = self.offer_count
        areas = self.area_count
        stores = self.storage_count
        limit_lower = np.zeros((periods, self.width))
        limit_lower[:, offers + areas:market_end] = lower
        charging = slice(market_end, market_end + stores)
        discharging = slice(market_end + stores, market_end + 2 * stores)
        energy = slice(market_end + 2 * stores, market_end + 3 * stores)
        if storage_bounds is None:
            charge, discharge, maximum = (
                np.broadcast_to(limit, (periods, stores)) for limit in (self.charge_limit, self.discharge_limit, self.energy_limit)
            )
            energy_reference = None
        else:
            charge, discharge, minimum, maximum = storage_bounds
            # Optimize energy relative to the carried state and cumulative natural inflow.
            energy_reference = initial + np.cumsum(step_hours * inflow, axis=0)
            limit_lower[:, energy] = minimum - energy_reference
            maximum = maximum - energy_reference
        limit_upper = np.column_stack((
            available, np.maximum(demand, 0), upper, charge, discharge, maximum,
            np.broadcast_to(self.spill_limit, (periods, stores)),
        ))
        bounds = np.column_stack([limit_lower.ravel(), limit_upper.ravel()])
        cost = np.zeros((periods, self.width))
        cost[:, :offers] = step_hours * offer_price
        cost[:, offers:offers + areas] = step_hours * VALUE_OF_LOST_LOAD
        cost[:, offers + areas:market_end] = step_hours * self.market.conversion_cost
        cost[:, charging] = step_hours * self.cycling_cost
        cost[:, discharging] = step_hours * self.cycling_cost
        cost[-1, energy] = -(self.retained_value if terminal_value is None else terminal_value)
        storage_rhs = np.zeros_like(inflow) if energy_reference is not None else step_hours * inflow.copy()
        if energy_reference is None:
            storage_rhs[0] += initial
        rhs = np.r_[demand.ravel(), storage_rhs.ravel()]
        matrix = self._matrix(periods, step_hours)
        if variable.size:
            difference = conversion_factors - self.market.received_fraction[variable]
            time = np.arange(periods)[:, None]
            rows = time * areas + self.market.variable_destinations
            columns = time * self.width + offers + areas + variable
            update = sparse.csc_matrix((difference.ravel(), (rows.ravel(), columns.ravel())), shape=matrix.shape)
            matrix = matrix + update
            cost[:, offers + areas + variable] += step_hours * difference * self.market.variable_delivered_cost
        objective = cost.ravel()
        market_rows = periods * areas
        physical_variables = len(objective)
        if reservoir_targets is not None:
            target, penalty = reservoir_targets
            time, store = np.nonzero(target)
            count = len(time)
            rows = np.arange(count)
            identity = sparse.eye(count, format="csc")
            energy_columns = sparse.csc_matrix(
                (np.ones(count), (rows, time * self.width + energy.start + store)), shape=(count, physical_variables),
            )
            extra_columns = sparse.csc_matrix((len(rhs), 2 * count))
            targets = sparse.hstack([energy_columns, identity, -identity], format="csc")
            matrix = sparse.vstack([sparse.hstack([matrix, extra_columns]), targets], format="csc")
            target_energy = target[time, store] - energy_reference[time, store]
            rhs = np.r_[rhs, target_energy]
            target_cost = np.broadcast_to(penalty, target.shape)
            objective = np.r_[objective, target_cost[time, store], np.zeros(count)]
            bounds = np.vstack([bounds, np.tile((0, np.inf), (2 * count, 1))])
        if daily_weighted_activation_limits:
            matrix, rhs, objective, bounds = _include_weighted_activation(
                matrix, rhs, objective, bounds, daily_weighted_activation_limits, self.width, step_hours,
            )
        if corridor_budget is not None:
            matrix, rhs, objective, bounds = corridor_budget.constrain(
                matrix, rhs, objective, bounds, offers + areas, periods, self.width, step_hours,
            )
        balance_variables_start = len(objective)
        activation_groups = _activation_groups(daily_activation_limits, bounds, self.width)

        def solve_lp(stage, *, allow_infeasible=False, upper_bound=None, variable_bounds=None):
            constraints = {} if upper_bound is None else dict(zip(("A_ub", "b_ub"), upper_bound, strict=True))
            for method, presolve in (("highs", True), ("highs", False), ("highs-ipm", False)):
                # Presolve can reject nearly active reservoir bounds before the solver sees them.
                result = linprog(objective, A_eq=matrix, b_eq=rhs,
                                 bounds=bounds if variable_bounds is None else variable_bounds, method=method,
                                 options={"presolve": presolve}, **constraints)
                if result.success or (not presolve and allow_infeasible and result.status == 2):
                    return result
            raise ValueError(f"Chronological dispatch failed during {stage}: {result.message}")

        def exceeds_duration(values):
            return any(limit.active_quarters(values) > limit.quarters for limit in daily_activation_limits)

        def storage_conflicts(values):
            return (values[:, charging] > POWER_TOLERANCE) & (values[:, discharging] > POWER_TOLERANCE)

        def simultaneous_storage(values):
            return storage_conflicts(values).any()

        def add_balance_repair():
            nonlocal matrix, objective, bounds
            # Keep the declared exchange bounds and identify unmet balance explicitly.
            identity = sparse.eye(market_rows, format="csc")
            zeros = sparse.csc_matrix((len(rhs) - market_rows, market_rows))
            injection = sparse.vstack([identity, zeros], format="csc")
            matrix = sparse.hstack([matrix, injection, -injection], format="csc")
            objective = np.r_[objective, np.full(2 * market_rows, step_hours * UNMODELLED_BALANCE_COST)]
            bounds = np.vstack([bounds, np.tile((0, np.inf), (2 * market_rows, 1))])

        solution = None
        lower_bound = None
        if certify_demand_response_with_lp and activation_groups:
            relaxation = _activation_relaxation(activation_groups, bounds)
            try:
                limited = solve_lp("relaxed demand-response duration", allow_infeasible=True, upper_bound=relaxation)
            except ValueError:
                limited = None
            if limited is not None and limited.success:
                solution, lower_bound = limited, limited.fun
        if solution is None:
            solution = solve_lp("physical dispatch", allow_infeasible=True)
            if solution.status == 2:
                add_balance_repair()
                solution = solve_lp("balance repair")
        values = solution.x[:physical_variables].reshape(periods, self.width)
        if lower_bound is None and activation_groups and exceeds_duration(values):
            relaxation = _activation_relaxation(activation_groups, bounds)
            # A coupled dispatch can require external balance when the duration budget binds.
            limited = solve_lp("relaxed demand-response duration", allow_infeasible=True, upper_bound=relaxation)
            if limited.success:
                solution = limited
                lower_bound = limited.fun
                values = solution.x[:physical_variables].reshape(periods, self.width)
        joint = simultaneous_storage(values)
        repriced = bool(joint) or exceeds_duration(values)
        integer_gap = 0.0
        activation_certified = False
        storage_lp_certified = False
        selected_modes_solved = False
        if joint and not activation_groups and self.market.conversions.any():
            relaxed_cost = solution.fun
            net_storage = (values[:, charging] * self.stores.charge_efficiency.to_numpy()
                           - values[:, discharging] / self.stores.discharge_efficiency.to_numpy())
            mode = net_storage > 0
            proposed = bounds.copy()
            powers = proposed[:physical_variables, 1].reshape(periods, self.width)
            powers[:, charging][~mode] = 0.0
            powers[:, discharging][mode] = 0.0
            try:
                candidate = solve_lp("proposed storage modes", allow_infeasible=True, variable_bounds=proposed)
            except ValueError:
                candidate = None
            if candidate is not None and candidate.success and np.isclose(candidate.fun, relaxed_cost, rtol=1e-9, atol=1e-5):
                trial = candidate.x[:physical_variables].reshape(periods, self.width)
                if not simultaneous_storage(trial):
                    solution, values = candidate, trial
                    integer_gap = max(0.0, candidate.fun - relaxed_cost)
                    repriced, storage_lp_certified = False, True
            if repriced and allow_repricing:
                # Each partial integer model relaxes the full set of mode constraints. Its
                # bound certifies the full problem when the repriced schedule clears every store.
                limited_modes = storage_conflicts(values)
                while True:
                    time_index, store_index = np.nonzero(limited_modes)
                    slots = time_index * self.width + store_index
                    proposed = bounds.copy()
                    gap = _dispatch_modes(matrix, rhs, objective, proposed, slots + charging.start,
                                          slots + discharging.start, charge[limited_modes], discharge[limited_modes], ())
                    if gap is None:
                        break
                    candidate = solve_lp("selected storage modes", variable_bounds=proposed)
                    trial = candidate.x[:physical_variables].reshape(periods, self.width)
                    conflicts = storage_conflicts(trial)
                    if not conflicts.any():
                        solution, values, integer_gap = candidate, trial, gap
                        selected_modes_solved = True
                        break
                    new_modes = conflicts & ~limited_modes
                    if not new_modes.any():
                        raise ValueError("Selected storage modes failed to prevent simultaneous operation")
                    limited_modes |= new_modes
        if certify_demand_response_with_lp and repriced and not joint and lower_bound is not None:
            # The fractional duration LP is a lower bound. Keeping only the allowed number
            # of quarters gives a feasible upper bound if it also respects the storage modes.
            proposed = _rounded_activation_bounds(activation_groups, bounds, solution.x)
            try:
                candidate = solve_lp("rounded demand-response dispatch", allow_infeasible=True, variable_bounds=proposed)
            except ValueError:
                candidate = None
            if candidate is not None and candidate.success:
                gap = max(0.0, candidate.fun - lower_bound)
                trial = candidate.x[:physical_variables].reshape(periods, self.width)
                if (gap <= DEMAND_RESPONSE_MIP_REL_GAP * abs(candidate.fun)
                        and not simultaneous_storage(trial) and not exceeds_duration(trial)):
                    solution, values, integer_gap = candidate, trial, gap
                    repriced, activation_certified = False, True
        if repriced and not selected_modes_solved:
            if not allow_repricing:
                return None
            for enforce_storage in ((True,) if joint else (False, True)):
                # If DSR-only integer dispatch respects storage modes, it certifies the joint optimum.
                reversible = (charge > 0) & (discharge > 0) & enforce_storage
                time_index, store_index = np.nonzero(reversible)
                slots = time_index * self.width + store_index
                mode_inputs = (slots + charging.start, slots + discharging.start, charge[reversible],
                               discharge[reversible], activation_groups)
                open_bounds = bounds.copy()
                integer_gap = _dispatch_modes(matrix, rhs, objective, bounds, *mode_inputs)
                if integer_gap is None:
                    if len(objective) > balance_variables_start:
                        raise ValueError("Chronological integer dispatch remains infeasible after balance repair")
                    add_balance_repair()
                    open_bounds = bounds.copy()
                    integer_gap = _dispatch_modes(matrix, rhs, objective, bounds, *mode_inputs)
                    if integer_gap is None:
                        raise ValueError("Chronological integer dispatch remains infeasible after balance repair")
                solution = solve_lp("integer dispatch repricing")
                values = solution.x[:physical_variables].reshape(periods, self.width)
                if not simultaneous_storage(values) or enforce_storage:
                    break
                bounds = open_bounds
        residual = float(np.max(np.abs(matrix @ solution.x - rhs), initial=0))
        energy_state = values[:, energy]
        if energy_reference is not None:
            energy_state = energy_state + energy_reference
            previous = np.vstack((initial, energy_state[:-1]))
            inflow_mwh = step_hours * (
                inflow + values[:, charging] * self.stores.charge_efficiency.to_numpy()
                - values[:, discharging] / self.stores.discharge_efficiency.to_numpy()
            )
            spill = values[:, market_end + 3 * stores:]
            residual = max(residual, float(np.max(np.abs(energy_state - previous - inflow_mwh + spill), initial=0)))
        if residual > 1e-5:
            raise ValueError(f"Chronological dispatch balance residual {residual:g} exceeds tolerance")
        if simultaneous_storage(values):
            raise ValueError("Chronological dispatch has simultaneous storage charging and discharge")
        if exceeds_duration(values):
            raise ValueError("Chronological dispatch exceeds a demand-response daily activation limit")
        if any(limit.used_hours(values, available, step_hours) > limit.hours + WEIGHTED_RESPONSE_HOURS_TOLERANCE
               for limit in daily_weighted_activation_limits):
            raise ValueError("Chronological dispatch exceeds a weighted demand-response daily activation limit")
        if (corridor_budget is not None
                and corridor_budget.used(values[:, offers + areas:market_end], step_hours)
                > corridor_budget.remaining + CORRIDOR_BUDGET_TOLERANCE):
            raise ValueError("Chronological dispatch exceeds a corridor resource budget")

        external = (solution.x[balance_variables_start:].reshape(2, periods, areas)
                    if len(objective) > balance_variables_start else np.zeros((2, periods, areas)))
        result = {
            "price": solution.eqlin.marginals[:market_rows].reshape(periods, areas) / step_hours,
            "generation": values[:, :offers], "unserved": values[:, offers:offers + areas],
            "unmodelled_generation_mw": external[0], "unmodelled_absorption_mw": external[1],
            "exchange": values[:, offers + areas:market_end],
            "charge": values[:, charging], "discharge": values[:, discharging],
            "energy": energy_state,
            "spill": values[:, market_end + 3 * stores:],
            "residual": residual, "repriced": repriced, "integer_objective_gap_eur": integer_gap,
            "demand_response_lp_certified": activation_certified,
            "storage_lp_certified": storage_lp_certified,
        }
        if reservoir_targets is not None:
            deficit = np.zeros_like(energy_state)
            deficit[time, store] = np.maximum(0, target[time, store] - energy_state[time, store])
            result["reservoir_minimum_deficit_mwh"] = deficit
        return result
