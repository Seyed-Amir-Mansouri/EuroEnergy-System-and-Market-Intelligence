import json
from xml.etree import ElementTree

import numpy as np
import pandas as pd
import pytest

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.italian_allocation_check import allocation, compare
from euroenergy.italian_generation import production
from euroenergy.italian_independent_actuals import header, jobs, receipts


CLOCK = pd.date_range("2026-05-11", periods=1344, freq="15min", tz="UTC")
ANNUAL = pd.Series({"a": .25, "b": .5, "c": .25})


def test_quarterly_totals_and_unreported_zones_are_accounted_separately():
    actual = pd.DataFrame({"a": 20., "b": 10.}, index=CLOCK)
    actual.loc[CLOCK[672:], "a"] = 50.
    stats = allocation(actual, ANNUAL)
    assert stats["scored_cells"] == 2*672
    assert stats["observed_mwh"] == 60.*168
    assert stats["annual"]["outside_reported_zones_mwh"] == 15.*168
    assert stats["annual"]["mae_mw"] == 27.5
    assert stats["prior"]["outside_reported_zones_mwh"] == 0.
    assert stats["prior"]["mae_mw"] == 10.
    actual.iloc[-3:, 1] = np.nan
    assert allocation(actual, ANNUAL)["scored_quarters"] == 669
    actual.iloc[0, 0] = np.nan
    assert allocation(actual, ANNUAL)["excluded"] == "incomplete calibration"


def test_invalid_geography_and_zero_peaks():
    actual = pd.DataFrame({"a": 0., "b": 0.}, index=CLOCK)
    assert allocation(actual, ANNUAL)["excluded"] == "no positive preceding-week production"
    with pytest.raises(ValueError):
        allocation(actual, ANNUAL*2)
    with pytest.raises(ValueError):
        allocation(actual, ANNUAL.drop("b"))
    with pytest.raises(ValueError):
        allocation(actual.iloc[:-1], ANNUAL)


def test_quarantined_thermal_direction_precludes_a_complete_result():
    actual = pd.DataFrame({("a", "B04"): 7., ("b", "B04-out"): 2.}, index=CLOCK)
    report = compare(actual, pd.DataFrame({"termoelettrico": ANNUAL}))
    assert not report["complete"] and report["scored_cells"] == 0
    assert report["by_psr"]["B04"]["excluded"] == "unresolved non-storage direction"


def test_missing_storage_intervals_are_preserved_for_audit_and_rejected_for_use():
    def block(side, begin, end):
        return f"""<TimeSeries><businessType>A01</businessType><objectAggregation>A08</objectAggregation>
        <MktPSRType><psrType>B10</psrType></MktPSRType>
        <{side}BiddingZone_Domain.mRID>{BIDDING_ZONE_EIC["IT-North"]}</{side}BiddingZone_Domain.mRID>
        <quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>A03</curveType>
        <Period><timeInterval><start>{CLOCK[begin].isoformat()}</start><end>{CLOCK[end].isoformat()}</end>
        </timeInterval><resolution>PT15M</resolution><Point><position>1</position>
        <quantity>3</quantity></Point></Period></TimeSeries>"""

    def doc(left, right):
        return ElementTree.fromstring("<root>"+block("in", *left)+block("out", *right)+"</root>")

    incomplete = doc((0, 1), (2, 4))
    with pytest.raises(ValueError, match="Incomplete"):
        production(incomplete, "IT-North", CLOCK[:4])
    values, native = production(incomplete, "IT-North", CLOCK[:4], inspect_gaps=True)
    assert native.sum().sum() == 3 and values.iloc[1].isna().all()
    assert values.iloc[2]["B10"] == 0.
    values, native = production(doc((0, 4), (0, 4)), "IT-North", CLOCK[:4], inspect_gaps=True)
    assert native.all().all() and values.eq(3.).all().all()
    with pytest.raises(ValueError, match="overlapping"):
        production(doc((0, 3), (2, 4)), "IT-North", CLOCK[:4], inspect_gaps=True)


def test_retries_preserve_only_the_missing_requests(tmp_path):
    pending = jobs("may")
    assert len(pending) == 14 and all(q["periodStart"] == "202605110000" for q in pending.values())
    files = {k: {"request": q} for k, q in pending.items()}
    failed = "A75-IT-Sicily"
    files[failed]["issue"] = "ReadTimeout"
    for attempt in (1, 2):
        folder = tmp_path/"may"/f"capture-{attempt:02}"
        folder.mkdir(parents=True)
        record = dict(header("may"), files=files)
        (folder/"source-receipt.json").write_text(json.dumps(record))
    remaining, docs, failures = receipts(tmp_path, "may", 1)
    assert list(remaining) == [failed] and len(docs) == 13 and failures == {failed: ["ReadTimeout"]}
    with pytest.raises(ValueError, match="request scope"):
        receipts(tmp_path, "may", 2)
