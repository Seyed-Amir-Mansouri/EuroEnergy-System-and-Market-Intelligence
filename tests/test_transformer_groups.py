import pandas as pd
import pytest

from euroenergy.physical_registry import screen
from euroenergy.transformer_groups import export_bounds, groups, joint_stats


def fixture():
    # A and B have one internal transformer and an internal line. C and D are external.
    edges = pd.DataFrame(dict(bus0=["B", "A", "A", "A", "B"], bus1=["A", "B", "C", "C", "D"],
                              kind=["transformers", "lines", "lines", "lines", "lines"],
                              rating_mw=[1000., 1000., 10., 15., 35.]))
    assets = pd.DataFrame(dict(candidate_bus=["A", "B"], cohort=["IT_A95"]*2, zone=["IT-North"]*2,
                               candidate_kv=[220, 380], mw_basis=["A95_unit"]*2, asset_id=["u", "v"],
                               capacity_mw=[40., 50.]))
    return assets, edges


def bounds(pressure, edges):
    return export_bounds(pressure, edges, pd.Series(1, index=edges[edges.kind == "lines"].index))


def test_group_counts_each_parallel_exit_once_and_excludes_all_internal_edges():
    assets, edges = fixture()
    assert groups(edges) == groups(edges.iloc[::-1])
    pressure = screen(assets, edges)
    assert pressure.all_excess_mw.sum() == 0
    data = bounds(pressure, edges)
    assert len(data) == 1
    row = data.iloc[0]
    assert row.outgoing_edges == 3 and row.outgoing_mw == 60
    assert row.group_excess_mw == row.additional_mw == 30
    assert row.largest_edge_mw == 35 and row.without_largest_excess_mw == 65
    assert joint_stats(data)["joint_lower_bound_mw"] == 30


def test_internal_redistribution_does_not_double_count_bus_and_group_shortfalls():
    assets, edges = fixture()
    edges.loc[:1, "rating_mw"] = 1.
    data = bounds(screen(assets, edges), edges)
    row = data.iloc[0]
    assert row.individual_excess_mw == 26 and row.additional_mw == 4
    assert row.joint_lower_bound_mw == 30
    assets.loc[0, "capacity_mw"] = 5.
    row = bounds(screen(assets, edges), edges).iloc[0]
    assert row.group_excess_mw == 0 and row.joint_lower_bound_mw == 13


def test_no_exits_or_mixed_cohorts():
    assets, edges = fixture()
    internal = edges.iloc[:2]
    data = bounds(screen(assets, internal), internal)
    assert data.group_excess_mw.sum() == 90
    assets.loc[0, "cohort"] = "other"
    with pytest.raises(ValueError, match="mixed"):
        bounds(screen(assets, edges), edges)


def test_transitive_transformer_group_has_a_stable_id():
    _, edges = fixture()
    edges.loc[[2, 4], "kind"] = "transformers"
    assert groups(edges) == groups(edges.iloc[::-1]) == dict.fromkeys("ABCD", "A")


def test_circuit_sensitivity_preserves_other_circuits_and_rejects_bad_counts():
    assets, edges = fixture()
    assets["capacity_mw"] = 20.
    circuits = pd.Series([1, 1, 1, 2], index=[1, 2, 3, 4])
    row = export_bounds(screen(assets, edges), edges, circuits).iloc[0]
    assert row.without_largest_excess_mw == 15
    assert row.largest_ac_circuit_mw == 17.5 and row.without_circuit_excess_mw == 0
    circuits.iloc[0] = 0
    with pytest.raises(ValueError, match="circuit"):
        export_bounds(screen(assets, edges), edges, circuits)
