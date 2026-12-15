import hashlib
from xml.etree import ElementTree

import numpy as np
import pandas as pd
import pytest

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.italian_generation import CHARGE, CLOCK, PRODUCTION, _document, production
from euroenergy.italian_generation_inventory import reconcile


ZONE = "IT-North"
CLOCK4 = CLOCK[:4]


def series(psr, direction, start=0, stop=4, mw=12):
    left, right = (CLOCK[i].strftime("%Y-%m-%dT%H:%MZ") for i in [start, stop])
    return f"""<TimeSeries><mRID>{direction}</mRID><businessType>A01</businessType>
        <objectAggregation>A08</objectAggregation><MktPSRType><psrType>{psr}</psrType></MktPSRType>
        <{direction}BiddingZone_Domain.mRID>{BIDDING_ZONE_EIC[ZONE]}</{direction}BiddingZone_Domain.mRID>
        <quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>A03</curveType>
        <Period><timeInterval><start>{left}</start><end>{right}</end></timeInterval><resolution>PT15M</resolution>
        <Point><position>1</position><quantity>{mw}</quantity></Point></Period></TimeSeries>"""


def document(body):
    return ElementTree.fromstring(f"<root>{body}</root>")


@pytest.mark.parametrize("psr", ["B10", "B25"])
def test_direction_mask_preserves_real_zero_and_omissions(psr):
    root = document(series(psr, "in", 0, 2, 0)+series(psr, "out", 2, 4)+series("B17", "in", 0, 3))
    values, native = production(root, ZONE, CLOCK4)
    assert native[psr].tolist() == [True, True, False, False]
    assert values[psr].eq(0).all()
    assert values[psr+"-load"].tolist() == [0, 0, 12, 12]
    assert pd.isna(values.B17.iloc[-1]) and "B04" not in values


@pytest.mark.parametrize("body", [
    series("B10", "out"), series("B25", "in", 0, 1)+series("B25", "out", 2, 4),
    series("B10", "in")+series("B10", "out", 1, 2), series("B11", "out"), series("B99", "in"),
    series("B17", "in")*2, series("B11", "in").replace("PT15M", "PT60M"),
    series("B09", "in").replace(BIDDING_ZONE_EIC[ZONE], "incorrect"),
])
def test_bad_production_series_are_rejected(body):
    with pytest.raises(ValueError):
        production(document(body), ZONE, CLOCK4)


def test_document_binds_receipt_to_payload_window_and_revision():
    raw = f"""<root><type>A75</type><process.processType>A16</process.processType><mRID>abc</mRID>
        <time_Period.timeInterval><start>2026-03-16T00:00Z</start><end>2026-03-16T01:00Z</end></time_Period.timeInterval>
        <revisionNumber>1</revisionNumber><createdDateTime>2026-12-15T01:00Z</createdDateTime>
        {series("B09", "in")}</root>""".encode()
    request = {"documentType": "A75"}
    row = dict(sha256=hashlib.sha256(raw).hexdigest(), http_status=200, request=request, document_id="abc",
               requested_utc="2026-12-15T00:59Z", created_utc="2026-12-15T01:00Z", retrieved_utc="2026-12-15T01:01Z",
               revision="1", native_resolutions=["PT15M"])
    _document(raw, row, request, CLOCK4)
    for change in (dict(sha256="0"*64), dict(revision="2"), dict(document_id="bad"), dict(request={}),
                   dict(retrieved_utc="2026-12-14T01:00Z"), dict(native_resolutions=["PT60M"])):
        with pytest.raises(ValueError):
            _document(raw, row | change, request, CLOCK4)
    with pytest.raises(ValueError):
        _document(raw, row, request, CLOCK4[:-1])


def test_reconcile_requires_correct_consumption_sign_and_leaves_waste_missing():
    mapping = PRODUCTION | {k+"-load": v for k, v in CHARGE.items()}
    generation = pd.DataFrame({(ZONE, k): [0., 2., 2., 1.] for k in mapping}, index=CLOCK4)
    generation.loc[CLOCK4[1], (ZONE, "B17")] = np.nan
    load = pd.DataFrame({ZONE: 10.}, index=CLOCK4)
    national = generation[ZONE].rename(columns=mapping).assign(Load=10.)
    national[list(CHARGE.values())] *= -1
    national.loc[CLOCK4[1], "Battery"] = np.nan
    total, details = reconcile(generation, load, national)
    assert pd.isna(total.B17.iloc[1]) and details["B17"]["missing_both"] == 1
    assert details["B25"]["additional_quarters"] == 1 and details["B25"]["additional_mwh"] == .5
    with pytest.raises(ValueError, match="demand"):
        reconcile(generation, load+1, national)
    national["Battery Consumption"] *= -1
    with pytest.raises(ValueError, match="Battery Consumption"):
        reconcile(generation, load, national)
