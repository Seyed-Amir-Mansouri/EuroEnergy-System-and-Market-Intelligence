"""G04 ledger tests with no private inputs."""

from io import BytesIO
from zipfile import ZipFile

import numpy as np
import pytest

from scripts.hydro_ledger import Accounting, supply_gaps
from scripts.hydro_reference import calendar, committed, evidence


def example():
    model = Accounting({"areas": ["A", "B"], "offers": {"local": "A"}, "corridors": {"B-A": ["B", "A"]}},
                       {"pond": dict(area="A", kind="reservoir", charge_efficiency=.8,
                                     discharge_efficiency=.5, energy_mwh=100., charge_mw=10., discharge_mw=20.)})
    q = {field: np.zeros((2, width)) for field, width in model.widths.items()}
    q["maximum_energy_mwh"][:] = 100
    q["initial_mwh"] = np.array([50.])
    q["charge_limit_mw"][:] = 10
    q["discharge_limit_mw"][:] = 20
    q["charge"][0] = 5
    q["discharge"][1] = 10
    q["inflow_mw"][:] = 4
    q["spill"][0] = 2
    q["energy"][:, 0] = [50, 46]
    q["generation"][:] = q["available"][:] = 10
    q["exchange"][:] = q["lower"][:] = -5
    q["upper"][:] = 2
    q["unserved"][1, 1] = 4
    q["demand"][:] = [[0, 5], [15, 9]]
    return model, q


def test_efficiency_spill_reverse_import_and_signed_balance():
    model, q = example()
    water, area, errors = model.account(q)
    assert max(errors.values()) < 1e-10
    assert water["stored_charge_mwh"][0] == 1
    assert water["release_mwh"][0] == 5
    assert water["spill_mwh"][0] == 2
    assert area["imports_mwh"].tolist() == [-2.5, 2.5]
    assert area["shortage_hours"].tolist() == [0, .25]
    assert area["unmet_at_import_ceiling_mwh"].tolist() == [0, 1]
    assert area["power_gap_mwh"].tolist() == [0, 1]
    with pytest.raises(ValueError, match="opening stock"):
        model.account(q, np.array([49.99]))


@pytest.mark.parametrize("field,reason", [
    ("spill", "water balance"), ("initial_mwh", "opening stock"), ("demand", "nodal power"),
    ("generation", "nodal power"), ("exchange", "nodal power"), ("minimum_energy_mwh", "energy limits"),
    ("available", "market limits"), ("discharge_limit_mw", "storage limits"), ("lower", "market limits")])
def test_broken_physics(field, reason):
    model, q = example()
    if field == "minimum_energy_mwh":
        q[field][1] = 60
    elif field in {"discharge_limit_mw", "available"}:
        q[field][:] = 0
    else:
        q[field][0] += 1
    with pytest.raises(ValueError, match=reason):
        model.account(q)


def test_no_free_balance_or_missing_reading():
    model, q = example()
    q["unmodelled_generation_mw"][:] = q["unmodelled_absorption_mw"][:] = 1
    with pytest.raises(ValueError, match="artificial"):
        model.account(q)
    q["demand"][0, 0] = np.nan
    with pytest.raises(ValueError, match="Non-finite"):
        model.account(q)


def test_bounds_are_nested_without_double_counting():
    rows = supply_gaps(*(np.array([v], dtype=float) for v in (20, 50, 24, 21, 17, 12)))
    assert {k: v.item() for k, v in rows.items()} == dict(power_gap=5., inherited_stock_gap=4.,
                                                          minimum_stock_gap=5., unresolved=6.)
    with pytest.raises(ValueError, match="nested"):
        supply_gaps(*(np.array([v], dtype=float) for v in (20, 50, 24, 21, 22, 12)))


def test_ignore_forecast_tail_and_reject_wrong_day():
    buf, container = BytesIO(), BytesIO()
    np.savez(buf, energy=np.arange(192).reshape(-1, 1), initial_mwh=np.zeros(1))
    with ZipFile(container, "w") as archive:
        archive.writestr("windows/1.npz", buf.getvalue())
    with ZipFile(container) as archive:
        assert committed(archive, 1, {"energy": 1}, 192)["energy"][-1, 0] == 95
        with pytest.raises(ValueError, match="lookahead"):
            committed(archive, 1, {"energy": 1}, 96)
    plan, _, _, _ = evidence()
    with pytest.raises(ValueError, match="day count"):
        calendar([], plan)
    with pytest.raises(ValueError, match="sequence"):
        calendar([(plan["start_utc"], "96", "1")]*plan["windows"], plan)
