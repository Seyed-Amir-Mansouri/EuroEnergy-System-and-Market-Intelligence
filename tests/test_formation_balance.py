import numpy as np
import pandas as pd
import pytest

from scripts.formation_balance import (PRICE, belt_errors, belt_frame, mapped_columns, net_exports,
                                       reconcile, shortage_cuts, tails)
from scripts.formation_inputs import Replay, load


def test_reject_unregistered_inputs_before_opening_any_files(tmp_path):
    for week, case in (("2026-04-13", "joint"), ("future", "joint"), ("march", "new")):
        with pytest.raises(ValueError, match="six frozen"):
            load(week, case, tmp_path)


def test_cut_cancels_internal_transfers_and_counts_a_shared_penalty_once():
    areas = pd.Index(["X", "Y", "A", "B"])
    links = pd.DataFrame(dict(origin=["A", "B", "Y", "X", "A"], destination=["B", "A", "B", "A", "X"],
                              fixed_trade=[False, True, True, False, False]))
    lower = np.array([[-50., 9., -10., -4., -3.]])
    upper = np.array([[50., 9., -10., 6., 8.]])
    load = np.array([[10., 10., 40., 20.]])
    capacity = np.array([[20., 20., 25., 30.]])
    prices = np.array([[10., 10., 4000., 4000.]])
    short = np.array([[0., 0., 6., 0.]])
    row, = shortage_cuts(areas, links, load, capacity, lower, upper, prices, short).values()
    assert row["fixed_links"] == 1 and row["free_links"] == 2
    assert row["fixed_net_exports_mwh"] == 10/4 and row["max_free_import_mwh"] == 9/4
    assert row["shortage_mwh"] == row["minimum_shortage_mwh"] == 1.5
    assert row["minimum_without_positive_fixed_net_exports_mwh"] == 0
    assert row["max_unexplained_mw"] == 0
    with pytest.raises(ValueError, match="exceeds"):
        shortage_cuts(areas, links, load, capacity, lower, upper, prices, short/2)


def test_fixed_import_cannot_be_removed_as_if_it_were_an_export():
    areas = pd.Index(["X", "Y"])
    links = pd.DataFrame(dict(origin=["X"], destination=["Y"], fixed_trade=[True]))
    flows = np.array([[-3.], [1.]])
    assert np.array_equal(net_exports(areas, links, flows), [[-3., 3.], [1., -1.]])
    demand, capacity = np.array([[10., 5.], [5., 8.]]), np.array([[6., 10.], [10., 6.]])
    deficit = np.array([[1., 0.], [0., 1.]])
    result = shortage_cuts(areas, links, demand, capacity, flows, flows, 4000*deficit, deficit)
    assert set(result) == {"X", "Y"}
    for row in result.values():
        assert row["minimum_shortage_mwh"] == row["minimum_without_positive_fixed_net_exports_mwh"] == .25


def replay():
    clock = pd.date_range("2026-03-23", periods=1, freq="15min", tz="UTC")
    offers = pd.DataFrame(dict(area=["DK1", "DK1", "DK2", "DK2"],
                               fuel=["Battery", "Wind", "Gas", "Hydro pumped storage"]),
                          index=["bat", "wind", "gas", "hydro"])
    links = pd.DataFrame(dict(origin=["DK1"], destination=["DK2"], fixed_trade=[False]), index=["DK1--DK2"])
    v = {k: np.zeros((1, 2)) for k in ("unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw",
                                     "balance_residual_mw")}
    v.update(generation_mw=np.array([[3., 2., 4., 1.]]), available_mw=np.array([[4., 2., 5., 1.]]),
             price=np.array([[15., -2., 170., 120.]]), demand_mw=np.array([[3., 7.]]),
             lower_mw=np.array([[-2.]]), upper_mw=np.array([[2.]]), simulated_exchange_mw=np.array([[2.]]))
    v[PRICE] = np.array([[15., 170.]])
    balance = dict(generation_mwh=2.5, demand_mwh=2.5, artificial_supply_mwh=0., artificial_absorption_mwh=0.)
    comparison = dict(observed_zones=["DK2", "DK1"],
                      results={"joint": dict(energy_balance=balance, market_unserved_mwh=0.)})
    summary = dict(zonal_reconstruction=dict(pumping_mwh={"DK2": .5},
                                             zonal_demand_including_pumping_mwh={"DK2": 1.75}))
    return Replay("march", "joint", clock, pd.Index(["DK1", "DK2"]), offers, links, v, summary, comparison,
                  np.array([[180., -1.]]), np.array([[170., 15.]]), np.array([True]), "dummy")


