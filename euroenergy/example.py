"""A small offline example of market separation and physical redispatch."""

import pandas as pd

from euroenergy.clearing import Market
from euroenergy.grid import Grid, physical_dispatch


def example():
    offers = pd.DataFrame(
        {"area": ["A", "B"], "price": [20, 90]}, index=["A-generator", "B-generator"]
    )
    borders = pd.DataFrame({"origin": ["A"], "destination": ["B"]}, index=["A--B"])
    cleared = Market(["A", "B"], offers, borders).clear([20, 80], [120, 100], [-60], [60])
    a, b = cleared.dispatch
    buses = pd.DataFrame(index=["A1", "B1", "B2"])
    branches = pd.DataFrame({
        "kind": ["lines", "lines"], "bus0": ["A1", "B1"], "bus1": ["B1", "B2"],
        "susceptance_mw": [1000, 1000], "rating_mw": [100, 20],
    }, index=["A1--B1", "B1--B2"])
    grid = Grid(buses, branches, {})
    series = ([a - 20, 0, b - 80], [120 - a, 0, 100 - b], [a, 0, b], [20, 0, 80])
    before, base_adjustment = physical_dispatch(grid, *series, enforce_thermal=False)
    after, adjustment = physical_dispatch(grid, *series, enforce_thermal=True)
    return {
        "basis": "illustrative",
        "prices_eur_per_mwh": cleared.areas.simulated_price_eur_per_mwh.to_dict(),
        "market_exchange_mw": cleared.exchanges.to_dict(),
        "market_generation_mw": cleared.dispatch.to_dict(),
        "physical_flow_before_mw": before.to_dict(),
        "physical_flow_after_mw": after.to_dict(),
        "redispatch_before_mw": (base_adjustment.up_mw - base_adjustment.down_mw).to_dict(),
        "redispatch_after_mw": (adjustment.up_mw - adjustment.down_mw).to_dict(),
        "unserved_mw": float(adjustment.unserved_mw.sum()),
    }
