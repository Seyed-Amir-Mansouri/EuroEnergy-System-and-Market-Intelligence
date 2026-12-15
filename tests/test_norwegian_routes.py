import numpy as np
import pandas as pd
import pytest

from euroenergy.nordic_domain import BORDERS as MONITORS
from euroenergy.nordic_meters import DC, EXTERNAL, GB
from euroenergy.norwegian_routes import BORDERS, DOMESTIC, STUDY, _dispatch, _paths, _targets
from euroenergy.norwegian_route_validation import METRICS, _score, _verify
from euroenergy.norwegian_spatial import ZONES
from euroenergy.zonal_flow import EXTERIOR


def test_projection_respects_exchange_directions_and_fixed_british_trade():
    p = pd.DataFrame(0., index=STUDY, columns=list(MONITORS))
    p["NO2--NO2_NSL"] = 255
    p["NO2--NO5"] = 42
    p["FI--NO4"] = 9
    p["NO1--SE3"] = 16
    p["NO2--NO2_NK"] = -8
    x = pd.DataFrame(0., index=STUDY, columns=[*BORDERS, "NO2--NO5"])
    x[GB], x["NO2--NO5"], x["DE-LU--NO2"] = 700, 32, 8
    solution = {"projected_flows": p, "transfers": x}
    targets, cut = _targets(solution, False)
    assert targets[GB].eq(700).all() and cut.eq(-42).all()
    assert targets["FI--NO4"].eq(9).all() and targets["NO1--SE3"].eq(-16).all()
    assert targets[list(DC)].equals(x[list(DC)])
    assert _targets(solution, True)[1].eq(-32).all()
    p.loc[STUDY[0], "NO2--NO2_NK"] = 8
    with pytest.raises(ValueError, match="converter"):
        _targets(solution, False)


def _solution():
    # Two equal sites for each zone. Half the reservoir inventory maps to the first.
    sites = [f"bus{i}" for i in range(10)]
    buses = pd.DataFrame({"area": [a for a in ZONES for _ in range(2)] + [None]}, index=sites + [EXTERIOR])
    allocation = np.zeros((5, 11))
    allocation[:, :-1] = np.repeat(np.eye(5), 2, axis=1)/2
    shares = pd.Series([.5, 0.] * 5, index=sites)
    demand = pd.DataFrame(10., index=STUDY, columns=ZONES)
    offers = pd.DataFrame({"area": ZONES, "country": "NO", "fuel": "Hydro water reservoir"}, index=ZONES)
    available = demand * 2
    borders = pd.DataFrame({"fixed_trade": [True]}, index=[GB])
    fixed = pd.DataFrame({GB: 6.}, index=STUDY)
    balance = demand.rename_axis(index="utc_start", columns="area").stack().rename("demand_mw").reset_index()
    balance = balance.assign(unserved_mw=0., unmodelled_generation_mw=0., unmodelled_absorption_mw=0.)
    solution = {"balance": balance, "transfers": fixed.copy(), "net_positions": demand * .02,
                "dispatch": (demand * .9).rename(columns={"NO1": "NO1/block1"})}
    baseline = np.zeros((len(STUDY), 4, 11))
    baseline[:, 3, :-1] = 5.
    return solution, (demand, offers, available, borders, fixed, fixed), buses, (allocation, shares), baseline


def test_rebuild_uses_market_energy_and_preserves_partial_assignment_and_headroom():
    args = _solution()
    values = _dispatch(*args)
    assert np.allclose(values[:, 0, -1], 5)
    assert np.allclose(values[:, 0].sum(axis=1), 0)
    assert np.allclose(values[:, 2, :2], [6.75, 2.25])
    assert np.allclose(values[:, 1, :2], [8.25, 2.75])
    assert np.array_equal(values[:, 3], args[-1][:, 3])
    args[0]["net_positions"].iloc[0, 0] += .2
    with pytest.raises(ValueError, match="energy"):
        _dispatch(*args)


def test_disallow_changed_load_or_nonzero_market_slack():
    args = _solution()
    args[0]["balance"].loc[0, "unserved_mw"] = 1.
    with pytest.raises(ValueError, match="loads"):
        _dispatch(*args)
    args[0]["balance"].loc[0, "unserved_mw"] = 0.
    args[0]["transfers"].iloc[1, 0] = 7.
    with pytest.raises(ValueError, match="British"):
        _dispatch(*args)


def _export():
    terminals = pd.DataFrame({"border": [*BORDERS, GB], "rating_mw": [100.] * 9 + [300.]},
                             index=[f"line{i}" for i in range(10)])
    targets = pd.DataFrame(0., index=STUDY, columns=BORDERS)
    targets[GB] = 120.
    path = pd.DataFrame(_paths(targets, terminals.border, terminals.rating_mw),
                        index=STUDY, columns=terminals.index)
    assert path["line8"].eq(30.).all() and path["line9"].eq(90.).all()
    results = pd.DataFrame(0., index=STUDY, columns=[*METRICS, DOMESTIC, "market_cut_mw"])
    table = results.join(path.add_prefix("target/")).join(path.add_prefix("actual/"))
    table["market_import_mw"] = 120.
    return table, terminals


def test_reject_thermal_violation_even_when_country_exchange_is_preserved():
    table, terminals = _export()
    table.loc[STUDY[0], ["actual/line8", "actual/line9"]] = [110, 10]
    with pytest.raises(ValueError, match="rating"):
        _verify(table, terminals, "control")


def test_rounded_projection_can_only_change_objective_not_energy():
    table, terminals = _export()
    table.loc[STUDY[0], "target/line1"] += .9
    target, grid, metrics = _verify(table, terminals, "control")
    assert metrics["max_target_gap_mw"] == pytest.approx(.9)
    assert metrics["max_net_error_mw"] == 0.
    with pytest.raises(ValueError, match="energy"):
        _verify(table, terminals, "bilateral")
    table.loc[STUDY[0], "actual/line1"] += .9
    with pytest.raises(ValueError, match="energy"):
        _verify(table, terminals, "control")
    target[GB] += 90
    scores = _score(target, grid)
    assert scores["nine_external"]["count"] == 6048 and scores["eight_excluding_gb"]["count"] == 5376
    assert scores["nine_external"]["mae"] > 10 > scores["eight_excluding_gb"]["mae"]
    with pytest.raises(ValueError, match="matched"):
        _score(target.iloc[:-1], grid)