def test_storage_discharge_and_separately_reported_pumping_are_not_double_counted():
    r = replay()
    result = reconcile(r)
    assert result["total"]["generation_mwh"] == result["total"]["demand_mwh"] == 2.5
    assert result["shortage_cuts"] == {}
    first, second = result["by_area"].values()
    assert first["battery_discharge_mwh"] == .75 and first["separately_reported_pumping_mwh"] is None
    assert second["pumped_storage_discharge_mwh"] == .25 and second["separately_reported_pumping_mwh"] == .5
    assert second["free_net_exports_mwh"] == -.5
    r.values["unmodelled_absorption_mw"][0, 0] = 1.
    with pytest.raises(ValueError, match="energy balance"):
        reconcile(r)
    r.values["unmodelled_generation_mw"][0, 0] = 1.
    with pytest.raises(ValueError, match="Changed artificial"):
        reconcile(r)


def test_tail_accounting_uses_area_order_and_distinguishes_offer_from_dispatch():
    r = replay()
    assert mapped_columns(pd.Index(["IT", "NO", "DK", "SE"]), ["DK2", "IT-North", "SE1", "NO1"]).tolist() == [2, 0, 3, 1]
    result = tails(r)
    assert result["negative_requiring_more_than_negative_offers"] == 1
    assert result["negative_without_local_negative_offers"] == result["negative_with_unused_negative_offers"] == 0
    assert result["high_above_system_offer_ceiling"] == 1
    gas = result["above_160_offers"]["gas"]
    assert gas["offered_mwh"] == 1.25 and gas["dispatched_mwh"] == 1.
    r.simulated[0, 0] = 5.
    with pytest.raises(ValueError, match="areas differ"):
        tails(r)


def test_excess_fixed_imports_force_absorption_and_free_limits_are_enforced():
    r = replay()
    r.values["upper_mw"][0, 0] = 1.
    with pytest.raises(ValueError, match="transfers"):
        reconcile(r)
    r.links["fixed_trade"] = True
    r.values["lower_mw"][:] = r.values["upper_mw"][:] = 2.
    r.values["demand_mw"][0, 1] = 1.
    r.values["generation_mw"][0, 2:] = 0.
    r.values["unmodelled_absorption_mw"][0, 1] = 1.
    balance = r.comparison["results"]["joint"]["energy_balance"]
    balance.update(generation_mwh=1.25, demand_mwh=1., artificial_absorption_mwh=.25)
    r.summary.clear()
    second = reconcile(r)["by_area"]["DK2"]
    assert second["minimum_absorption_mwh"] == .25 and second["max_unexplained_absorption_mw"] == 0.


def test_great_belt_splits_and_weighted_error_breakdown():
    national, joint = replay(), replay()
    national.simulated[:] = 16.
    row = belt_frame(national, joint)
    assert row.joint.iloc[0] == -155. and row.observed.iloc[0] == -181.
    assert belt_errors(row)["at_upper"]["joint_mae"] == 26.
    national.actual[:] = 1.
    with pytest.raises(ValueError, match="Mismatched"):
        belt_frame(national, joint)
    data = pd.DataFrame(dict(joint=[10., -4., 0., 0.], observed=[0., -3., 1., 0.], national=0.,
                             joint_dk2=1., national_dk2=0., observed_dk2=3.,
                             lower_mw=-5., upper_mw=5., simulated_exchange_mw=[-5., 5., 0., -5.]))
    result = belt_errors(data)
    assert result["at_lower"]["quarters"] == 2 and result["at_lower"]["false_splits"] == 1
    assert result["all"]["joint_mae"] == 3. and result["all"]["national_mae"] == 1.
    assert sum(result[k]["excess_mae_contribution"] for k in ("at_lower", "interior", "at_upper")) == 2.
    data.loc[0, "joint"] = -10.
    with pytest.raises(ValueError, match="signed spread"):
        belt_errors(data)
