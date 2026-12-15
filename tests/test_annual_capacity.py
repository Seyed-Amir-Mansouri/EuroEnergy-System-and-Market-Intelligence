from xml.etree import ElementTree

import pytest

from euroenergy.annual_capacity import END, PRIOR, START, consolidate, parse_series
from euroenergy.annual_capacity_comparison import linkage, totals, zone_comparison
from euroenergy.annual_capacity_sources import retryable, scope
from euroenergy.bidding_zones import BIDDING_ZONE_EIC


UNIT = "50WP000000000001"
XML = f"""<TimeSeries>
<businessType>A37</businessType><objectAggregation>A06</objectAggregation>
<inBiddingZone_Domain.mRID codingScheme="A01">{BIDDING_ZONE_EIC["NO1"]}</inBiddingZone_Domain.mRID>
<registeredResource.mRID codingScheme="A01">{UNIT}</registeredResource.mRID>
<registeredResource.name>Sample</registeredResource.name>
<quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>A03</curveType>
<MktPSRType><psrType>B12</psrType>
<voltage_PowerSystemResources.highVoltageLimit unit="KVT">300</voltage_PowerSystemResources.highVoltageLimit>
</MktPSRType><Period><timeInterval><start>{START}</start><end>{END}</end></timeInterval>
<resolution>P1Y</resolution><Point><position>1</position><quantity>350</quantity></Point></Period></TimeSeries>"""


def parse(data=XML, zone="NO"):
    return parse_series(ElementTree.fromstring(data), zone, "A71")


def test_annual_area_queries_and_retry_restrictions():
    assert len(scope("controls")) == 8 and len(scope("zones")) == 36
    assert scope("zones")["IT-Centre-North-A71-2026.xml"]["periodStart"] == "202512312300"
    assert retryable(dict(issue="HTTP 599", status=599))
    for status in (200, 401, 403, 429):
        assert not retryable(dict(issue="unavailable", status=status))


def test_annual_capacity_validates_native_period_domain_and_unit():
    assert parse() == parse(zone="NO1")
    assert parse()[2]["net_mw"] == 350.
    with pytest.raises(ValueError):
        parse(zone="NO2")
    for before, after in (("P1Y", "PT15M"), ("MAW", "KWT"), ("KVT", "MAW"), ("A06", "A08"),
                          ("350", "NaN"), ("350", "-1"), ("A01", "A11"), ("2026-12", "2027-12")):
        with pytest.raises(ValueError):
            parse(XML.replace(before, after))


def test_repeated_filing_is_not_a_second_plant_and_old_periods_are_dropped():
    sample = parse()
    old = (PRIOR, UNIT, dict(sample[2], net_mw=400.))
    merged = consolidate([old, sample, sample])
    assert merged["counts"]["retained"] == merged["counts"]["duplicate_rows"] == 1
    assert merged["counts"]["prior_year"] == 1 and merged["counts"]["net_mw"] == 350
    other = parse(XML.replace("350", "450"))
    assert consolidate([other, sample]) == consolidate([sample, other])
    merged = consolidate([sample, other])
    assert not merged["records"] and merged["counts"]["conflicts"] == 1
    assert merged["counts"]["net_mw"] == 0
    with pytest.raises(ValueError):
        consolidate([old])


def test_annual_parent_match_cannot_establish_unit_reconciliation():
    start, key, annual = parse()
    controls = {"NO": {"A71": consolidate([(start, key, annual)])}}
    parent = dict(resource_eic=key, zone="NO1", zone_eic=BIDDING_ZONE_EIC["NO1"], technology="B12",
                  voltage_kv=300., capacity_mw=350., units={}, resource_name="Sample")
    details = linkage({"NO1": {key: parent}}, controls)
    assert details[key]["status"] == "facility_only"
    assert not details[key]["dispatch_eligible"] and not details[key]["forecast_eligible"]
    assert totals(list(details.values()))["without_reconciled_units_mw"] == 350
    parent["capacity_mw"] = 350000.
    changed = linkage({"NO1": {key: parent}}, controls)[key]
    assert changed["exactly_thousandfold"] and not changed["exact_positive"]
    assert changed["discrepancies"] == ["net_mw"]


