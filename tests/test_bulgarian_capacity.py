"""Directional offered capacities, explicit nominations, trade clocks and market controls."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from euroenergy import balkan_exchanges as sources
from euroenergy import balkan_nominations as rights
from euroenergy.balkan_validation import compare, hourly, net_position, quarter, within
from euroenergy.bulgarian_capacity import bounds, queries
from euroenergy.bulgarian_replay import CASES, apply
from euroenergy.nordic_archive import CLOCK


def test_separate_delivery_scopes_and_input_products():
    full, extra, market = sources.requests(), rights.queries(), queries()
    assert len(full) == 38 and len(extra) == 10 and len(market) == 6
    assert {q["documentType"] for q in market.values()} == {"A31", "A26"}
    for key, q in market.items():
        assert q["periodStart"] == "202603230000" and q["periodEnd"] == "202603300000"
        if key.startswith("A26"):
            assert q["businessType"] == "B08" and key in extra
            assert "RO" in key
        else:
            assert q["auction.Type"] == q["contract_MarketAgreement.Type"] == "A01"
            assert key in full
    assert extra["A31-GR-to-IT"]["in_Domain"] != full["A31-GR-to-IT-South"]["in_Domain"]
    assert extra["A09-BG-to-TR"]["periodStart"] == "202603262300"


def block(kind, name, extras):
    return f"""<doc><type>{kind}</type><TimeSeries><businessType>{name}</businessType>{extras}
    <out_Domain.mRID>from</out_Domain.mRID><in_Domain.mRID>to</in_Domain.mRID>
    <quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>A03</curveType>
    <Period><timeInterval><start>2026-03-23T00:00Z</start><end>2026-03-23T02:00Z</end></timeInterval>
    <resolution>PT60M</resolution><Point><position>1</position><quantity>330</quantity></Point></Period>
    </TimeSeries></doc>"""


def test_capacity_checks_auction_identity_and_explicit_horizons():
    q = {"out_Domain": "from", "in_Domain": "to"}
    agreement = "<contract_MarketAgreement.type>A01</contract_MarketAgreement.type>"
    cap = block("A31", "A31", agreement+"<auction.type>A01</auction.type>")
    assert sources.capacity(cap, q, 60).tolist() == [330., 330.]
    for changed in (cap.replace("from", "to"), cap.replace("MAW", "MWH"), cap.replace("330", "-1"),
                    cap.replace("A01", "A07"), cap.replace("PT60M", "PT15M")):
        with pytest.raises(ValueError):
            sources.capacity(changed, q, 60)
    daily = block("A26", "B08", agreement)
    long_term = daily.replace("A01", "A06").replace("330", "55")
    data = rights.nominations(daily.replace("</doc>", "")+long_term.split("</type>")[1], q, 60)
    assert data["A06"].tolist() == [55., 55.] and data["A01"].tolist() == [330., 330.]
    for bad in (daily.replace("B08", "A29"), daily.replace("A01", "A02"),
                daily.replace("</doc>", "")+daily.split("</type>")[1]):
        with pytest.raises(ValueError):
            rights.nominations(bad, q, 60)


def test_nomination_changes_the_center_of_the_interval_in_both_directions():
    series = pd.Series(100., index=CLOCK[::4])
    values = {k: series.copy() for k in queries()}
    values["A26-RO-to-BG"] *= .3
    values["A31-RO-to-BG"] *= 1.5
    limits = bounds(values)
    bg = limits["BG--RO"]
    assert bg.lower.eq(-80.).all() and bg.upper.eq(170.).all()
    assert limits["BG--GR"].lower.eq(-100.).all() and limits["BG--GR"].upper.eq(100.).all()
    schedule = pd.Series(170., index=CLOCK)
    assert within(schedule, bg)["upper_hits"] == 672
    schedule.iloc[0] = -115.
    assert within(schedule, bg)["max_excess_mw"] == 35.
    values["A26-BG-to-RO"].iloc[1] = np.nan
    with pytest.raises(ValueError):
        bounds(values)


def test_only_requested_bounds_change():
    links = pd.DataFrame({"origin": ["BG", "BG", "GR"], "destination": ["GR", "RO", "MK"],
                          "fixed_trade": [False, False, True]}, index=["BG--GR", "BG--RO", "GR--MK"])
    hi = pd.DataFrame(40., columns=links.index, index=CLOCK)
    lo = -hi.copy()
    lo["GR--MK"] = hi["GR--MK"]
    inputs = (object(), object(), object(), links, lo, hi)
    limits = {k: pd.DataFrame({"lower": -23., "upper": 34.}, index=CLOCK) for k in links.index[:2]}
    for case, changed in CASES.items():
        altered = apply(inputs, limits, case)
        assert all(altered[i] is inputs[i] for i in range(4))
        for k in links.index:
            if k in changed:
                assert altered[4][k].eq(-23.).all() and altered[5][k].eq(34.).all()
            else:
                assert altered[4][k].equals(lo[k]) and altered[5][k].equals(hi[k])
    assert hi["BG--GR"].eq(40.).all()
    links.loc["BG--GR", "fixed_trade"] = True
    with pytest.raises(ValueError):
        apply(inputs, limits, "both")


def test_partial_hour_stays_missing_in_the_country_sum():
    a, b = pd.Series(10., index=CLOCK), pd.Series(8., index=CLOCK[::4])
    a.iloc[3] = np.nan
    total = net_position({("BG", "TR"): a, ("GR", "BG"): b}, "BG")
    assert total.isna().sum() == 1 and total.dropna().eq(2.).all()
    assert quarter(total).isna().sum() == 4 and compare(b, total)["count"] == 167
    with pytest.raises(ValueError):
        hourly(a.iloc[1:])


def test_bulgarian_reports_preserve_failures_and_comparison_scope():
    root = Path(__file__).resolve().parents[1] / "docs" / "benchmarks"
    report = json.loads((root / "march-2026-bulgarian-capacity.json").read_bytes())
    proof = report["evidence"]
    assert len(proof["initial"]["documents"]) == 36 and len(proof["initial"]["unavailable"]) == 2
    assert sum(row["native_intervals"] for row in proof["initial"]["documents"].values()) == 8880
    assert len(proof["supplement"]["unavailable"]) == 2
    assert all(r["reasons"] == ["999"] for r in proof["supplement"]["unavailable"].values())
    assert proof["capacities"]["BG--RO"]["implicit_only"]["outside"] == 141
    assert proof["capacities"]["BG--RO"]["applied"]["outside"] == 0
    assert proof["capacities"]["BG--GR"]["A06"]["outside"] == 12
    assert "applied" not in proof["capacities"]["GR--IT-South"]
    assert report["verified_export_pairs"] == 16 and not report["forecast_eligible"]
    for case, data in report["cases"].items():
        assert data["changed"] == list(CASES[case])
        for key in ("free_exchanges", "generation", "price_eur_per_mwh"):
            assert data["primary"][key]["count"] == data["minimum_gross"][key]["count"]
        region = data["primary"]["regional"]
        assert region["by_country"]["BG"]["schedule_all"]["count"] == 144
        assert region["by_country"]["BG"]["meter_all"]["count"] == 168
        assert region["by_border"]["BG--GR"]["opposite"] == 314
    control, both = [report["cases"][k]["primary"] for k in ("reference", "both")]
    assert both["free_exchanges"]["mae_mw"] < control["free_exchanges"]["mae_mw"]
    assert (both["regional"]["by_border"]["GR--IT-South"]["vs_schedule"]["mae_mw"]
            > control["regional"]["by_border"]["GR--IT-South"]["vs_schedule"]["mae_mw"])
