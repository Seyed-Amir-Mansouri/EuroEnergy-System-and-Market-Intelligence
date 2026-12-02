import pandas as pd

from euroenergy.grid import Grid
from euroenergy.regional_grid import _mean_blocks, _regional_grid


def test_regional_cut_reweights_detached_bus_without_losing_scheduled_trade():
    buses = pd.DataFrame({
        "area": ["AT", "CH", "DE-LU", "FR", "IT", "IT", "SI"],
        "x": range(7), "y": 0.0, "is_ac": True, "voltage": 220,
    }, index=["at", "ch", "de", "fr", "it", "detached", "si"])
    branches = pd.DataFrame({
        "bus0": ["ch", "ch", "ch", "ch", "it", "detached"],
        "bus1": ["at", "de", "fr", "it", "si", "si"],
        "rating_mw": [100, 100, 100, 100, 60, 40],
    }, index=["at-link", "de-link", "fr-link", "it-link", "cut-1", "cut-2"])

    grid, allocation, boundary, cut_count, detached = _regional_grid(Grid(buses, branches, {}), ["IT--SI"])

    assert detached == cut_count == 1
    assert set(grid.buses.index) == {"at", "ch", "de", "fr", "it"}
    assert allocation.sum().eq(1).all()
    assert boundary["IT--SI"].to_dict() == {"at": 0.0, "ch": 0.0, "de": 0.0, "fr": 0.0, "it": -1.0}


def test_hourly_observation_requires_all_four_quarters():
    periods = pd.date_range("2026-03-23T00:00Z", periods=7, freq="15min")
    values = pd.DataFrame({"flow": [20, 40, 60, 80, 90, 90, 90]}, index=periods)
    averaged = _mean_blocks(values, 60)
    assert averaged.flow.iloc[0] == 50
    assert pd.isna(averaged.flow.iloc[1])
