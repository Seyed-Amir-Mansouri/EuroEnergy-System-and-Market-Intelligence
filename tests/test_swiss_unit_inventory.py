"""Swiss nuclear units stay distinct across daylight saving and all source checks."""

import json
from pathlib import Path
from xml.etree import ElementTree as ET

import pandas as pd
import pytest

from euroenergy import swiss_unit_inventory as units
from euroenergy.source_contract import source, summarize
from euroenergy.swiss_unit_sources import queries


def sample():
    start, stop = units.UTC_DAYS[28:30]
    root = ET.Element("GL_MarketDocument")

    def interval(node, tag):
        period = ET.SubElement(node, tag)
        ET.SubElement(period, "start").text = start.isoformat()
        ET.SubElement(period, "end").text = stop.isoformat()

    ET.SubElement(root, "type").text = "A73"
    ET.SubElement(root, "process.processType").text = "A16"
    interval(root, "time_Period.timeInterval")
    for k, (code, (resource, name)) in enumerate(units.UNITS.items()):
        ts = ET.SubElement(root, "TimeSeries")
        for key, value in (("registeredResource.mRID", resource), ("businessType", "A01"),
                           ("objectAggregation", "A06"), ("curveType", "A03"),
                           ("inBiddingZone_Domain.mRID", units.EIC["CH"]), ("quantity_Measure_Unit.name", "MAW")):
            ET.SubElement(ts, key).text = value
        kind = ET.SubElement(ts, "MktPSRType")
        ET.SubElement(kind, "psrType").text = "B14"
        plant = ET.SubElement(kind, "PowerSystemResources")
        ET.SubElement(plant, "mRID").text = code
        ET.SubElement(plant, "name").text = name
        period = ET.SubElement(ts, "Period")
        interval(period, "timeInterval")
        ET.SubElement(period, "resolution").text = "PT60M"
        for i in [1, 21]:
            point = ET.SubElement(period, "Point")
            ET.SubElement(point, "position").text = str(i)
            ET.SubElement(point, "quantity").text = str(k+i)
    return root, start, stop


def test_swiss_dst_market_day_and_two_units_share_one_resource():
    root, start, end = sample()
    dates = list(queries())
    assert len(dates) == 31 and dates[28][1]["periodStart"] == "202603282300"
    assert dates[28][1]["periodEnd"] == "202603292200"
    parsed = units.hourly(ET.tostring(root), start, end)
    assert parsed.shape == (23, 4)
    assert parsed.index[-1]+pd.Timedelta(hours=1) == end
    assert parsed.iloc[19].tolist() == [1., 2., 3., 4.]
    assert parsed.iloc[-1].tolist() == [21., 22., 23., 24.]
    assert len({v[0] for v in units.UNITS.values()}) == 3


@pytest.mark.parametrize("key,wrong", [("position", "2"), ("position", "21"), ("quantity", "nan"),
                                       ("resolution", "PT15M"), ("inBiddingZone_Domain.mRID", "DE"),
                                       ("quantity_Measure_Unit.name", "KWH"), ("psrType", "B12"),
                                       ("registeredResource.mRID", "12W-0000000056-1"), ("curveType", "A01")])
def test_bad_unit_coverage_geography_or_measurement(key, wrong):
    root, start, end = sample()
    root.find(".//"+key).text = wrong
    with pytest.raises(ValueError):
        units.hourly(ET.tostring(root), start, end)


def test_unit_record_requires_the_correct_day_basis_and_identity():
    start, end = units.UTC_DAYS[28:30]
    resource, name = units.UNITS[units.GOSGEN]
    row = source("actual_generation_by_unit", "A73/A16/B14", "validation_only", ["CH"], "a"*64, units.TERMS,
                 delivery_start_utc=start.isoformat(), delivery_end_exclusive_utc=end.isoformat(),
                 availability_basis="retrospective_capture", receipt_sha256=units.RECEIPT, series_id=units.GOSGEN,
                 registered_resource=resource, unit_name=name, eic=[units.EIC["CH"]], document_id="sample",
                 document_revision="1", native_minutes=60, curve="A03", hours=23, reported_basis="unspecified",
                 created_utc="2026-04-04T00:00Z", available_at_utc="2026-04-04T00:01Z", values_sha256="b"*64)
    assert summarize([row])["forecast_eligible_records"] == 0
    for changes in ({"hours": 24}, {"reported_basis": "net"}, {"usage": "historical_reconstruction"},
                    {"series_id": resource}, {"forecast_eligible": True}, {"available_at_utc": "2026-03-01T10:00Z"}):
        with pytest.raises(ValueError):
            summarize([{**row, **changes}])


def test_verified_swiss_march_distinguishes_the_operator_report():
    result = json.loads(Path("docs/benchmarks/source-inventory-swiss-units-2026.json").read_bytes())
    extension = result["extension"]
    assert extension["unit_hours"] == 743*4 and extension["documents"] == 31
    assert result["unchanged_records"]+124 == result["records"] == 13104
    assert result["forecast_eligible_records"] == 0
    evidence = extension["gosgen"]
    assert extension["generation_mwh"][units.GOSGEN]-evidence["reported_net_mwh"] == 5431.
    assert evidence["a73_pre_restart_mwh"] == 4. and evidence["above_net_rating_hours"] == 35
    assert extension["retry"]["matched_unit_hours"] == 96
