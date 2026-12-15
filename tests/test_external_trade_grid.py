from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from euroenergy.external_trade import national
from euroenergy.external_trade_grid import PAIRS, combine, injections, label, placement
from euroenergy.external_trade_grid_audit import check_positions, complete_hours, panel
from euroenergy.french_solvers import scheduled
from euroenergy.nordic_archive import CLOCK


def example():
    markets = [national(pair)[0] for pair in PAIRS]
    buses = pd.DataFrame({"area": markets+["AL", "AL", "UA"], "is_ac": True}, index=markets+["a", "b", "u"])
    links = [(inside, "u" if outside == "UA" else "a", 100.) for inside, outside in map(national, PAIRS)]
    links.append(("b", "GR", 300.))
    grid = SimpleNamespace(buses=buses, branches=pd.DataFrame(links, columns=["bus0", "bus1", "rating_mw"]))
    weights = pd.Series(1., index=buses.index)
    weights.loc[["a", "b"]] = .5
    return grid, weights


def test_exterior_ratings_are_direction_independent_and_preserve_signed_country_totals():
    grid, weights = example()
    cuts, terminals = placement(grid, weights, "terminals")
    _, sites = placement(grid, weights, "sites")
    assert cuts["AL-to-GR"][[0, -1]].tolist() == [-1, 1]
    trade = pd.DataFrame({p: np.full(len(CLOCK), 0.) for p in PAIRS}, index=CLOCK)
    trade["GR", "AL"] = 80.
    trade["XK", "AL"] = -20.
    trade["RO", "UA-IPS"] = -50.
    assert injections(grid, trade, terminals)[0, -3:].tolist() == [0., 60., -50.]
    assert injections(grid, trade, sites)[0, -3:].tolist() == [30., 30., -50.]
    with pytest.raises(ValueError, match="Misaligned"):
        injections(grid, trade.iloc[:, ::-1], sites)
    with pytest.raises(ValueError, match="net position"):
        injections(grid, trade, terminals*.5)


def test_all_crossings_must_be_accounted_for():
    grid, weights = example()
    grid.branches.loc[0, "rating_mw"] = np.nan
    with pytest.raises(ValueError, match="unrated"):
        placement(grid, weights, "terminals")
    grid, weights = example()
    grid.branches.loc[len(grid.branches)] = ["a", "MD", 150.]
    with pytest.raises(ValueError, match="Incomplete"):
        placement(grid, weights, "sites")
    with pytest.raises(ValueError, match="alignment"):
        placement(grid, weights[::-1], "terminals")


def test_fixed_injection_never_adds_domestic_flexibility_or_sheddable_load():
    grid, _ = example()
    outside = grid.buses.area.isin(["AL", "UA"]).to_numpy()
    original = tuple(np.zeros(len(outside)) for _ in range(5))
    original[0][0] = 10.
    shift = np.zeros(len(outside))
    shift[-3:] = [0., 60., -50.]
    combined = combine(original, shift, outside)
    assert all(np.array_equal(a, b) for a, b in zip(combined[:3], original[:3]))
    assert scheduled(combined).sum() == 0.
    exports = {label(p): 0. for p in PAIRS}
    exports.update({"AL-to-GR": 60., "UA-IPS-to-RO": -50.})
    row = {"exports_mw": exports, "artificial_mw": 0.}
    assert check_positions(row, grid, combined) == 0.
    exports["AL-to-GR"] = 0.
    with pytest.raises(ValueError, match="position"):
        check_positions(row, grid, combined)
    with pytest.raises(ValueError, match="Unbalanced"):
        combine(original, -shift, outside)
    original[2][-1] = 1.
    with pytest.raises(ValueError, match="Overlapping"):
        combine(original, shift, outside)


def test_held_dispatch_requires_all_four_matched_quarters():
    assert complete_hours([]).empty
    assert complete_hours([0, 1, 3, 4, 5, 6, 7]).equals(CLOCK[4:5])
    assert complete_hours(list(range(672))).equals(CLOCK[::4])
    with pytest.raises(ValueError):
        complete_hours([0, 1, 1, 3])
    with pytest.raises(ValueError):
        complete_hours([-1])


def test_albanian_orientation_and_grid_clock():
    rows = [{"utc_start": t.isoformat(), "exports_mw": {"AL-to-GR": 42., "GR--AL": -42.}} for t in CLOCK]
    assert panel(rows).index.equals(CLOCK)
    with pytest.raises(ValueError):
        panel(rows[::-1])
    rows[0]["exports_mw"]["AL-to-GR"] = -42.
    with pytest.raises(ValueError):
        panel(rows)
