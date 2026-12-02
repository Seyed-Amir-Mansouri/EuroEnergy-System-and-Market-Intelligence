import json

import pandas as pd
import pytest

from euroenergy.day_ahead import run_day_ahead_forecast


START = "2026-03-23T12:00Z"
END = "2026-03-23T12:15Z"
CUTOFF = "2026-03-22T11:00Z"
AUCTION_CLOSE = "2026-03-22T12:00Z"


@pytest.fixture
def forecast_inputs(tmp_path):
    market = {
        "available_at_utc": "2026-03-20T00:00Z",
        "areas": ["A", "B"],
        "offers": {"a": "A", "b": "B"},
        "corridors": {"A--B": ["A", "B"]},
    }
    (tmp_path / "market.json").write_text(json.dumps(market), encoding="utf-8")
    (tmp_path / "demand.csv").write_text(
        "utc_start,available_at_utc,area,demand_mw\n"
        f"{START},2026-03-22T09:00Z,A,10\n"
        f"{START},{CUTOFF},A,20\n"
        f"{START},{CUTOFF},B,80\n"
        f"{START},2026-03-22T11:01Z,B,20\n",
        encoding="utf-8",
    )
    (tmp_path / "offers.csv").write_text(
        "utc_start,available_at_utc,offer,available_mw,offer_eur_per_mwh\n"
        f"{START},{CUTOFF},a,120,20\n"
        f"{START},{CUTOFF},b,100,90\n"
        f"{START},2026-03-22T11:01Z,b,100,30\n",
        encoding="utf-8",
    )
    (tmp_path / "corridors.csv").write_text(
        "utc_start,available_at_utc,border,lower_mw,upper_mw\n"
        f"{START},{CUTOFF},A--B,-60,60\n"
        f"{START},2026-03-22T11:01Z,A--B,-100,100\n",
        encoding="utf-8",
    )
    return tmp_path


def test_price_dispatch_and_exchange_only_use_inputs_available_at_cutoff(forecast_inputs):
    target = forecast_inputs / "output"
    summary = run_day_ahead_forecast(forecast_inputs, target, START, END, CUTOFF, AUCTION_CLOSE)
    prices = pd.read_csv(target / "day_ahead_prices.csv", index_col="area")
    dispatch = pd.read_csv(target / "day_ahead_dispatch.csv", index_col="offer")
    exchanges = pd.read_csv(target / "day_ahead_exchanges.csv", index_col="border")

    assert summary["intervals"] == 1
    assert summary["diagnostic_intervals"] == 0
    assert prices.demand_mw.to_dict() == {"A": 20, "B": 80}
    assert prices.forecast_price_eur_per_mwh.to_dict() == {"A": 20, "B": 90}
    assert dispatch.generation_mw.to_dict() == {"a": 80, "b": 20}
    assert exchanges.exchange_mw.to_dict() == {"A--B": 60}
    assert all(pd.to_datetime(frame.available_at_utc, utc=True).le(pd.Timestamp(CUTOFF)).all()
               for frame in (prices, dispatch, exchanges))


def test_future_only_row_cannot_fill_missing_pre_auction_offer(forecast_inputs):
    path = forecast_inputs / "offers.csv"
    path.write_text(path.read_text().replace(f"{START},{CUTOFF},b,100,90\n", ""), encoding="utf-8")
    target = forecast_inputs / "output"
    with pytest.raises(ValueError, match=r"offers.csv lacks 1 pre-cutoff inputs"):
        run_day_ahead_forecast(forecast_inputs, target, START, END, CUTOFF, AUCTION_CLOSE)
    assert not target.exists()


def test_tied_vintages_are_rejected(forecast_inputs):
    path = forecast_inputs / "demand.csv"
    with path.open("a", encoding="utf-8") as file:
        file.write(f"{START},{CUTOFF},B,200\n")
    with pytest.raises(ValueError, match="tied latest vintages"):
        run_day_ahead_forecast(forecast_inputs, forecast_inputs / "output", START, END, CUTOFF, AUCTION_CLOSE)


def test_after_auction_cutoff_is_rejected(forecast_inputs):
    with pytest.raises(ValueError, match="forecast cutoff before the auction close"):
        run_day_ahead_forecast(forecast_inputs, forecast_inputs / "output", START, END,
                               "2026-03-22T12:01Z", AUCTION_CLOSE)


def test_market_without_corridors_clears_and_writes_empty_exchange_table(forecast_inputs):
    metadata = forecast_inputs / "market.json"
    market = json.loads(metadata.read_text(encoding="utf-8"))
    market["corridors"] = {}
    metadata.write_text(json.dumps(market), encoding="utf-8")
    (forecast_inputs / "corridors.csv").write_text(
        "utc_start,available_at_utc,border,lower_mw,upper_mw\n", encoding="utf-8",
    )
    target = forecast_inputs / "output"
    summary = run_day_ahead_forecast(forecast_inputs, target, START, END, CUTOFF, AUCTION_CLOSE)

    assert summary["corridors"] == 0
    assert pd.read_csv(target / "day_ahead_exchanges.csv").empty
