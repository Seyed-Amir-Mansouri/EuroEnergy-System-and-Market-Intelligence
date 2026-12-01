"""Sparse, capacity-limited market clearing used in the historical replay."""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import sparse
from scipy.optimize import linprog


VALUE_OF_LOST_LOAD = 4_000.0
UNMODELLED_BALANCE_COST = 20_000.0


@dataclass(frozen=True)
class ClearingResult:
    areas: pd.DataFrame
    dispatch: pd.Series
    exchanges: pd.Series


class Market:
    def __init__(self, areas, offers, corridors):
        """
        Areas index the balance rows. Offers have area and price columns.
        Corridors have origin and destination columns, with positive export
        from the origin. A fixed trade is represented by equal lower/upper bounds.
        """
        self.areas = pd.Index(areas, name="area")
        self.offers = offers
        self.corridors = corridors
        n_area, n_offer, n_corridor = len(areas), len(offers), len(corridors)
        supply_rows = self.areas.get_indexer(offers.area)
        origin = self.areas.get_indexer(corridors.origin)
        destination = self.areas.get_indexer(corridors.destination)
        if min(np.r_[supply_rows, origin, destination], default=0) < 0:
            raise ValueError("An offer or corridor references an unknown market area")
        self.balance = sparse.csc_matrix(
            (np.r_[np.ones(n_offer + n_area), -np.ones(n_corridor), np.ones(n_corridor)],
             (np.r_[supply_rows, np.arange(n_area), origin, destination],
              np.r_[np.arange(n_offer + n_area), np.tile(np.arange(n_corridor) + n_offer + n_area, 2)])),
            shape=(n_area, n_offer + n_area + n_corridor),
        )
        self.objective = np.r_[offers.price, np.full(n_area, VALUE_OF_LOST_LOAD), np.zeros(n_corridor)]

    def clear(self, demand, availability, lower, upper):
        demand = np.asarray(demand, dtype=float)
        availability = np.asarray(availability, dtype=float)
        lower = np.asarray(lower, dtype=float)
        upper = np.asarray(upper, dtype=float)
        if (demand.shape != (len(self.areas),) or availability.shape != (len(self.offers),)
                or lower.shape != (len(self.corridors),) or upper.shape != lower.shape):
            raise ValueError("Clearing inputs do not match the market dimensions")
        if (not np.isfinite(np.r_[demand, availability, lower, upper]).all()
                or (demand < 0).any() or (availability < 0).any() or (lower > upper).any()):
            raise ValueError("Clearing inputs require finite demand, availability and valid border bounds")
        bounds = np.column_stack((
            np.r_[np.zeros(len(availability) + len(demand)), lower],
            np.r_[availability, demand, upper],
        ))
        result = linprog(
            self.objective, A_eq=self.balance, b_eq=demand, bounds=bounds, method="highs",
        )
        n_area = len(self.areas)
        variable_count = len(self.objective)
        balance = self.balance
        external = np.zeros((2, n_area))
        if result.status == 2:
            # Preserve the input schedules and expose inconsistent external balances.
            identity = sparse.eye(n_area, format="csc")
            balance = sparse.hstack((self.balance, identity, -identity), format="csc")
            result = linprog(
                np.r_[self.objective, np.full(2 * n_area, UNMODELLED_BALANCE_COST)],
                A_eq=balance, b_eq=demand,
                bounds=np.vstack((bounds, np.tile((0, np.inf), (2 * n_area, 1)))),
                method="highs",
            )
            if result.success:
                external = result.x[variable_count:].reshape(2, n_area)
        if not result.success:
            raise ValueError(f"Market clearing failed: {result.message}")
        generation_end = len(self.offers)
        demand_end = generation_end + len(self.areas)
        values = pd.DataFrame({
            "demand_mw": demand,
            "unserved_mw": result.x[generation_end:demand_end],
            "simulated_price_eur_per_mwh": result.eqlin.marginals,
            "unmodelled_generation_mw": external[0],
            "unmodelled_absorption_mw": external[1],
            "balance_residual_mw": balance @ result.x - demand,
        }, index=self.areas)
        return ClearingResult(
            values,
            pd.Series(result.x[:generation_end], index=self.offers.index, name="generation_mw"),
            pd.Series(result.x[demand_end:variable_count], index=self.corridors.index, name="exchange_mw"),
        )
