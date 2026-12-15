import pandas as pd
import pytest

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.physical_registry import END, START, demand_coverage, france, geography, germany, screen
from euroenergy.nordic_archive import CLOCK


def candidate():
    return dict(zone="FR", bidding_zone_eic=BIDDING_ZONE_EIC["FR"], planning_area="FR00",
                mw_basis="installed", capacity_mw=90., site_id="S", site_name="Site", asset_id="A", asset_eic="A",
                site_evidence="registry_linked", bus_evidence="geographic_candidate", candidate_bus="low",
                voltage_evidence="at_site_maximum", march_status="inferred_between_snapshots",
                forecast_eligible=False, confirmed_injection_bus=None, network_boundary_bus=None,
                high_voltage_bus=None, operator_export_kv=None)


def test_same_asset_in_two_vintages_is_counted_once_only_on_consistent_evidence():
    frame = pd.DataFrame([dict(candidate(), inventory_vintage=d) for d in ("2025-12-31", "2026-09-30")])
    assert france(frame).capacity_mw.sum() == 90.
    with pytest.raises(ValueError):
        france(frame.iloc[:1])
    for key in ["candidate_bus", "site_id", "capacity_mw", "march_status", "inventory_vintage"]:
        with pytest.raises(ValueError):
            france(frame.assign(**{key: [frame[key].iloc[0], None]}))


def test_candidate_never_becomes_a_confirmed_connection_or_valid_outside_its_study():
    rows = pd.DataFrame([dict(candidate(), cohort="FR_DIRECT")])
    buses = pd.DataFrame({"area": ["FR", "CH"], "voltage": [225., 380.]}, index=["low", "other"])
    plan = {"FR": "FR00"}
    result = geography(rows, buses, plan, START, END)
    assert result.candidate_kv.iloc[0] == 225. and not result.dispatch_eligible.any()
    with pytest.raises(ValueError):
        geography(rows, buses, plan, START, END+pd.Timedelta(days=1))
    for changes in ({"candidate_bus": "other"}, {"planning_area": "CH00"}, {"network_boundary_bus": "other"},
                    {"operator_export_kv": 400.}, {"confirmed_injection_bus": "low"}, {"forecast_eligible": True}):
        with pytest.raises(ValueError):
            geography(rows.assign(**changes), buses, plan, START, END)


def test_german_connection_multiplicity_does_not_duplicate_megawatts():
    units = pd.DataFrame([dict(candidate(), registry_point_count=2)])
    points = pd.DataFrame({"mastr_id": ["A", "A"], "connection_point_id": ["a", "b"],
                           "same_id_in_retrospective_register": True, "control_area": "A1"})
    assert germany(units, points).capacity_mw.sum() == 90.
    for changes in ({"connection_point_id": "a"}, {"control_area": ["A1", "A2"]}):
        with pytest.raises(ValueError):
            germany(units, points.assign(**changes))


def test_parallel_lines_and_transformer_endpoints_enter_capacity_bound_once():
    rows = pd.DataFrame([dict(candidate(), cohort="FR_DIRECT", candidate_kv=225., asset_id=key) for key in ("A", "B")])
    branches = pd.DataFrame({"bus0": ["low", "exit", "low"], "bus1": ["exit", "low", "high"],
                             "kind": ["lines", "lines", "transformers"], "rating_mw": [40., 60., 100.]})
    result = screen(rows, branches).iloc[0]
    assert result.assets == 2 and result.candidate_mw == 180.
    assert result.other_excess_mw == 80. and result.all_excess_mw == 0.
    with pytest.raises(ValueError):
        screen(rows, branches.assign(rating_mw=-1.))
    with pytest.raises(ValueError):
        screen(rows.assign(candidate_bus="missing"), branches)


def test_demand_energy_must_match_served_market_volume():
    sites = pd.DataFrame([{"bus_id": "A", "zone": "NO1", "bidding_zone_eic": BIDDING_ZONE_EIC["NO1"],
                           "planning_area": "NOS1", "applied_proxy_mwh": 120., "municipal_proxy_mwh": 123.}])
    buses = pd.DataFrame({"area": ["NO1"]}, index=["A"])
    market = pd.DataFrame({"utc_start": CLOCK, "area": "NO1", "demand_mw": 3., "unserved_mw": 2.})
    plan = {"NO1": "NOS1"}
    expected = {"NO1": {"served_mwh": 168., "applied_proxy_mwh": 120., "fallback_mwh": 48.,
                         "sites": 1, "excess_proxy_mwh": 3.}}
    assert demand_coverage(sites, buses, market, plan, expected)["NO1"]["applied_share"] == 120/168
    with pytest.raises(ValueError):
        demand_coverage(sites, buses, market.assign(unserved_mw=0.), plan, expected)
    with pytest.raises(ValueError):
        demand_coverage(sites, buses, market.iloc[:-1], plan, expected)
