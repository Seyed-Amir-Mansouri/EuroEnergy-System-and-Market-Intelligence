from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from euroenergy.clearing import Market
from euroenergy.flow_based import FlowBasedConstraints
from euroenergy import nordic_domain as nd
from euroenergy import nordic_meters as nm
from euroenergy.nordic_meters import compare_meters, cuts
from euroenergy.nordic_replay import original_dispatch, reservoir_curve, water_offers
from euroenergy.nordic_validation import _results


def test_native_margin_limits_norwegian_redistribution_without_a_bilateral_limit():
    columns = {k: [*k.split("--"), fixed] for keys, fixed in
               ((nd.AC, False), (nd.TERMINALS, False), (nd.OUTSIDE, True))
               for k in keys if k != nd.SWL}
    frame = pd.DataFrame.from_dict(columns, orient="index", columns=["origin", "destination", "fixed_trade"])
    links = nd.NordicRoutes(frame)
    areas = pd.Index(sorted(set(frame.origin).union(frame.destination)))
    offers = pd.DataFrame({"area": ["NO4", "SE2"], "price": [10., 50.]})
    demand = pd.Series(0., index=areas)
    demand["SE2"] = 100
    market = Market(areas, offers, links.corridors, flow_based_positions=links.positions)
    ptdf = pd.DataFrame({"NO4": [.7], "SE2": [-.3]}, index=["n1"])
    block = FlowBasedConstraints(ptdf, pd.Series([42.], index=ptdf.index))
    lo, hi = links.bounds(np.zeros(len(frame)), np.zeros(len(frame)), retain_external=True)
    lo[links.terminals] = hi[links.terminals] = 0.
    solution = market.clear(demand, [100, 100], lo, hi, flow_based=block)
    assert solution.dispatch.values == pytest.approx([42, 58])
    assert solution.exchanges["NO4--SE2"] == 0.
    assert market.flow_based_net_positions(solution.exchanges)["NO4"] == pytest.approx(42.)
    assert solution.flow_based.slack_mw.iloc[0] == pytest.approx(0.)


def test_meter_alignment_and_parallel_link():
    index = pd.date_range("2026-03-23", periods=4, freq="15min", tz="UTC")
    monitor = pd.DataFrame(0., index=index, columns=list(nd.BORDERS))
    monitor["SE3--SE4"] = [5., 8., 50., 9.]
    monitor["SE3--SE3_SWL"] = 10.
    monitor["DK1--DK1_SB"] = [0., 4., 8., 12.]
    monitor["NO2--NO2_NK"] = -100.
    flows = cuts(monitor)
    assert flows["DE-LU--NO2"].eq(100).all()
    meter = pd.DataFrame({"SE3--SE4": [15., 18., np.nan, 19.]}, index=index)
    hourly = pd.DataFrame({"west": [6.], "east": [5.]}, index=index[:1])
    score = compare_meters(meter, hourly, {"test": flows})["test"]
    assert score["all_quarterly"]["mae"] == 0.
    assert score["all_quarterly"]["count"] == 3
    assert score["great_belt_hourly"]["east"]["mae"] == 1.
    assert score["great_belt_hourly"]["west"]["mae"] == 0.
    with pytest.raises(ValueError, match="aligned"):
        compare_meters(meter, hourly, {"test": flows.iloc[::-1]})


def test_changed_run_cannot_be_scored(tmp_path):
    (tmp_path / "balance.csv").write_bytes(b"modified")
    with pytest.raises(ValueError, match="Unverified"):
        _results(tmp_path, {"sha256": {"balance": "abc"}})


def test_blocks_conserve_capacity_and_refuse_delivery_week():
    calibration = nd.CLOCK - pd.Timedelta(days=7)
    generation = pd.Series(np.linspace(200, 980, len(calibration)), index=calibration)
    prices = pd.Series(np.linspace(-20, 100, len(calibration)), index=calibration)
    blocks = reservoir_curve(generation, prices, 1000)
    assert len(blocks) == 7
    assert sum(mw for mw, _ in blocks) == pytest.approx(1000)
    assert np.all(np.diff([price for _, price in blocks]) >= 0)
    assert blocks[-1] == pytest.approx((20, 100))
    for changed in (prices.iloc[:-1], prices.set_axis(nd.CLOCK), prices * np.nan):
        with pytest.raises(ValueError, match="prior-week"):
            reservoir_curve(generation, changed, 1000)
    with pytest.raises(ValueError, match="capacity"):
        reservoir_curve(generation, prices, 950)
    frame = pd.DataFrame({"NO4/B12/block0": [1.], "NO4/B12/block1": [2.], "FI/other": [4.]})
    assert original_dispatch(frame, ["FI/other", "NO4/B12"]).values.tolist() == [[4., 3.]]
    with pytest.raises(ValueError, match="offer"):
        original_dispatch(frame, ["NO4/B12"])


