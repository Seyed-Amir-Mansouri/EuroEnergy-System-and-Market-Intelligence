"""Split the historical Italian proxy, keeping real-time meters out of market inputs."""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import terna
from euroenergy.italian_market import ZONES, italian_prices, transfer_limits
from euroenergy.settlement_replay import _regional_borders
from euroenergy.zonal_inputs import STEP, read_registry
from euroenergy.zonal_replay import _assign_grid

MESSINA = "IT140-380"
CORSICA = "way/136594238"
SOURCES = {
    "Wind onshore": "eolico", "Wind offshore": "eolico", "Solar": "fotovoltaico",
    "Hydro Run-of-River": "idrico", "Hydro water reservoir": "idrico", "Hydro pumped storage": "idrico",
    "Geothermal": "geotermoelettrico", "Battery": "accumulo stand alone",
    **dict.fromkeys(("Biomass", "Waste", "Fossil hard coal", "Fossil gas", "Fossil coal-derived gas",
                     "Fossil oil", "Others"), "termoelettrico"),
}


def _verify_transit(grid, bus, kind, expected):
    adjacent = grid.branches.loc[grid.branches.bus0.eq(bus) | grid.branches.bus1.eq(bus)]
    opposite = adjacent.bus1.where(adjacent.bus0.eq(bus), adjacent.bus0)
    if not adjacent.kind.eq(kind).all() or opposite.value_counts().to_dict() != expected:
        raise ValueError(f"Unexpected topology at Italian transit cut {bus}")


def italian_grid(grid, grid_dir, crosswalk, spec, start, end):
    # The cut side of a zero-injection series junction is only a reporting choice.
    # No extra demand, supply or operator-confirmed terminal is inferred here.
    _verify_transit(grid, MESSINA, "lines", {"way/157912118-380": 1, "way/109997676-380": 4})
    _verify_transit(grid, CORSICA, "links", {"way/136762727": 1, "way/136789074": 1})
    grid, evidence = _assign_grid(grid, grid_dir, crosswalk, spec, start, end,
                                  transit_cuts={MESSINA: "IT-Sicily"})
    expected = {"way/157912118-380": "IT-Sicily", "way/109997676-380": "IT-Calabria",
                "way/136762727": "IT-Sardinia", "way/136789074": "IT-Centre-North"}
    if (grid.buses.area.loc[list(expected)].to_dict() != expected or grid.buses.at[CORSICA, "country"] != "FR"
            or grid.buses.at[CORSICA, "is_ac"]):
        raise ValueError("Unexpected Messina or SACOI endpoints")
    grid.buses["transit_only"] = grid.buses.index.isin([MESSINA, CORSICA])
    grid.buses.at[CORSICA, "area"] = "IT-Sardinia"
    evidence["zero_injection_cut_sides"] = {MESSINA: "IT-Sicily", CORSICA: "IT-Sardinia"}
    return grid, evidence


def _offers(history, shares):
    rows, capacity = [], {}
    for key, row in history.offers.loc[history.offers.area.eq("IT")].iterrows():
        if row.fuel not in SOURCES:
            raise ValueError(f"No Italian technology proxy for {key}")
        weights = shares[SOURCES[row.fuel]]
        if (set(weights.index) != set(ZONES) or weights.index.has_duplicates or not np.isfinite(weights).all()
                or weights.lt(0).any() or not np.isclose(weights.sum(), 1, rtol=0, atol=1e-10)):
            raise ValueError(f"Invalid allocation for {key}")
        for area, weight in weights.items():
            if weight == 0:
                continue
            offer = area + "/" + key.split("/", 1)[1]
            rows.append({**row.to_dict(), "offer": offer, "area": area})
            capacity[offer] = history.available[key] * weight
    if not rows:
        raise ValueError("No Italian offers to allocate")
    return pd.DataFrame(rows).set_index("offer", verify_integrity=True), pd.DataFrame(capacity)


