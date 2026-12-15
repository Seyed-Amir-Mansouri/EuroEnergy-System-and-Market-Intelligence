"""Test dated register selection, source isolation and spatial candidate quality."""

from copy import deepcopy
import json
from pathlib import Path
from xml.etree import ElementTree

import pandas as pd
import pytest

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.zone_configuration import (
    CONTROLS, END, RECEIPT, START, TERMS, ZONES, check_distinct, decode, planning_codes,
    resolve, source, stable_period, summarize, values,
)
from euroenergy.zone_configuration_sites import candidates
from euroenergy.zone_configuration_sources import queries


def sample():
    return ElementTree.fromstring(f"""
    <TimeSeries>
        <implementation_DateAndOrTime.date>2025-01-01</implementation_DateAndOrTime.date>
        <businessType>B11</businessType>
        <biddingZone_Domain.mRID codingScheme="A01">{BIDDING_ZONE_EIC["NO1"]}</biddingZone_Domain.mRID>
        <RegisteredResource><mRID codingScheme="A01">50WP000000000001</mRID>
          <name>Station 1</name><location.name>Place</location.name></RegisteredResource>
        <ControlArea_Domain><mRID codingScheme="A01">{CONTROLS["NO"]}</mRID></ControlArea_Domain>
        <Provider_MarketParticipant><mRID codingScheme="A01">10X0000000000001</mRID></Provider_MarketParticipant>
        <MktPSRType><psrType>B12</psrType>
          <production_PowerSystemResources.highVoltageLimit unit="KVT">300</production_PowerSystemResources.highVoltageLimit>
          <nominalIP_PowerSystemResources.nominalP unit="MAW">150</nominalIP_PowerSystemResources.nominalP>
          <GeneratingUnit_PowerSystemResources>
            <mRID codingScheme="A01">50WG000000000001</mRID><name>Machine</name>
            <nominalP unit="MAW">150</nominalP><generatingUnit_PSRType.psrType>B12</generatingUnit_PSRType.psrType>
          </GeneratingUnit_PowerSystemResources>
        </MktPSRType>
    </TimeSeries>""")


def test_separate_production_and_generating_units_for_all_18_zones():
    items = list(queries())
    assert len(items) == len({row[2] for row in items}) == 54
    assert {row[0] for row in items} == set(planning_codes()) == set(ZONES)
    assert all(p["biddingZone_Domain"] == BIDDING_ZONE_EIC[z] and p["implementation_DateAndOrTime"] == d
               for z, d, _, p in items)
    tree = sample()
    parent = tree.find("MktPSRType")
    unit = parent.find("GeneratingUnit_PowerSystemResources")
    extra = deepcopy(unit)
    parent.append(extra)
    row = decode(tree, "NO1")
    assert len(row["units"]) == row["duplicate_unit_rows"] == 1
    assert values([row])["reconciled_mw"] == 150
    extra.find("nominalP").text = "90"
    with pytest.raises(ValueError, match="Conflicting"):
        decode(tree, "NO1")
    parent.remove(extra)
    parent.remove(unit)
    counts = values([decode(tree, "NO1")])
    assert counts["without_units_mw"] == 150. and counts["units"] == 0


def test_impossible_unit_capacity_retains_raw_value_but_is_never_allocated():
    row = decode(sample(), "NO1")
    machine, = row["units"].values()
    machine["capacity_mw"] = 13068005.
    counts = values([row])
    assert counts["raw_unit_mw_unchecked"] == 13068005.
    assert counts["reconciled_mw"] == counts["reconciled_units"] == 0
    assert counts["exclusion_reasons"] == {"parent_unit_mismatch": 1}
    machine.update(capacity_mw=150., technology="B04")
    assert values([row])["exclusion_reasons"] == {"different_technology": 1}


@pytest.mark.parametrize("key,value", [
    ("ControlArea_Domain/mRID", CONTROLS["DK"]), ("biddingZone_Domain.mRID", BIDDING_ZONE_EIC["NO2"]),
    ("MktPSRType/nominalIP_PowerSystemResources.nominalP", "nan"),
    ("MktPSRType/GeneratingUnit_PowerSystemResources/nominalP", "-2"),
])
def test_bad_area_or_mw_cannot_enter_register(key, value):
    tree = sample()
    tree.find(key).text = value
    with pytest.raises(ValueError):
        decode(tree, "NO1")
    tree = sample()
    tree.find("MktPSRType/GeneratingUnit_PowerSystemResources/nominalP").set("unit", "KWT")
    with pytest.raises(ValueError, match="quantity"):
        decode(tree, "NO1")


