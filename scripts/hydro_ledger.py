"""G04 quarter-level accounting from primitive arrays, independent of the dispatch and its audit."""

import numpy as np
from scipy.sparse import csr_matrix


STEP = 0.25
TOL = 1e-5


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def check(name, *errors):
    worst = max(float(np.max(v, initial=0.)) for v in errors)
    require(np.isfinite(worst) and worst <= TOL, f"{name} residual {worst:g}")
    return worst


def supply_gaps(shortage, demand, optimistic_supply, rated, inherited, reserved):
    """Nested local ceilings. Each gap is conditional on the assumptions before it."""
    required = demand - optimistic_supply
    power = np.maximum(0., required-rated)
    stock = np.maximum(0., required-inherited)
    reserve = np.maximum(0., required-reserved)
    check("nested supply bounds", inherited-rated, reserved-inherited, reserve-shortage, -shortage)
    # Do not let numerical tolerance allocate more than recorded unmet load.
    amount = np.maximum(0., shortage)
    power = np.minimum(power, amount)
    stock = np.clip(stock, power, amount)
    reserve = np.clip(reserve, stock, amount)
    return dict(power_gap=power, inherited_stock_gap=stock-power, minimum_stock_gap=reserve-stock,
                unresolved=amount-reserve)


def membership(areas, nodes):
    ids = {key: i for i, key in enumerate(areas)}
    require(len(ids) == len(areas) and all(k in ids for k in nodes), "Unknown or duplicate planning area")
    return csr_matrix((np.ones(len(nodes)), ([ids[k] for k in nodes], np.arange(len(nodes)))),
                      shape=(len(areas), len(nodes)))