def allocate_italy(history, grid, root, registry, crosswalk, timeline, transfer_case, *,
                   annual="GenerationPlants", load_basis="shares", independent_limits=None):
    spec, digest = read_registry(registry)
    study = history.demand.index
    if (spec["country"] != "IT" or "IT" not in history.demand or not
            pd.Timestamp(spec["valid_from_utc"]) <= timeline[0] < study[0] < study[-1] + STEP <=
            pd.Timestamp(spec["valid_to_utc"])):
        raise ValueError("Expected unsplit Italy and calibration inside the Italian registry window")
    grid, evidence = italian_grid(grid, Path(root) / "grid", crosswalk, spec, study[0], study[-1] + STEP)
    folder = Path(root) / "raw/terna"
    if load_basis not in ("shares", "market", "total"):
        raise ValueError("Unknown Italian demand basis")
    load_name = "MarketLoad" if load_basis == "market" else "TotalLoad"
    absolute_load = load_basis != "shares"
    measured, loads = terna.demand(folder, timeline, load_name)
    measured = measured.loc[study, list(ZONES)]
    demand = measured if absolute_load else measured.div(measured.sum(axis=1), axis=0).mul(
        history.demand.IT, axis=0)
    if not absolute_load and not np.allclose(demand.sum(axis=1), history.demand.IT, atol=1e-6, rtol=0):
        raise ValueError("National Italian demand changed during allocation")
    imputed = pd.DataFrame({z: False if absolute_load else history.demand_imputed.IT for z in ZONES}, index=study)
    shares, technology = terna.allocation(folder, spec, annual)
    offers, available = _offers(history, shares)
    other = history.offers.loc[history.offers.area.ne("IT")]
    if independent_limits is None:
        prices, price_receipt = italian_prices(root, timeline)
    else:
        # A44 observations are attached centrally after clearing.
        prices, price_receipt = {}, {"source": "independent A44 panel after clearing"}
    for zone in prices.keys() & history.prices.keys():
        original, minutes, _ = history.prices[zone]
        paired = original.reindex(timeline).dropna()
        if minutes != 15 or not np.allclose(prices[zone][0].loc[paired.index], paired, atol=0.005, rtol=0):
            raise ValueError(f"Price evidence disagrees for {zone}")
    corridors, references, methods = _regional_borders(history, grid, spec, {}, transfer_case)
    bounds, limits = transfer_limits(root, study, spec) if independent_limits is None else independent_limits
    reverse, forward = bounds
    for border in forward:
        if corridors.at[border, "fixed_trade"]:
            raise ValueError("Italian domestic schedules must be optimised")
        methods[border] = "entsoe_11_1_implicit_directional_quarter"
        lo, hi = reverse[border].max(), forward[border].max()
        corridors.loc[border, ["reverse_limit_mw", "forward_limit_mw", "limit_mw", "capacity_basis"]] = (
            lo, hi, max(lo, hi), methods[border])
    old = history.coverage.loc[history.coverage.country.ne("IT")]
    label = f"Terna {load_name}" if absolute_load else "Energy-Charts allocated by Terna TotalLoad shares"
    # Inventory all domestic buses, including the zero-injection Messina junction.
    # The Corsican terminal remains in the French count.
    sites = grid.buses.loc[grid.buses.country.eq("IT")].area.value_counts()
    rows = [dict(country="IT", model_market_area=z, market_status="modelled", delivery_timezone="Europe/Rome",
                 native_load_minutes=15, demand_and_generation_source=f"{label} / offers allocated by {annual} 2024",
                 load_basis="actual" if absolute_load else "reconstructed_from_load_shares",
                 load_total_intervals=len(study), load_observed_intervals=len(study) if absolute_load else 0,
                 load_interpolated_intervals=int(imputed[z].sum()), price_series=z, subzone_prices_use_area_proxy=False,
                 grid_buses=sites[z]) for z in ZONES]
    receipt = dict(registry=spec, registry_sha256=digest, grid=evidence, prices=price_receipt, limits=limits,
                   terna={load_name: loads, annual: technology}, offer_allocation=SOURCES, absolute_load=absolute_load,
                   capacity_methods=methods, national_demand_mwh=float(history.demand.IT.sum()/4),
                   replay_demand_mwh=(demand.sum()/4).to_dict(),
                   assignment_by_bus=grid.buses.loc[grid.buses.country.eq("IT"), "area"].to_dict(),
                   availability="Retrospective reconstruction. Publication and revision history unavailable.")
    return replace(
        history, demand=history.demand.drop(columns="IT").join(demand),
        demand_imputed=history.demand_imputed.drop(columns="IT").join(imputed),
        offers=pd.concat([other, offers], verify_integrity=True), available=history.available[other.index].join(available),
        corridors=corridors, reference_exchange=references, prices={**history.prices, **prices},
        coverage=pd.concat([old, pd.DataFrame(rows)], ignore_index=True),
    ), grid, receipt, bounds
