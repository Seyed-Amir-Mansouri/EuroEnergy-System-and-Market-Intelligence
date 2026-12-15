"""Swiss resource and generating unit keys, dates and evidence classes."""

import json
from pathlib import Path

import pandas as pd
import pytest

from euroenergy import swiss_configuration as ch


def series():
    return """<TimeSeries>
<businessType>B11</businessType><implementation_DateAndOrTime.date>2026-01-01</implementation_DateAndOrTime.date>
<biddingZone_Domain.mRID>CH-ZONE</biddingZone_Domain.mRID>
<RegisteredResource><mRID>plant</mRID><name>Test plant</name><location.name>intra_zonal</location.name></RegisteredResource>
<ControlArea_Domain><mRID>control</mRID></ControlArea_Domain>
<Provider_MarketParticipant><mRID>publisher</mRID></Provider_MarketParticipant>
<MktPSRType><psrType>B14</psrType>
<production_PowerSystemResources.highVoltageLimit unit="KVT">380</production_PowerSystemResources.highVoltageLimit>
<nominalIP_PowerSystemResources.nominalP unit="MAW">400</nominalIP_PowerSystemResources.nominalP>
<GeneratingUnit_PowerSystemResources>
<mRID>unit</mRID><name>Test</name><nominalP unit="MAW">350</nominalP>
<generatingUnit_PSRType.psrType>B14</generatingUnit_PSRType.psrType>
</GeneratingUnit_PowerSystemResources>
</MktPSRType></TimeSeries>"""


def parse(data):
    raw = '<root><type>A95</type><process.processType>A39</process.processType>'+data+'</root>'
    return ch.register(raw, "2026-03-23", "CH-ZONE")


def test_parent_and_generation_unit_have_separate_capacities_and_dates():
    resources, units = parse(series())
    assert resources["plant"]["control_area_eic"] == "control"
    assert resources["plant"]["high_voltage_kv"] == 380.
    assert resources["plant"]["difference_mw"] == 50.
    assert units["unit"]["resource_eic"] == "plant" and units["unit"]["capacity_mw"] == 350.
    with pytest.raises(ValueError, match="Duplicate unit"):
        parse(series()+series().replace(">plant<", ">different<"))
    with pytest.raises(ValueError, match="production resource"):
        parse(series()*2)


@pytest.mark.parametrize("old,new", [("2026-01-01", "2026-03-24"), ("KVT", "MAW"), ("350", "nan"),
                                      ("400", "0"), ("CH-ZONE", "OTHER"), ("B11", "A01")])
def test_bad_configuration_rejected(old, new):
    with pytest.raises(ValueError):
        parse(series().replace(old, new))


def test_unique_candidate_requires_zone_ac_voltage_and_distance():
    buses = pd.DataFrame({"area": ["CH", "CH", "DE", "CH", "CH"], "is_ac": [True, True, True, False, True],
                          "x": [8., 8., 8., 8., 8.2], "y": 47., "voltage": [220, 380, 220, 220, 220]},
                         index=["220", "380", "other", "dc", "far"])
    assert ch.candidate(buses, 8., 47., 220) == ("220", 0.)
    assert ch.candidate(buses, 8., 47., 110) == (None, None)
    buses.loc["380", "voltage"] = 220.
    assert ch.candidate(buses, 8., 47., 220) == (None, None)


def test_dated_register_and_power_totals_reconcile_without_inventing_injections():
    data = json.loads(Path("docs/benchmarks/march-2026-swiss-configuration.json").read_bytes())
    assert data["resources"] == 32 and data["units"] == 42
    difference = data["resource_mw"]-data["unit_mw"]
    assert difference == pytest.approx(data["unlisted_resource_mw"]+sum(data["unequal_parent_minus_units_mw"].values()))
    assert data["confirmed_bus_count"] == 0 and not data["forecast_eligible"]
    rows = data["nuclear"]
    assert {r["asset_id"] for r in rows} == set(ch.UNITS)
    assert sum(r["capacity_mw"] for r in rows) == 2983.
    assert sum(r["capacity_mw"] for r in rows if r["operator_export_kv"]) == data["operator_voltage_mw"] == 1750.
    assert sum(r["capacity_mw"] for r in rows if r["high_voltage_bus"] != r["candidate_bus"]) == 730.
    assert all(r["confirmed_injection_bus"] is None and r["planning_area"] == "CH00" for r in rows)
