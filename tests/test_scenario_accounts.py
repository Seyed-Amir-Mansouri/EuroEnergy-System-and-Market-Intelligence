"""Exercise physical accounting and the calendar boundary with small artificial systems."""

import numpy as np
import pandas as pd
import pytest

from scripts.hydro_ledger import Accounting
from scripts.scenario_accounts import Annual, FIELDS, summary
from scripts.scenario_comparison import attribution, terminal


def case():
    market = dict(areas=["a", "b"], offers={"s": "a", "w": "b", "d": "b"}, corridors={"c": ["a", "b"]})
    storage = {"h": dict(area="a", kind="reservoir", charge_efficiency=.9, discharge_efficiency=.8,
                         energy_mwh=100., charge_mw=10., discharge_mw=10.)}
    meta = dict(market=market, technology={"s": "solar", "w": "wind", "d": "demand response"},
                profiles={"2030": {"offer_eur_per_mwh": {"s": 2., "w": 3., "d": 25.}}})
    book = Accounting(market, storage)
    block = {k: np.zeros((8, v)) for k, v in book.widths.items()}
    block["initial_mwh"] = np.array([4.])
    block["energy"][:, 0] = 4. + np.arange(1, 9)
    block["inflow_mw"][:] = 4.
    block["price"][:] = [-3., 25.]
    block["generation"][:] = [12., 3., 1.]
    block["available"][:] = [13., 3., 2.]
    block["exchange"][:] = 2.
    block["upper"][:] = 3.
    block["demand"][:] = [10., 6.]
    return book, meta, block


def test_midnight_preserves_stock_and_signed_balance():
    book, meta, q = case()
    clock = pd.date_range("2030-12-31T23:00Z", periods=8, freq="15min")
    before = Annual(clock[:4], meta, book)
    after = Annual(clock[4:], meta, book)
    before.append(q, 0, 4)
    after.append(q, 4, 8)
    np.testing.assert_array_equal(before.closing, after.opening)
    assert np.array_equal(after.opening, [8])
    assert np.array_equal(after.area["imports"][0], [-2, 2])
    assert np.array_equal(after.area["import_headroom"][0], [2, 1])
    totals = summary(after.area)
    assert totals["solar_capture_eur_mwh"] == -3 and totals["wind_capture_eur_mwh"] == 25
    assert totals["wind_unused_mwh"] == 0 and totals["solar_unused_mwh"] == 1
    assert totals["response_mwh"] == 1 and totals["generation_mwh"] == 15
    assert totals["imports_mwh"] == 0 and totals["max_balance_mw"] == 0


def test_absent_generation_is_not_free_power():
    data = {field: np.zeros((2, 2)) for field in FIELDS}
    assert summary(data)["wind_capture_eur_mwh"] is None
    data["demand"][0, 0] = 1.
    with pytest.raises(ValueError, match="balance"):
        summary(data)
    data["unserved"][0, 0] = 1.
    assert summary(data)["shortage_hours"] == .25


def test_displacement_and_change_in_charging():
    clock = pd.date_range("2030-01-01", periods=4, freq="15min", tz="UTC")
    fields = {k: np.zeros((4, 2)) for k in FIELDS}
    fields.update(utc_seconds=clock.asi8//10**9, areas=np.array(["a", "b"]))
    new = {k: v.copy() for k, v in fields.items()}
    fields["unserved"][0, 1] = 1.
    new["unserved"][0, 0] = 2.
    new["imports"][0] = [-1., 1.]
    new["charge"][0, 0] = 1.
    trace, seasons, worst = attribution(fields, new, ["a", "b"], clock)
    assert worst == 0 and trace.worse_mwh.sum() == .5 and trace.better_mwh.sum() == -.25
    assert trace.worse_charge_mwh.sum() == .25
    assert seasons.change_mwh.sum() == .25
    new["charge"][0, 0] = 0.
    with pytest.raises(ValueError, match="paired net"):
        attribution(fields, new, ["a", "b"], clock)
    new["demand"][0, 0] = 1.
    with pytest.raises(ValueError, match="demand"):
        attribution(fields, new, ["a", "b"], clock)


def test_stock_loss_does_not_net_against_gains_elsewhere():
    old = pd.DataFrame(dict(closing_mwh=[20., 15.], discharge_efficiency=[.8, .9]))
    new = old.assign(closing_mwh=[10., 30.])
    result = terminal(old, new)
    assert result.difference_mwh.sum() == 5
    assert result.deliverable_depletion_mwh.sum() == 8
    with pytest.raises(ValueError):
        terminal(old, new.iloc[::-1])
