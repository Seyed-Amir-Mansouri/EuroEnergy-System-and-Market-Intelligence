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
    flow_based: pd.DataFrame | None = None


class Market:
    def __init__(self, areas, offers, corridors, *, flow_based_positions=None, hydrogen_areas=(),
                 synthetic_fuel_areas=(), heat_areas=(), conversion_links=None, variable_conversions=(),
                 directed_transfer_costs=None):
        """
        Areas index the balance rows. Offers have area and price columns.
        Corridors have origin and destination columns, with positive export
        from the origin. A fixed trade is represented by equal lower/upper bounds.
        A directed conversion delivers a fraction of the power drawn at its source.
        Optional flow-based positions map corridor flows to the coordinates of the domain.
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
        if (not isinstance(hydrogen_areas, (list, tuple)) or not all(isinstance(area, str) for area in hydrogen_areas)
                or len(set(hydrogen_areas)) != len(hydrogen_areas)
                or not set(hydrogen_areas) <= set(areas)):
            raise ValueError("Hydrogen areas must be distinct declared market areas")
        self.hydrogen = self.areas.isin(hydrogen_areas)
        if (not isinstance(synthetic_fuel_areas, (list, tuple))
                or not all(isinstance(area, str) for area in synthetic_fuel_areas)
                or len(set(synthetic_fuel_areas)) != len(synthetic_fuel_areas)
                or not set(synthetic_fuel_areas) <= set(areas) - set(hydrogen_areas)):
            raise ValueError("Synthetic fuel areas must be distinct declared market areas")
        self.synthetic_fuel = self.areas.isin(synthetic_fuel_areas)
        if (not isinstance(heat_areas, (list, tuple)) or not all(isinstance(area, str) for area in heat_areas)
                or len(set(heat_areas)) != len(heat_areas)
                or not set(heat_areas) <= set(areas) - set(hydrogen_areas) - set(synthetic_fuel_areas)):
            raise ValueError("Heat areas must be distinct declared market areas")
        self.heat = self.areas.isin(heat_areas)
        self.electricity = ~(self.hydrogen | self.synthetic_fuel | self.heat)
        self.carriers = np.select([self.hydrogen, self.synthetic_fuel, self.heat],
                                  ["hydrogen", "synthetic fuel", "heat"], default="electricity")
        self.conversions = self.carriers[origin] != self.carriers[destination]
        links = {} if conversion_links is None else conversion_links
        if not isinstance(links, dict) or set(links) != set(corridors.index[self.conversions]):
            raise ValueError("Declare one conversion for every link between different carriers")
        if (len(set(variable_conversions)) != len(variable_conversions)
                or not set(variable_conversions) <= set(corridors.index[self.electricity[origin] & self.heat[destination]])):
            raise ValueError("Weather-dependent conversion factors require electricity-to-heat links")
        self.variable_columns = np.flatnonzero(corridors.index.isin(variable_conversions))
        self.variable_destinations = destination[self.variable_columns]
        received, conversion_cost = np.ones(n_corridor), np.zeros(n_corridor)
        delivered_cost = np.zeros(n_corridor)
        for i in np.flatnonzero(self.conversions):
            values = links[corridors.index[i]]
            required = {"efficiency", "cost_eur_per_mwh_received"}
            if not isinstance(values, dict) or not required <= values.keys() <= required | {"cost_eur_per_mwh_drawn"}:
                raise ValueError("Each conversion needs its efficiency and cost per delivered MWh")
            efficiency, cost = values["efficiency"], values["cost_eur_per_mwh_received"]
            drawn_cost = values.get("cost_eur_per_mwh_drawn", 0.0)
            if (any(isinstance(v, bool) or not isinstance(v, (int, float)) or not np.isfinite(v)
                    for v in (efficiency, cost, drawn_cost)) or not 0 < efficiency <= 1):
                raise ValueError("Conversion efficiencies must be in (0, 1] with finite costs")
            received[i], delivered_cost[i] = efficiency, cost
            conversion_cost[i] = drawn_cost + efficiency * cost
        transfers = {} if directed_transfer_costs is None else directed_transfer_costs
        if not isinstance(transfers, dict) or not set(transfers) <= set(corridors.index[~self.conversions]):
            raise ValueError("Directed transfer costs must refer to same-carrier links")
        for name, cost in transfers.items():
            if isinstance(cost, bool) or not isinstance(cost, (int, float)) or not np.isfinite(cost) or cost < 0:
                raise ValueError("Directed transfer costs must be finite and nonnegative")
            conversion_cost[corridors.index.get_loc(name)] = cost
        self.directed_corridors = self.conversions | corridors.index.isin(transfers)
        self.received_fraction = received
        self.conversion_cost = conversion_cost
        self.variable_delivered_cost = delivered_cost[self.variable_columns]
        self.balance = sparse.csc_matrix(
            (np.r_[np.ones(n_offer + n_area), -np.ones(n_corridor), received],
             (np.r_[supply_rows, np.arange(n_area), origin, destination],
              np.r_[np.arange(n_offer + n_area), np.tile(np.arange(n_corridor) + n_offer + n_area, 2)])),
            shape=(n_area, n_offer + n_area + n_corridor),
        )
        self.objective = np.r_[offers.price, np.full(n_area, VALUE_OF_LOST_LOAD), conversion_cost]
        self.flow_based_areas = self.areas
        self.net_exports = -self.balance[:, n_offer + n_area:]
        if flow_based_positions is not None:
            if (not flow_based_positions.index.is_unique or not flow_based_positions.columns.equals(corridors.index)
                    or not np.isfinite(flow_based_positions.to_numpy(dtype=float)).all()):
                raise ValueError("Flow-based positions need distinct coordinates and one finite column per corridor")
            self.flow_based_areas = flow_based_positions.index
            self.net_exports = sparse.csc_matrix(flow_based_positions.to_numpy(dtype=float))

    def received_mw(self, flow, conversion_factors=None):
        received = flow * self.received_fraction
        if conversion_factors is not None:
            received[:, self.variable_columns] = flow[:, self.variable_columns] * conversion_factors
        return received

    def flow_based_net_positions(self, exchanges):
        positions = self.net_exports @ exchanges.reindex(self.corridors.index).to_numpy()
        return pd.Series(positions, index=self.flow_based_areas, name="net_position_mw")

    def _flow_based_rows(self, constraints, supply_columns):
        ptdf, ram = constraints.ptdf, constraints.ram_mw
        if (ptdf.empty or not ptdf.index.is_unique or not ptdf.columns.is_unique
                or not ptdf.index.equals(ram.index) or not ptdf.columns.isin(self.flow_based_areas).all()):
            raise ValueError("Flow-based coefficients must match the margin rows and refer to known positions")
        coefficients = ptdf.reindex(columns=self.flow_based_areas, fill_value=0).to_numpy(dtype=float)
        margins = ram.to_numpy(dtype=float)
        if not np.isfinite(coefficients).all() or not np.isfinite(margins).all():
            raise ValueError("Flow-based coefficients and margins must be finite")
        trades = sparse.csc_matrix(coefficients) @ self.net_exports
        return sparse.hstack((sparse.csc_matrix((len(ram), supply_columns)), trades), format="csc"), margins

    def clear(self, demand, availability, lower, upper, *, flow_based=None, offer_prices=None,
              external_net_import_mw=None):
        """Fixed trade with unmodeled neighbours is positive into the named electricity area.

        Keep the load shedding bound at domestic demand. The boundary series must be
        aligned to all rows. A flow-based study needs its own mapping to PTDF coordinates.
        """
        if self.variable_columns.size:
            raise ValueError("Weather-dependent conversions require chronological dispatch")
        demand = np.asarray(demand, dtype=float)
        availability = np.asarray(availability, dtype=float)
        lower = np.asarray(lower, dtype=float)
        upper = np.asarray(upper, dtype=float)
        if (demand.shape != (len(self.areas),) or availability.shape != (len(self.offers),)
                or lower.shape != (len(self.corridors),) or upper.shape != lower.shape):
            raise ValueError("Clearing inputs do not match the market dimensions")
        if (not np.isfinite(np.r_[demand, availability, lower, upper]).all()
                or (demand < 0).any() or (availability < 0).any() or (lower > upper).any()
                or (lower[self.directed_corridors] < 0).any()):
            raise ValueError("Clearing inputs require finite demand, availability and valid border bounds")
        required = demand
        if external_net_import_mw is not None:
            if (flow_based is not None or not isinstance(external_net_import_mw, pd.Series)
                    or not external_net_import_mw.index.equals(self.areas) or not self.areas.is_unique
                    or external_net_import_mw.dtype.kind not in "iuf"):
                raise ValueError("Require one aligned external net import per market area without PTDF constraints")
            imports = external_net_import_mw.to_numpy(dtype=float)
            if not np.isfinite(imports).all() or imports[~self.electricity].any():
                raise ValueError("External net imports require finite MW at electricity endpoints")
            required = demand - imports
        objective = self.objective
        if offer_prices is not None:
            offer_prices = np.asarray(offer_prices, dtype=float)
            if offer_prices.shape != availability.shape or not np.isfinite(offer_prices).all():
                raise ValueError("Clearing inputs need one finite price per offer")
            objective = objective.copy()
            objective[:len(offer_prices)] = offer_prices
        bounds = np.column_stack((
            np.r_[np.zeros(len(availability) + len(demand)), lower],
            np.r_[availability, demand, upper],
        ))
        flow_rows, margins = (None, None)
        if flow_based is not None:
            flow_rows, margins = self._flow_based_rows(flow_based, len(availability) + len(demand))
        result = linprog(
            objective, A_eq=self.balance, b_eq=required, A_ub=flow_rows, b_ub=margins, bounds=bounds, method="highs",
        )
        n_area = len(self.areas)
        variable_count = len(self.objective)
        balance = self.balance
        external = np.zeros((2, n_area))
        if result.status == 2:
            # Preserve the input schedules and expose inconsistent external balances.
            identity = sparse.eye(n_area, format="csc")
            balance = sparse.hstack((self.balance, identity, -identity), format="csc")
            extended_flows = None
            if flow_rows is not None:
                extended_flows = sparse.hstack((flow_rows, sparse.csc_matrix((len(margins), 2 * n_area))), format="csc")
            result = linprog(
                np.r_[objective, np.full(2 * n_area, UNMODELLED_BALANCE_COST)],
                A_eq=balance, b_eq=required,
                A_ub=extended_flows, b_ub=margins,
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
            "balance_residual_mw": balance @ result.x - required,
        }, index=self.areas)
        if external_net_import_mw is not None:
            values["external_net_import_mw"] = imports
        flow_report = None
        if flow_rows is not None:
            used = flow_rows @ result.x[:variable_count]
            flow_report = pd.DataFrame({
                "ptdf_weighted_net_export_mw": used,
                "ram_mw": margins,
                "slack_mw": margins - used,
                "marginal_value_eur_per_mwh": -result.ineqlin.marginals,
            }, index=flow_based.ram_mw.index.rename("constraint"))
        return ClearingResult(
            values,
            pd.Series(result.x[:generation_end], index=self.offers.index, name="generation_mw"),
            pd.Series(result.x[demand_end:variable_count], index=self.corridors.index, name="exchange_mw"),
            flow_report,
        )