def test_future_or_ambiguous_capacity_never_backfills_march():
    current = decode(sample(), "NO1")
    key = current["resource_eic"]
    modified = {**current, "effective_date": "2026-03-27", "capacity_mw": 155}
    future = {**current, "effective_date": "2026-11-01", "capacity_mw": 155000}
    versions = [future, current, modified]
    opening, closing = (resolve(versions, day) for day in (START, END))
    assert opening[key] == current and closing[key] == modified
    assert resolve([future], START) == {}
    stable, checks = stable_period(opening, closing, versions)
    assert not stable and checks["changed_in_interval"] == [key] and not checks["end_projection_disagreements"]
    assert stable_period(opening, opening, [current, future])[0] == opening
    assert not stable_period(opening, closing, [current, future])[0]
    with pytest.raises(ValueError, match="Duplicate resource"):
        resolve([modified, current, current], START)
    with pytest.raises(ValueError, match="Ambiguous resource"):
        check_distinct({"NO1": opening, "NO2": opening})
    with pytest.raises(ValueError, match="Ambiguous unit"):
        check_distinct({"NO1": opening, "NO2": {"other": current}})


def test_bidding_zone_conflict_or_ambiguous_name_blocks_plant_candidate():
    row = decode(sample(), "NO1")
    stable = {"NO1": {row["resource_eic"]: row}}
    station = dict(plant_name="STATION  1", plant_id=4, zone="NO1", bidding_zone_eic=row["zone_eic"],
                   capacity_mw=151., model_voltage_kv=300., bus_id="site", station_link="registry_linked",
                   bus_basis="geographic_candidate", planning_node="NOS1", bus_operator_confirmed=False)
    def link(*plants):
        return candidates(stable, pd.DataFrame(plants), {"NO1": "NOS1"})[0]

    assert link(station)["matching_voltage"] and not link(station)["same_capacity"]
    assert not link(station)["bus_operator_confirmed"]
    assert link({**station, "zone": "NO5"})["identity"] == "zone_conflict"
    assert link(station, station)["identity"] == "ambiguous_name"
    assert link({**station, "plant_name": "Station 2"})["identity"] == "unmatched_name"
    with pytest.raises(ValueError, match="geography"):
        link({**station, "planning_node": "NOS3"})


def test_snapshot_is_never_an_interval_or_forecast_input():
    counts = values([decode(sample(), "NO1")])
    counts.update(series=2, earlier_versions=0, future_versions=1, future_only=0,
                  selected_sha256="b"*64, control_areas=[CONTROLS["NO"]])
    record = source("registered_generation_capacity", "A95/B11", "historical_mapping", ["NO1"], "a"*64, TERMS,
                    series_id=START, implementation_date=START, receipt_sha256=RECEIPT, planning_area="NOS1",
                    zone_eic=BIDDING_ZONE_EIC["NO1"], document="doc", counts=counts, native_minutes=None,
                    availability_basis="retrospective_capture", requested_utc="2026-12-15T08:00:00Z",
                    retrieved_utc="2026-12-15T08:00:15Z", created_utc="2026-12-15T08:00:15Z")
    assert summarize([record])["forecast_eligible_records"] == 0
    for changes in ({"forecast_eligible": True}, {"native_minutes": 15}, {"delivery_start_utc": START},
                    {"counts": {**counts, "series": 1}}, {"planning_area": "NOM1"}):
        with pytest.raises(ValueError):
            summarize([{**record, **changes}])


def test_archived_register_preserves_gaps_and_candidate_confidence():
    report = json.loads(Path("docs/benchmarks/source-inventory-zone-configuration-2026.json").read_bytes())
    extension = report["extension"]
    assert report["records"] == report["unchanged_records"]+54 == 13158
    assert report["forecast_eligible_records"] == 0
    assert extension["receipt_sha256"] == RECEIPT and len(extension["initial_failures"]) == 2
    assert set(extension["by_zone"]) == set(ZONES)
    stable = extension["stable"]
    assert stable["facilities"] == 475 and stable["units"] == 645
    assert stable["reconciled_facilities"] == 306 and stable["reconciled_units"] == 580
    assert stable["reconciled_mw"] == 95037.5 and stable["parent_capacity_differences"] == 28
    assert sum(r["stable"]["reconciled_mw"] for r in extension["by_zone"].values()) == pytest.approx(95037.5)
    assert extension["excluded_versions"][START] == 463
    assert extension["snapshots"][START]["duplicate_unit_rows"] == 1
    sites = extension["norwegian_hydro"]
    assert sites["operator_confirmed_injection_buses"] == 0
    for field in ("identity", "bus_basis"):
        for measure, total in sites["hydro"].items():
            assert sum(g[measure] for g in sites[field].values()) == pytest.approx(total)
