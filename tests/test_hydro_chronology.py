"""Check independent full-run aggregation against a small physical ledger."""

from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.hydro_chronology import linked_report
from scripts.hydro_decision import reconcile


def example():
    book = SimpleNamespace(areas=["A", "B"], names=["store"], discharge_efficiency=np.array([.8]))
    water = dict(opening_mwh=np.array([[8.], [6.]]), closing_mwh=np.array([[6.], [3.]]),
                 natural_inflow_mwh=np.zeros((2, 1)))
    fields = {"demand_mwh": [[4., 8.], [5., 7.]], "unmet_mwh": [[1., 0.], [0., 2.]],
              "shortage_hours": [[1., 0.], [0., 2.]], "peak_unserved_mw": [[1., 0.], [0., 1.]],
              "lower_unmet_mwh": [[-2., 0.], [0., 0.]], "higher_unmet_mwh": [[0., 0.], [0., 1.]]}
    for direction in ("lower", "higher"):
        for field in ("release", "pumping", "generation", "imports"):
            fields[f"{direction}_{field}_mwh"] = np.zeros((2, 2))
    fields["lower_release_mwh"][0, 0] = -2.
    fields["higher_imports_mwh"][1, 1] = 1.
    fields["unresolved_mwh"] = fields["unmet_mwh"]
    for field in ("power_gap_mwh", "inherited_stock_gap_mwh", "minimum_stock_gap_mwh"):
        fields[field] = np.zeros((2, 2))
    base = dict(unserved_mwh=4., system_hours=2., areas={
        "A": dict(unmet_mwh=3., demand_mwh=9.), "B": dict(unmet_mwh=1., demand_mwh=15.)},
        storage={"store": dict(opening_mwh=8., closing_mwh=5., natural_inflow_mwh=0.)},
        annual={"2040": dict(days=2, system_hours=2., unmet_mwh=4.)},
        seasonal={"JJA": dict(days=2, system_hours=2., unmet_mwh=4.)})
    return book, water, {k: np.asarray(v) for k, v in fields.items()}, np.array([1., 2.]), [
        datetime(2040, 7, 1), datetime(2040, 7, 2)], base


def test_reconcile_gross_displacement_terminal_stock_and_system_duration():
    data = example()
    report = linked_report(*data)
    report.update(quarters=192, roundoff=dict(challenge_max_mwh=0.))
    summary = dict(market_unserved_mwh=3., end_storage_mwh={"store": 3.}, max_storage_bound_roundoff_mwh=0.)
    results = reconcile(report, data[-1], summary, summary, data[0], dict(quarters=192))
    assert results["areas_worse"] == results["areas_better"] == 1
    assert results["terminal_depletion_mwh"] == 1.6
    assert results["gross_higher_mwh"] == 1 and results["gross_lower_mwh"] == 2
    assert results["system_hours_change"] == 1
    assert results["period_differences"]["seasonal"]["JJA"]["saved_mwh"] == 1
    report["areas"]["B"]["demand_mwh"] -= 1.
    with pytest.raises(ValueError, match="demand"):
        reconcile(report, data[-1], summary, summary, data[0], dict(quarters=192))


def test_equal_total_cannot_hide_a_missing_regional_explanation():
    data = example()
    data[2]["higher_imports_mwh"][1, 1] = 0.
    with pytest.raises(ValueError, match="physical explanation"):
        linked_report(*data)