class Accounting:
    def __init__(self, market, storage):
        self.areas = market["areas"]
        self.names = list(storage)
        self.offers = membership(self.areas, list(market["offers"].values()))
        self.sites = membership(self.areas, [item["area"] for item in storage.values()])
        self.sending = membership(self.areas, [pair[0] for pair in market["corridors"].values()])
        self.receiving = membership(self.areas, [pair[1] for pair in market["corridors"].values()])
        self.incidence = self.receiving - self.sending
        self.reservoir = np.array([s["kind"] == "reservoir" for s in storage.values()])
        require(all(s["kind"] in {"battery", "reservoir"} for s in storage.values()), "Unknown storage")
        for key in ("charge_efficiency", "discharge_efficiency", "energy_mwh", "charge_mw", "discharge_mw"):
            setattr(self, key, np.array([s[key] for s in storage.values()], dtype=float))
        for eff in (self.charge_efficiency, self.discharge_efficiency):
            require(((eff > 0) & (eff <= 1)).all(), "Invalid efficiency")
        self.widths = {}
        for width, fields in [
            (len(self.areas), "price demand unserved unmodelled_generation_mw unmodelled_absorption_mw"),
            (self.offers.shape[1], "generation available"),
            (self.incidence.shape[1], "lower upper exchange"),
            (len(storage), "discharge charge inflow_mw energy spill charge_limit_mw discharge_limit_mw "
                           "minimum_energy_mwh maximum_energy_mwh"),
        ]:
            self.widths.update(dict.fromkeys(fields.split(), width))

    def account(self, q, previous=None):
        require(all(np.isfinite(x).all() for x in q.values()), "Non-finite quarter")
        charge, discharge, inflow, spill = (q[k] for k in ("charge", "discharge", "inflow_mw", "spill"))
        pump, turbine = q["charge_limit_mw"], q["discharge_limit_mw"]
        minimum, maximum = q["minimum_energy_mwh"], q["maximum_energy_mwh"]
        opening, closing = q["initial_mwh"], q["energy"]
        if previous is None:
            # The frozen configuration initializes from dated limits once, at the beginning of the horizon.
            previous = np.where(self.reservoir, (minimum[0]+maximum[0])/2, minimum[0])
        before = np.vstack([opening, closing[:-1]])
        pumped = STEP*charge*self.charge_efficiency
        release = STEP*discharge/self.discharge_efficiency
        water_error = before + STEP*inflow + pumped - release - spill - closing
        residuals = dict(
            handoff_mwh=check("opening stock", abs(opening-previous)),
            stock_mwh=check("water balance", abs(water_error)),
            energy_bound_mwh=check("energy limits", -opening, opening-self.energy_mwh, -minimum, minimum-maximum,
                                   maximum-self.energy_mwh, closing-maximum, minimum-closing, -spill,
                                   spill[:, ~self.reservoir]),
            power_bound_mw=check("storage limits", -pump, -turbine, pump-self.charge_mw, turbine-self.discharge_mw,
                                 -charge, -discharge, charge-pump, discharge-turbine, -inflow,
                                 inflow[:, ~self.reservoir], np.minimum(charge, discharge)))
        # Battery charging and pumping are grid withdrawals. Spill is already MWh per interval.
        water = dict(opening_mwh=opening, natural_inflow_mwh=STEP*inflow.sum(0), grid_charge_mwh=STEP*charge.sum(0),
                     stored_charge_mwh=pumped.sum(0), release_mwh=release.sum(0),
                     grid_discharge_mwh=STEP*discharge.sum(0), spill_mwh=spill.sum(0), closing_mwh=closing[-1],
                     minimum_margin_mwh=(closing-minimum).min(0), peak_required_reserve_mwh=minimum.max(0),
                     end_required_reserve_mwh=minimum[-1], end_capacity_mwh=maximum[-1],
                     minimum_turbine_mw=turbine.min(0), maximum_turbine_mw=turbine.max(0),
                     maximum_charge_mw=pump.max(0), low_stock_hours=STEP*(closing-minimum <= TOL).sum(0),
                     binding_turbine_hours=STEP*((turbine > TOL) & (turbine-discharge <= TOL)).sum(0))

        supply, capacity = q["generation"], q["available"]
        flow, low, high = q["exchange"], q["lower"], q["upper"]
        unmet, load = q["unserved"], q["demand"]
        added, absorbed = q["unmodelled_generation_mw"], q["unmodelled_absorption_mw"]
        generated = (self.offers @ supply.T).T
        imports = (self.incidence @ flow.T).T
        supplied = (self.sites @ (discharge-charge).T).T
        residuals.update(
            dispatch_mw=check("nodal power", abs(generated + imports + supplied + unmet + added - absorbed - load)),
            market_bound_mw=check("market limits", -capacity, -supply, supply-capacity, low-high, low-flow, flow-high,
                                  -unmet, unmet-np.maximum(load, 0)),
            artificial_mwh=check("artificial balance", STEP*(abs(added).sum()+abs(absorbed).sum())))
        import_ceiling = (self.receiving @ high.T - self.sending @ low.T).T
        optimistic = (self.offers @ capacity.T).T + import_ceiling
        stock = before + STEP*inflow
        gross = np.minimum(turbine, np.maximum(stock, 0.)*self.discharge_efficiency/STEP)
        usable = np.minimum(turbine, np.maximum(stock-minimum, 0.)*self.discharge_efficiency/STEP)
        parts = supply_gaps(unmet, load, optimistic, *((self.sites @ v.T).T for v in (turbine, gross, usable)))
        at_limit = import_ceiling-imports <= TOL
        area = {name+"_mwh": STEP*values.sum(0) for name, values in
                dict(demand=load, generated=generated, imports=imports, net_storage=supplied, unmet=unmet,
                     unmet_at_import_ceiling=np.where(at_limit, unmet, 0.), **parts).items()}
        area.update(shortage_hours=STEP*(unmet > TOL).sum(0), peak_unserved_mw=unmet.max(0),
                    import_bound_hours=STEP*((unmet > TOL) & at_limit).sum(0))
        return water, area, residuals
