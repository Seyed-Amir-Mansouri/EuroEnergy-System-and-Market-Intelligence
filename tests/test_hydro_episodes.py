"""Synthetic tests for the G04 matched planning study."""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from scipy.sparse import eye

from scripts.hydro_comparison import attribute, select
from scripts.hydro_dispatch import ROLES, carried, guidance, previous_usage
from scripts.hydro_episodes import audit_response, destination, horizon
from scripts.hydro_transport import transport_gap


def gap(margin, routes, low, high):
    return transport_gap(np.array(margin), np.asarray(routes).T, np.array(low), np.array(high))


def test_simultaneous_imports_share_one_bottleneck():
    assert gap([12, 0, -5, -5], [(0, 1), (1, 2), (1, 3)], [0]*3, [6, 8, 8]) == (0, 4)
    assert gap([7, -5, -5], [(0, 1), (0, 2)], [0]*2, [9, 9]) == (3, 3)


def test_reverse_fixed_and_rounded_transport():
    assert gap([-9, 12], [(0, 1)], [-5], [-2]) == (0, 4)
    assert gap([-9, 12], [(0, 1)], [2], [2]) == (0, 11)
    assert gap([4.0002, -4.0008], [(0, 1)], [0], [3.9991]) == (0, 0)
    with pytest.raises(ValueError, match="transfer"):
        gap([4, -4], [(0, 1)], [2], [1])


def test_handoff_does_not_replace_energy():
    assert carried(np.array([-1e-10, 4., 5.+1e-9]), np.full(3, 5.)).tolist() == [0., 4., 5.]
    with pytest.raises(ValueError, match="roundoff"):
        carried(np.array([5.01]), np.array([5.]))


def test_response_budget_crosses_commit_boundary_then_resets():
    gen = np.zeros((96, 1))
    q = dict(generation=gen, available=np.ones_like(gen))
    gen[:8] = 1.
    gen[8:12] = .5
    used = previous_usage(q, {0: 2.})
    assert used == {0: 1.5}
    times = pd.date_range("2030-03-28T23:00Z", periods=192, freq="15min")
    inputs = times, np.full(len(times), "p"), None, {"p": {0: 2.}}
    with pytest.raises(ValueError, match="response"):
        audit_response(inputs, q, used)
    gen[:4] = .5
    audit_response(inputs, q, used)


def test_policy_handles_midnight_leap_and_protected_stores():
    model = SimpleNamespace(stores=pd.DataFrame(index=["r", "b"]), storage_count=2,
                            retained_value=np.array([30., 5.]))
    times = pd.date_range("2040-02-29T23:00Z", periods=8, freq="15min")
    labels = np.repeat(["a", "b"], 4)
    targets = np.zeros(365*96)
    targets[59*96-1] = 100.
    profiles = {key: {"r": (np.arange(365)+offset, targets)} for key, offset in [("a", 30), ("b", 50)]}
    rates, stock = guidance(model, "water_value", times, labels, profiles)
    assert stock is None and rates.tolist() == [109., 5.]
    value, (levels, penalty) = guidance(model, "soft_stock", times, labels, profiles)
    assert value is None and penalty.tolist() == [30., 0.]
    assert levels.sum() == levels[3, 0] == 100.
    assert guidance(model, "control", times, labels, profiles) == (None, None)
    with pytest.raises(ValueError):
        guidance(model, "other", times, labels, profiles)


def test_exclude_misaligned_or_uncovered_windows_and_unsafe_paths():
    review = dict(start="2030-01-01T23:00Z", end_exclusive="2030-01-17T23:00Z")
    assert horizon(dict(first="2030-01-02T23:00Z"), review)[1] == 2
    for start in ("2030-01-01T23:00Z", "2030-01-02T23:15Z", "2030-01-03T23:00Z", "2030-01-02T23:00"):
        with pytest.raises(ValueError):
            horizon(dict(first=start), review)
    with pytest.raises(ValueError):
        destination("../other")


def test_changes_reconcile_both_directions():
    book = SimpleNamespace(offers=eye(1), sites=eye(1), incidence=eye(1))
    old = {key: np.full((2, 1), 10.) for key in ("unserved", "generation", "exchange", "discharge", "charge")}
    new = {key: v.copy() for key, v in old.items()}
    new["unserved"][:, 0] += [4, -4]
    for key in ("generation", "exchange", "discharge"):
        new[key][:, 0] += [-1, 1]
    new["charge"][:, 0] += [1, -1]
    rows, residual = attribute(book, old, new)
    assert residual == 0 and rows["lower_unmet_mwh"][0] == -1.
    assert rows["higher_pumping_mwh"][0] == .25 and rows["lower_imports_mwh"][0] == -.25
    new["unserved"][0, 0] += .1
    with pytest.raises(ValueError, match="physical"):
        attribute(book, old, new)


def test_selection_counts_terminal_draw_and_requires_every_case():
    def row():
        return dict(quarters=1344, errors=dict(balance=1e-7), unserved_mwh=100., system_hours=2.,
                    area_hours=4., gross_increase_mwh=0., gross_decrease_mwh=0., terminal_draw_mwh=0.,
                    adjusted_mwh=100., first_week=dict(unserved_mwh=70.), second_week=dict(unserved_mwh=30.))

    cases = {i: {r: row() for r in ROLES} for i in range(6)}
    assert select(cases, range(6))["challenger"] == "water_value"
    cases[0]["water_value"].update(terminal_draw_mwh=21., unserved_mwh=80., adjusted_mwh=101.)
    assert select(cases, range(6))["challenger"] == "soft_stock"
    cases[0]["control"]["errors"]["balance"] = .1
    with pytest.raises(ValueError):
        select(cases, range(6))
    del cases[0]
    with pytest.raises(ValueError):
        select(cases, range(6))