def test_median_case_preserves_other_offers_and_original(monkeypatch):
    def price_data(archive, timeline):
        assert timeline[-1] == nd.CLOCK[0] - pd.Timedelta(minutes=15)
        return {f"NO{i}": (pd.Series(float(i), index=timeline), 15, "test") for i in range(1, 6)}

    monkeypatch.setattr("euroenergy.nordic_replay._load_prices", price_data)
    offers = pd.DataFrame({"area": ["NO1", "NO2", "NO3", "NO4", "NO5", "NO4", "SE1"],
                           "country": ["NO"] * 6 + ["SE"],
                           "fuel": ["Hydro water reservoir"] * 5 + ["Onshore wind", "Hydro water reservoir"],
                           "price": [90.] * 7})
    data, medians = water_offers((None, offers, None, None, None, None), None)
    assert len(medians) == 5
    assert data[1].price.tolist() == [1, 2, 3, 4, 5, 90, 90]
    assert offers.price.eq(90).all()


def test_meter_capture_requires_complete_signed_directional_evidence(tmp_path, monkeypatch):
    def retrieve(url, params, timeout, allow_redirects):
        assert not allow_redirects
        assert params["documentType"] == "A11"
        assert params["periodStart"] == "202603230000" and params["periodEnd"] == "202603300000"
        mw = {nm.EIC["NO4"]: 20, nm.EIC["GB"]: 11}.get(params["out_Domain"], 3)
        body = f"""<doc><type>A11</type><TimeSeries>
            <out_Domain.mRID>{params["out_Domain"]}</out_Domain.mRID>
            <in_Domain.mRID>{params["in_Domain"]}</in_Domain.mRID>
            <quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name>
            <businessType>A66</businessType><curveType>A03</curveType>
            <Period><timeInterval><start>2026-03-23T00:00Z</start><end>2026-03-30T00:00Z</end></timeInterval>
            <resolution>PT15M</resolution><Point><position>1</position><quantity>{mw}</quantity></Point>
            </Period></TimeSeries></doc>"""
        return SimpleNamespace(status_code=200, content=body.encode())

    monkeypatch.setenv("ENTSOE_API_KEY", "synthetic-test-secret")
    monkeypatch.setattr("euroenergy.zonal_inputs.requests.get", retrieve)
    path = tmp_path / "valid"
    values = nm.acquire_external(path)
    assert values.shape == (672, 8)
    assert values["FI--NO4"].eq(-17).all()
    assert values["NO4--SE2"].eq(17).all()
    full_path = tmp_path / "with_gb"
    full = nm.acquire_external(full_path, include_gb=True)
    assert full[nm.GB].eq(8).all() and full[list(nm.EXTERNAL)].equals(values)
    with pytest.raises(ValueError, match="Incomplete A11"):
        nm._external(path, include_gb=True)
    (full_path / "A11-NO2-to-GB.xml").write_text("changed")
    with pytest.raises(ValueError, match="meter"):
        nm._external(full_path, include_gb=True)
    assert "synthetic-test-secret" not in (path / "source-receipt.json").read_text()
    with pytest.raises(FileExistsError):
        nm.acquire_external(path)
    (path / "A11-NO4-to-FI.xml").write_text("changed")
    with pytest.raises(ValueError, match="meter"):
        nm._external(path)


def test_meter_capture_records_access_failures_without_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("ENTSOE_API_KEY", "synthetic-test-secret")
    monkeypatch.setattr("euroenergy.zonal_inputs.requests.get",
                        lambda *a, **k: SimpleNamespace(status_code=503, content=b"outage"))
    path = tmp_path / "failed"
    with pytest.raises(ValueError, match="A11 response"):
        nm.acquire_external(path)
    receipt = (path / "source-receipt.json").read_text()
    assert "synthetic-test-secret" not in receipt
    assert receipt.count("HTTP 503") == 16