def test_comparison_never_fills_an_absent_zone_or_technology_with_zero():
    rows = [{"records": {"B12": {"net_mw": 123.}}, "conflicts": {}, "counts": {"net_mw": 123.}},
            {"records": {"B19": {"net_mw": 120.}}, "conflicts": {}, "counts": {"net_mw": 120.}}]
    base = {"A71": consolidate([parse()]), "A68": rows[0]}
    panels = {f"NO{n}": {} for n in range(1, 6)}
    panels["NO1"] = {"A71": base["A71"], "A68": rows[0]}
    assert zone_comparison(base, panels, "NO")["sum_zonal_aggregate_mw"] is None
    for z in range(2, 6):
        panels[f"NO{z}"]["A68"] = rows[1]
    result = zone_comparison(base, panels, "NO")
    assert result["types_only_in_zones"] == ["B19"]
    assert result["aggregate_by_type_differences_mw"] == {"B12": 0.}
    panels["NO2"]["A71"] = base["A71"]
    with pytest.raises(ValueError, match="repeated"):
        zone_comparison(base, panels, "NO")


def test_annual_source_contract_binds_metadata_to_scope_and_rejects_reuse(monkeypatch):
    from euroenergy import annual_capacity_inventory as inventory
    from euroenergy.annual_capacity import START, TERMS
    from euroenergy.source_contract import digest, source, summarize

    row = source("annual_production_unit_capacity", "A71/A33", "historical_mapping", ["NO1"], "a"*64, TERMS,
                 document="test", document_revision="1", receipt_sha256="b"*64,
                 requested_utc="2026-12-15T10:00:00Z", created_utc="2026-12-15T10:00:01Z",
                 retrieved_utc="2026-12-15T10:00:02Z", availability_basis="retrospective_capture",
                 native_minutes=None, native_period="P1Y", series_id="2026", start_utc=START, end_exclusive_utc=END,
                 area_type="bidding_zone", requested_domain=BIDDING_ZONE_EIC["NO1"], dispatch_eligible=False,
                 counts=consolidate([parse()])["counts"])
    monkeypatch.setattr(inventory, "approved", lambda: {"records": {"NO1-A71-2026.xml": digest(row)}})
    assert summarize([row])["forecast_eligible_records"] == 0
    for change in (dict(area_type="control_area"), dict(dispatch_eligible=True), dict(native_minutes=15),
                   dict(forecast_eligible=True), dict(document_revision="2"), dict(receipt_sha256="c"*64)):
        with pytest.raises(ValueError):
            summarize([row | change])


def test_annual_inventory_preserves_missing_data_and_separates_unit_evidence():
    import json
    from pathlib import Path

    result = json.loads(Path("docs/benchmarks/source-inventory-annual-capacity-2026.json").read_bytes())
    extension = result["extension"]
    assert result["unchanged_records"] == 16333 and result["records"] == 16369
    assert extension["countries"]["SE"]["aggregate_control_mw"] is None
    assert extension["countries"]["IT"]["sum_zonal_aggregate_mw"] is None
    assert extension["countries"]["DK"]["types_only_in_zones"] == ["B11"]
    assert extension["countries"]["SE"]["ambiguous_production_units"] == 1
    assert extension["distinct_unambiguous_production_units"] == 474
    assert extension["prior_year_series_in_unit_controls"] == 172
    assert all(c["individual_disagreements"] == 0 and not c["missing"]["A71"] for c in extension["countries"].values())
    stable = extension["stable_march"]
    assert stable["by_zone"]["SE2"]["without_reconciled_units"] == 52
    assert stable["by_zone"]["SE2"]["exact_positive_mw"] == 9046.
    assert stable["exact_positive"] == 455
    assert stable["exact_positive_mw"] == pytest.approx(sum(r["exact_positive_mw"] for r in stable["by_zone"].values()))
    assert extension["dated_matches"]["2026-11-02"]["italian_capacity_quarantined"]
