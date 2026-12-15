from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import pandas as pd
import pytest

from euroenergy import independent_inputs, terna
from euroenergy.independent_panel import IndependentPanel, PLAN, _block, _inventory, _select_window
from euroenergy.replay import run_replay
from euroenergy.validation_plan import read_plan
from scripts.run_independent_replay import settings


def _period(points, field="price.amount", cadence="PT15M"):
    body = "".join(f"<Point><position>{i}</position><{field}>{v}</{field}></Point>" for i, v in points)
    return ElementTree.fromstring(f"""<Period><timeInterval>
        <start>2026-07-06T00:00Z</start><end>2026-07-06T01:00Z</end>
        </timeInterval><resolution>{cadence}</resolution>{body}</Period>""")


def test_native_blocks_have_no_carry_between_periods():
    period = _period([(1, -3), (3, 5)])
    prices = _block(period, "A03", "price.amount")
    assert prices.tolist() == [-3, -3, 5, 5]
    assert prices.index[-1] == pd.Timestamp("2026-07-06T00:45Z")
    with pytest.raises(ValueError, match="Incomplete"):
        _block(period, "A01", "price.amount")
    values = _block(_period(list(enumerate(range(4), 1))), "A01", "price.amount")
    assert values.tolist() == list(range(4))
    with pytest.raises(ValueError, match="Negative"):
        _block(_period([(1, -3)], "quantity"), "A03", "quantity")
    with pytest.raises(ValueError, match="native delivery"):
        _block(_period([(1, 0)], cadence="PT60M"), "A03", "price.amount")


@pytest.mark.parametrize("points", [[], [(2, 1)], [(1, 2), (1, 4)], [(1, 1), (5, 4)], [(1, "NaN")]])
def test_bad_variable_curve(points):
    with pytest.raises(ValueError):
        _block(_period(points), "A03", "price.amount")


def test_forecast_window_and_shifted_windows_rejected_before_source_access(tmp_path):
    with pytest.raises(ValueError, match="July or November"):
        run_replay(tmp_path, tmp_path / "out", "2026-04-06T00:00Z", "2026-05-11T00:00Z",
                   "2026-04-13T00:00Z", "2026-05-11T00:00Z", independent_inputs=True)
    assert not list(tmp_path.iterdir())
    plan = read_plan(PLAN)
    times = pd.date_range("2026-06-29T00:00Z", freq="15min", periods=1344)
    assert _select_window(plan, times, times[672]) == "july"
    with pytest.raises(ValueError):
        _select_window(plan, times[1:], times[672])
    path = tmp_path / "inventory.json"
    path.write_text("{}")
    with pytest.raises(ValueError, match="inventory"):
        _inventory(path)


def test_calibration_excludes_every_study_price():
    times = pd.date_range("2026-06-29T00:00Z", freq="15min", periods=1344)
    prices = pd.DataFrame({"SE1": range(len(times))}, index=times)
    panel = IndependentPanel("july", times[672], prices, pd.DataFrame(), {})
    calibration = panel.price_series(calibration=True)["SE1"][0]
    assert calibration.index.equals(times[:672])
    calibration.iloc[0] = 100
    assert panel.price_series(calibration=False)["SE1"][0].equals(prices.SE1)
    assert prices.SE1.iloc[0] == 0


def test_independent_runner_separates_national_and_regional_inputs():
    root = Path("data")
    baseline, joint, sensitivity = (settings(root, "july", name)
                                     for name in ("national-eur", "joint", "sweden-italy"))
    assert set(baseline) == {"independent_inputs", "bus_country_assignments"}
    assert "italian_load" not in joint and sensitivity["italian_load"] == "market"
    assert len(joint["settlement_markets"]) == 2 and len(sensitivity["settlement_markets"]) == 1
    assert joint["zone_registry"].name == "NO.json" and "zone_registry" not in sensitivity


def test_dated_terna_join_uses_rome_calendar(monkeypatch):
    def workbook(root, name, month):
        return pd.DataFrame({"Date": [f"2026-{month:02d}-01"]}), {"month": month}

    monkeypatch.setattr(terna, "_workbook", workbook)
    times = pd.date_range("2026-06-30T21:45Z", periods=2, freq="15min")
    frame, receipt = terna._monthly_data(None, "TotalLoad", times)
    assert len(frame) == 2 and list(receipt["monthly_sources"]) == ["2026-06", "2026-07"]
    with pytest.raises(ValueError, match="uninterrupted"):
        terna._months(times.insert(0, times[0]))
    assert terna._months(times + pd.Timedelta(days=40)) == [8]
    assert terna._months(times + pd.Timedelta(days=70)) == [9]
    with pytest.raises(ValueError, match="outside"):
        terna._months(pd.date_range("2026-12-01T00:00Z", periods=2, freq="15min"))


def test_hourly_danish_load_requires_correct_area_and_complete_native_clock():
    from euroenergy.bidding_zones import BIDDING_ZONE_EIC
    from euroenergy.danish_replay import TIMES, _load, november_denmark

    raw = f"""<GL_MarketDocument><type>A65</type><process.processType>A16</process.processType>
      <TimeSeries><businessType>A04</businessType>
      <outBiddingZone_Domain.mRID>{BIDDING_ZONE_EIC["DK1"]}</outBiddingZone_Domain.mRID>
      <quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>A03</curveType>
      <Period><timeInterval><start>2026-11-02T00:00Z</start><end>2026-11-02T02:00Z</end></timeInterval>
      <resolution>PT60M</resolution><Point><position>1</position><quantity>20</quantity></Point>
      </Period></TimeSeries></GL_MarketDocument>""".encode()
    hours = TIMES[:8:4]
    assert _load(raw, "DK1", hours).tolist() == [20, 20]
    with pytest.raises(ValueError, match="area"):
        _load(raw, "DK2", hours)
    with pytest.raises(ValueError, match="hours"):
        _load(raw, "DK1", hours[:1])
    with pytest.raises(ValueError, match="unit"):
        _load(raw.replace(b"MAW", b"MWH"), "DK1", hours)
    with pytest.raises(ValueError, match="November"):
        november_denmark(None, None, TIMES - pd.Timedelta(days=119))


def test_endpoint_spacing_applies_only_to_uncached_requests(tmp_path, monkeypatch):
    folder = tmp_path / "public_power"
    folder.mkdir()
    (folder / "cached").touch()
    items = [SimpleNamespace(path=folder / name, md5=None) for name in ("x", "cached", "y")]
    delays = []
    monkeypatch.setattr(independent_inputs, "time", SimpleNamespace(monotonic=lambda: 10, sleep=delays.append))
    monkeypatch.setattr(independent_inputs, "download", lambda item: item.path.name)
    assert independent_inputs._collect(items) == ["x", "cached", "y"]
    assert delays == [0, 31]
