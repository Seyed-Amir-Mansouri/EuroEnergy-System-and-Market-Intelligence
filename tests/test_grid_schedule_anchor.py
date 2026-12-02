import numpy as np
import pandas as pd
import pytest

from euroenergy.grid import Grid, physical_dispatch


@pytest.mark.parametrize(("rating", "target", "allowance", "expected", "redispatch"), [
    (100.0, 30.0, 0.0, [30.0, 50.0], 0.0),
    (30.0, 10.0, 0.0, [30.0, 30.0], 40.0),
    (30.0, 10.0, 5.0, [29.0, 30.0], 42.0),
])
def test_border_anchor_routes_flow_within_redispatch_budget(rating, target, allowance, expected, redispatch):
    buses = pd.DataFrame(index=["source", "sink"])
    branches = pd.DataFrame({
        "bus0": ["source", "source"], "bus1": ["sink", "sink"], "kind": ["links", "links"],
        "rating_mw": [rating, rating], "susceptance_mw": [np.nan, np.nan],
    }, index=["first", "second"])
    grid = Grid(buses, branches, {})
    flow, actions = physical_dispatch(
        grid, [80.0, -80.0], [0.0, 80.0], [80.0, 0.0], [0.0, 80.0], enforce_thermal=True,
        border_anchor=(np.array([[1.0, 0.0]]), np.array([target])),
        anchor_redispatch_allowance_pct=allowance,
    )
    assert flow.tolist() == pytest.approx(expected, abs=1e-4)
    assert actions.up_mw.sum() + actions.down_mw.sum() == pytest.approx(redispatch, abs=1.01e-4)
    assert actions.unserved_mw.sum() == 0.0
    assert actions.unmodelled_injection_mw.sum() == actions.unmodelled_withdrawal_mw.sum() == 0.0
