"""Synthetic tests for G04 planning guidance generation."""

from hashlib import sha256

import numpy as np
import pandas as pd
import pytest

from euroenergy.chronological import ChronologicalMarket
from euroenergy.routing_inventory import verified
from euroenergy.scenario_run import _scenario_market, _stores
from scripts.hydro_guidance import PLAN, SHA, limited_capacity, match_2050, policy, raw_receipt, solve
from scripts.hydro_reference import PIN


def test_archived_receipt_keeps_original_byte_digest(tmp_path):
    path = tmp_path/"receipt.json"
    original = b'{"value": 2}\r\n'
    path.write_bytes(original)
    key = sha256(original).hexdigest()
    assert raw_receipt(path, key) == {"value": 2}
    path.write_bytes(original.replace(b"\r\n", b"\n"))
    with pytest.raises(ValueError, match="receipt"):
        raw_receipt(path, key)


def test_daily_coverage_and_fractional_response():
    plan = verified(PLAN, SHA)
    assert plan["reference_plan_sha256"] == PIN
    assert len(plan["years_by_profile"]) == 6 and len(plan["reservoirs"]) == 7
    assert limited_capacity(np.array([1., 10., 4.]), .375)*96 == 12
    assert limited_capacity(np.full(92, 24.), 24) == 23
    with pytest.raises(ValueError):
        limited_capacity(np.ones(97), 24)


@pytest.mark.parametrize("days,partial", [(365, False), (366, False), (365, True)])
def test_end_of_day_stock_and_next_day_cost(days, partial):
    dual = np.zeros(days)
    dual[1], dual[2] = 100., 10.
    values, levels = policy(np.arange(1, days+1), dual, 30, partial)
    assert values[0] == 100 and values[1] == values[-1] == 30
    assert np.count_nonzero(levels) == days
    assert levels[95] == 1 and levels[-5 if partial else -1] == days
    assert not levels.reshape(-1, 4)[:, :-1].any()
    if partial:
        assert not levels[-4:].any()


def test_daily_model_does_not_spend_end_stock():
    data = {"market": {"areas": ["A"], "offers": {"peaker": "A"}, "corridors": {},
                       "available_at_utc": "2025-01-01T00:00Z"}, "technology": {"peaker": "gas"}}
    storage = {"lake": dict(area="A", kind="reservoir", charge_mw=0, discharge_mw=5, energy_mwh=100,
                            initial_mwh=60, charge_efficiency=1, discharge_efficiency=1, retained_value_eur_per_mwh=30)}
    optimizer = ChronologicalMarket(_scenario_market(data, pd.Timestamp("2026-12-03T23:00Z")), _stores(storage))
    empty = np.zeros((2, 0))
    one = np.ones((2, 1))
    inputs = dict(demand=2*one, available=one, offer_price=100*one, lower=empty, upper=empty,
                  charge_limit_mw=0*one, discharge_limit_mw=5*one, inflow_mw=0*one,
                  maximum_energy_mwh=100*one, minimum_energy_mwh=0*one, base_energy=36*one)
    energy, _, report = solve(optimizer, inputs, np.array([60.]), [0])
    assert energy[-1, 0] == pytest.approx(36)
    assert report["daily_screen_unserved_mwh"] == pytest.approx(24)
    inputs["base_energy"][-1] = 101
    with pytest.raises(ValueError, match="bounds"):
        solve(optimizer, inputs, np.array([60.]), [0])


def test_prior_evidence_disagreement_rejected():
    record = dict(reservoirs={"lake": {"opening_mwh": 34}}, daily_screen_unserved_mwh=0)
    match_2050(record, record)
    with pytest.raises(ValueError, match="Disagreement"):
        match_2050(record, dict(record, reservoirs={"lake": {"opening_mwh": 35}}))
