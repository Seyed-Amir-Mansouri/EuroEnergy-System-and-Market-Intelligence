import numpy as np
import pandas as pd
import pytest

from scripts.formation_alternatives import baseload_quantities, change, gas_bids, reservoir_curve
from scripts.formation_development import diagnostics, feasibility, signature
from scripts.formation_inputs import Replay
from scripts.formation_plan import registered


def test_pre_week_water_blocks_preserve_capacity_and_repeat_production_quantiles():
    config = registered()["alternatives"]["water_blocks"]
    production = np.array([3.] * 7 + [8., 9., 10.])
    prices = np.arange(10., 110., 10.)
    curve = reservoir_curve(production, prices, 11., config)
    widths, bids = zip(*curve, strict=True)
    assert widths[0] == 3. and bids[0] == 1.
    assert sum(widths) == pytest.approx(11.) and min(widths) > 0
    assert bids[-1] == 100. and sorted(bids) == list(bids)
    with pytest.raises(ValueError, match="history"):
        reservoir_curve(production, prices, 8., config)


def test_partial_history_skipped_and_national_floor_allocated_once():
    config = registered()["alternatives"]["baseload"]
    offers = pd.DataFrame(dict(country=["ES", "ES", "FR", "DK"], fuel=["Waste", "Waste", "Nuclear", "Gas"]))
    cap = np.array([[30., 10., 1., 2.], [1., 0., 0., 0.], [0., 0., 1., 2.]])
    history = pd.DataFrame({("ES", "Waste"): [10., 10.], ("FR", "Nuclear"): [1., np.nan]})
    amounts, omitted = baseload_quantities(offers, cap, history, config)
    assert omitted == ["FR/Nuclear"]
    assert np.array_equal(amounts[:, :2], [[7.5, 2.5], [1., 0.], [0., 0.]])
    assert not amounts[:, 2:].any()


def sample_costs():
    return dict(technology={"CCGT present 1": dict(efficiency_ncv=.56, kg_co2_per_net_gj=57, vom_reference_eur_per_mwh=1.6),
                            "OCGT new": dict(efficiency_ncv=.42, kg_co2_per_net_gj=57, vom_reference_eur_per_mwh=1.6)},
                weeks={"march": dict(auction_count=2, gas={"index_eur_per_mwh": dict.fromkeys(range(6), 36.)},
                                     carbon_auctions={"a": dict(tonnes=2, price_eur_per_tco2=70.),
                                                      "b": dict(tonnes=1, price_eur_per_tco2=100.)})})


def test_thermal_units_and_volume_weighted_carbon_with_no_imputed_auctions():
    config = registered()["alternatives"]["gas_blocks"]
    data = sample_costs()
    bids = gas_bids(config, data, "march")
    assert bids[0][1] == pytest.approx((40.+80.*57*3.6/1000)/.56+1.6)
    assert bids[1][1] > bids[0][1] and sum(q for q, _ in bids) == 1.
    data["weeks"]["march"]["carbon_auctions"].clear()
    with pytest.raises(ValueError, match="Missing"):
        gas_bids(config, data, "march")


def example():
    offers = pd.DataFrame(dict(country=["DK", "DK", "GB"], area=["DK1", "DK2", "GB"],
                               fuel=["Fossil gas", "Solar", "Fossil gas"]), index=["gas", "solar", "british"])
    links = pd.DataFrame(dict(origin=["DK1", "DK1"], destination=["DK2", "GB"], fixed_trade=[False, True]),
                         index=["DK1--DK2", "DK1--GB"])
    v = dict(price=np.array([[95., -2., 95.]]), available_mw=np.array([[110., 20., 80.]]),
             lower_mw=np.array([[-180., -1.]]), upper_mw=np.array([[180., -1.]]), demand_mw=np.ones((1, 3)))
    return Replay("march", "joint", pd.date_range("2026-03-23", periods=1, tz="UTC"),
                  pd.Index(["DK1", "DK2", "GB"]), offers, links, v, {}, {}, np.zeros((1, 3)),
                  np.ones((1, 3)), np.array([True]), "dummy")


def test_only_registered_changes_and_no_use_of_target_prices():
    r = example()
    prior = (None, None, None)
    before = signature(r)
    gas, _ = change(r, ["gas_blocks"], prior, sample_costs())
    assert gas.values["available_mw"][0].tolist() == [100., 20., 80., 10.]
    assert gas.values["price"][0, 2] == 95. and signature(r) == before
    r.actual[:] = np.nan
    assert signature(change(r, ["gas_blocks"], prior, sample_costs())[0]) == signature(gas)
    wider, _ = change(r, ["belt"], prior, {})
    assert wider.values["lower_mw"][0].tolist() == [-600., -1.]
    assert wider.values["upper_mw"][0].tolist() == [600., -1.]
    more, _ = change(r, ["renewable"], prior, {})
    assert more.values["available_mw"][0].tolist() == [110., 23., 80.]
    assert signature(r) == before
    with pytest.raises(ValueError, match="Unregistered"):
        change(r, ["gas_blocks", "belt"], prior, {})


def test_diagnostics_and_shortage_gate_check_components_separately():
    r = example()
    r.values.update(unmodelled_generation_mw=np.array([[1., 0., 0.]]),
                    unmodelled_absorption_mw=np.array([[0., 1., 0.]]))
    assert diagnostics(r).tolist() == [True]
    a = dict(total=dict(artificial_supply_mwh=0., artificial_absorption_mwh=2.), shortage_cuts={})
    b = dict(total=dict(artificial_supply_mwh=1., artificial_absorption_mwh=0.),
             shortage_cuts={"ES": dict(shortage_mwh=2., minimum_shortage_mwh=1.)})
    assert feasibility(a, b) == ["artificial_supply_mwh", "unexplained_shortage_mwh"]
