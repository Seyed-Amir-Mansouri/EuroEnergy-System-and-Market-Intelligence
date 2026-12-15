import pandas as pd
import pytest

from euroenergy.french_unit_check import ZONE, excess_stats, response, unit_day
from euroenergy.french_unit_sources import queries, registers


UNIT = "17W100P100P0149B"
RESOURCE = "17W100P100P0231Q"
UNITS = {UNIT: {"resource_eic": RESOURCE, "units": {UNIT: {"name": "Example"}}}}
CLOCK = pd.date_range("2026-03-23T00:00Z", periods=4, freq="15min")


def example(parts):
    header = """<Doc><type>A73</type><process.processType>A16</process.processType>
        <time_Period.timeInterval><start>2026-03-23T00:00Z</start><end>2026-03-23T01:00Z</end></time_Period.timeInterval>"""
    for i, (direction, a, b, mw) in enumerate(parts):
        header += f"""<TimeSeries><mRID>{i}</mRID><businessType>A01</businessType><objectAggregation>A06</objectAggregation>
         <{direction}BiddingZone_Domain.mRID codingScheme="A01">{ZONE}</{direction}BiddingZone_Domain.mRID>
         <registeredResource.mRID codingScheme="A01">{RESOURCE}</registeredResource.mRID>
         <quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>A03</curveType>
         <MktPSRType><psrType>B14</psrType><PowerSystemResources><mRID codingScheme="A01">{UNIT}</mRID>
         <name>Example</name></PowerSystemResources></MktPSRType>
         <Period><timeInterval><start>2026-03-23T{a}Z</start><end>2026-03-23T{b}Z</end></timeInterval>
         <resolution>PT15M</resolution><Point><position>1</position><quantity>{mw}</quantity></Point></Period></TimeSeries>"""
    return header+"</Doc>"


def test_generation_and_withdrawal_cover_one_direction_per_unit_quarter():
    parts = [("in", "00:00", "00:45", 102.), ("out", "00:45", "01:00", 3.)]
    values, signs = unit_day(example(parts), UNITS, CLOCK)
    assert values.where(signs, -values)[UNIT].tolist() == [102., 102., 102., -3.]
    for altered in (example(parts[:1]), example(parts+[parts[-1]]), example(parts).replace(RESOURCE, UNIT),
                    example(parts).replace("A16", "A01"), example(parts).replace("PT15M", "PT60M")):
        with pytest.raises(ValueError):
            unit_day(altered, UNITS, CLOCK)


def test_native_local_days_span_dst_and_cover_the_replay_only_with_the_last_file():
    jobs = dict(queries())
    assert len(jobs) == 8 and len(list(registers())) == 2
    assert jobs["A73-FR-20260329"]["periodStart"] == "202603282300"
    assert jobs["A73-FR-20260329"]["periodEnd"] == jobs["A73-FR-20260330"]["periodStart"] == "202603292200"
    assert {q["in_Domain"] for q in jobs.values()} == {ZONE}


def test_excess_is_split_at_registered_rating():
    actual = pd.DataFrame({"first": [105., 90.], "second": [60., 35.]})
    limits = pd.DataFrame({"first": [80., 100.], "second": [0., 50.]})
    ratings = pd.Series({"first": 100., "second": 50.})
    result = excess_stats(actual, limits, ratings)
    assert result["above_limit_mwh"] == 85./4
    assert result["within_rating_excess_mwh"] == 70./4
    assert result["positive_at_zero_limit_mwh"] == 60./4
    with pytest.raises(ValueError):
        excess_stats(actual, limits.iloc[::-1], ratings)
    with pytest.raises(ValueError):
        excess_stats(actual, limits+10., ratings)


def test_voltage_transfer_includes_the_parallel_passive_path():
    buses = pd.DataFrame(index=["low", "high"])
    branches = pd.DataFrame({"bus0": "low", "bus1": "high", "kind": ["lines", "transformers"],
                             "rating_mw": [100., 500.], "susceptance_mw": [1., 3.]}, index=["line", "tx"])
    profile = pd.Series([50., 110., 130.])
    case = response(buses, branches, "low", "high", "tx", profile)
    assert case["transfer_bound_mw"] == pytest.approx(400.)
    assert case["transformer_fraction"] == pytest.approx(.75)
    assert case["quarters_above_bound"] == 0
    alternative = response(buses, branches.drop(index="tx"), "low", "high", "tx", profile)
    assert alternative["transfer_bound_mw"] == pytest.approx(100.)
    assert alternative["quarters_above_bound"] == 2
