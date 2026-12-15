import numpy as np
import pandas as pd
import pytest

from euroenergy.assignment_evidence import _demand, _german_links, _summarize
from euroenergy.bidding_zones import bidding_zone_eic


def test_connections_keep_edges_separate_from_capacity_and_bus_candidates():
    units = pd.DataFrame({"mastr_id": ["unit"], "unique_unit_eic": ["eic"], "net_capacity_mw": [50],
                          "candidate_bus_ids": ["nearby"]})
    links = pd.DataFrame({"mastr_id": ["unit"] * 2, "technical_location_id": ["location"] * 2,
                          "connection_point_id": ["first", "second"], "planned": [False, False]})
    april = links.drop(columns="planned")
    named = pd.DataFrame({"mastr_id": ["unit"], "unit_eic": ["eic"], "registered_net_capacity_mw": [50],
                          "connection_point_id": ["first"], "grid_connection_bus": ["boundary"],
                          "geographic_candidate_bus": ["nearby"]})
    edges, stations = _german_links(units, links, april.iloc[::-1], named)
    assert len(edges) == 2 and stations.loc["unit", "grid_connection_bus"] == "boundary"
    with pytest.raises(ValueError, match="relationship"):
        _german_links(units, pd.concat([links, links]), april, named)
    with pytest.raises(ValueError, match="vintages"):
        _german_links(units, links, april.iloc[:1], named)
    with pytest.raises(ValueError, match="vintages"):
        _german_links(units, links.assign(planned=True), april, named)
    with pytest.raises(ValueError, match="boundary"):
        _german_links(units, links, april, named.assign(connection_point_id="unknown"))


def test_cohorts_keep_distinct_denominators_and_unassessed_points():
    rows = pd.DataFrame({
        "cohort": ["first", "second"], "asset_id": ["a", "a"], "zone": ["FR", "FR"],
        "bidding_zone_eic": [bidding_zone_eic("FR")] * 2, "planning_area": ["FR00"] * 2,
        "capacity_mw": [100, 120], "mw_basis": ["installed", "installed"],
        "site_evidence": ["registry_linked", "unresolved"], "bus_evidence": ["unresolved"] * 2,
        "registry_point_count": pd.array([2, None], dtype="Int64"), "network_boundary_bus": ["boundary", None],
        "confirmed_injection_bus": [None] * 2,
    })
    report = _summarize(rows)
    assert report["first"]["total"] == report["first"]["with_multiple_points"] == {"records": 1, "mw": 100}
    assert report["first"]["with_network_boundary"]["records"] == 1
    assert "with_registry_points" not in report["second"]
    assert report["second"]["total"]["mw"] == 120
    for changes in ({"cohort": "first"}, {"confirmed_injection_bus": "boundary"},
                    {"capacity_mw": np.inf}, {"bidding_zone_eic": bidding_zone_eic("NO1")}):
        with pytest.raises(ValueError, match="asset key"):
            _summarize(rows.assign(**changes))


def test_hourly_proxy_reconciliation_caps_by_zone_and_quarter():
    timeline = pd.date_range("2026-03-29T00:00Z", periods=8, freq="15min")
    sites = pd.DataFrame({"area": ["NO1", "NO1", "NO2"], "planning_node": ["NOS1", "NOS1", "NOS2"]},
                         index=["a", "b", "c"])
    hourly = pd.DataFrame([[2., 6., 0.], [1., 3., 2.]], columns=sites.index, index=timeline[::4])
    market = pd.DataFrame({
        "utc_start": list(timeline) * 2, "area": ["NO1"] * 8 + ["NO2"] * 8,
        "demand_mw": [5, 8, 8, 8, 4, 4, 4, 4] + [10] * 8,
        "unserved_mw": [1] + [0] * 15,
    })
    zones, detail = _demand(sites, hourly, market, timeline)
    assert zones["NO1"] == {"sites": 2, "served_mwh": 11, "applied_proxy_mwh": 11,
                            "excess_proxy_mwh": 1, "fallback_mwh": 0, "quarters_capped": 1}
    assert zones["NO2"]["fallback_mwh"] == 18
    assert detail.applied_proxy_mwh.tolist() == pytest.approx([2.75, 8.25, 2.0])
    assert detail.municipal_proxy_mwh.sum() == pytest.approx(14.)
    with pytest.raises(ValueError, match="served demand"):
        _demand(sites, hourly, market.iloc[1:], timeline)
    with pytest.raises(ValueError, match="hourly profile"):
        _demand(sites, hourly.iloc[::-1], market, timeline)
    with pytest.raises(ValueError, match="served demand"):
        _demand(sites, hourly, market.assign(unserved_mw=11), timeline)
