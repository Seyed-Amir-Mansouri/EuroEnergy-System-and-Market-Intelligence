import json

import pandas as pd
import pytest

from euroenergy.day_ahead import run_day_ahead_forecast, run_forecast_archive
from euroenergy.forecast_preflight import run_forecast_preflight
from euroenergy.grid import Grid
from euroenergy.scenario_grid import run_forecast_grid_check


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
    path = forecast_inputs / "demand.csv"
    load = pd.read_csv(path)
    load.assign(
        source_ref="example", published_at_utc=load.available_at_utc, revision_id=[1, 2, 1, 2], native_minutes=15,
    ).to_csv(path, index=False)
    summary = run_day_ahead_forecast(forecast_inputs, target, START, END, CUTOFF, AUCTION_CLOSE)
    prices = pd.read_csv(target / "day_ahead_prices.csv", index_col="area")
    dispatch = pd.read_csv(target / "day_ahead_dispatch.csv", index_col="offer")
    exchanges = pd.read_csv(target / "day_ahead_exchanges.csv", index_col="border")

    assert summary["intervals"] == 1
    assert summary["diagnostic_intervals"] == 0
    assert prices.demand_mw.to_dict() == {"A": 20, "B": 80}
    assert prices.revision_id.to_dict() == {"A": 2, "B": 1}
    assert summary["versioned_input_tables"] == ["demand.csv"]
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


def test_unit_outage_limit_constrains_dispatch_in_forecast_archive(forecast_inputs):
    cap_path = forecast_inputs / "caps.csv"
    cap_path.write_text(
        "utc_start,available_at_utc,offer,area,unit_capacity_mw\n"
        f"{START},{CUTOFF},a,A,40\n"
        f"{START},2026-03-22T11:01Z,a,A,120\n"
        f"{START},{CUTOFF},unused,B,10\n", encoding="utf-8",
    )
    calendar = forecast_inputs / "calendar.csv"
    calendar.write_text(
        "start_utc,end_utc,as_of_utc,auction_close_utc,inputs,unit_availability\n"
        f"{START},{END},{CUTOFF},{AUCTION_CLOSE},.,{cap_path.name}\n", encoding="utf-8",
    )
    output = forecast_inputs / "output"
    summary = run_forecast_archive(calendar, output)
    caps = pd.read_csv(output / "forecast_unit_availability.csv")
    dispatch = pd.read_csv(output / "forecast_dispatch.csv", index_col="offer")
    prices = pd.read_csv(output / "forecasts.csv", index_col="area")

    assert summary["daily"][0]["unit_availability"] == {"units": 1, "constrained_offer_intervals": 1}
    assert summary["daily"][0]["source_sha256"]["unit_availability.csv"]
    assert dispatch.generation_mw.to_dict() == {"a": 40, "b": 60}
    assert prices.forecast_price_eur_per_mwh.to_dict() == {"A": 90, "B": 90}
    assert caps[["offer", "offered_mw", "effective_available_mw"]].values.tolist() == [["a", 120, 40]]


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


def test_forecast_archive_preserves_gate_and_source_provenance(forecast_inputs):
    supply_path = forecast_inputs / "offers.csv"
    supply = pd.read_csv(supply_path)
    supply.assign(source_ref="test-source", published_at_utc=supply.available_at_utc,
                  revision_id=["001", "001", "002"], native_minutes=15).to_csv(supply_path, index=False)
    path = forecast_inputs / "calendar.csv"
    path.write_text(
        "start_utc,end_utc,as_of_utc,auction_close_utc,inputs\n"
        f"{START},{END},{CUTOFF},{AUCTION_CLOSE},.\n",
        encoding="utf-8",
    )
    target = forecast_inputs / "output"
    summary = run_forecast_archive(path, target)
    prices = pd.read_csv(target / "forecasts.csv")
    dispatch = pd.read_csv(target / "forecast_dispatch.csv", dtype={"revision_id": "string"})
    trade = pd.read_csv(target / "forecast_exchanges.csv")
    assert pd.to_datetime(prices.as_of_utc, utc=True).eq(pd.Timestamp(CUTOFF)).all()
    assert summary["daily"][0]["source_sha256"]["offers.csv"]
    assert summary["area_intervals"] == 2
    assert prices.forecast_price_eur_per_mwh.tolist() == [20, 90]
    assert dispatch.revision_id.tolist() == ["001", "001"]
    assert dispatch.generation_mw.tolist() == [80, 20]
    assert pd.to_datetime(dispatch.as_of_utc, utc=True).eq(pd.Timestamp(CUTOFF)).all()
    assert trade.exchange_mw.tolist() == [60]
    assert summary["exports"] == ["forecast_dispatch.csv", "forecast_exchanges.csv", "forecasts.csv"]


def test_forecast_grid_uses_matching_pre_auction_dispatch(forecast_inputs, monkeypatch):
    forecast = forecast_inputs / "forecast"
    output = forecast_inputs / "grid-check"
    run_day_ahead_forecast(forecast_inputs, forecast, START, END, CUTOFF, AUCTION_CLOSE)
    buses = pd.DataFrame({
        "country": ["A", "B"], "area": ["A", "B"], "voltage": 220,
        "x": [0.0, 1.0], "y": 0.0, "is_ac": True,
    }, index=pd.Index([1, 2], name="bus_id"))
    branches = pd.DataFrame({
        "bus0": [1], "bus1": [2], "kind": ["lines"], "rating_mw": [40.0], "susceptance_mw": [1000.0],
    }, index=pd.Index(["crossing"], name="branch"))
    monkeypatch.setattr("euroenergy.scenario_grid.load_grid", lambda _: Grid(buses, branches, {}))

    report = run_forecast_grid_check(forecast, forecast_inputs, output)
    assert pd.Timestamp(report["as_of_utc"]) == pd.Timestamp(CUTOFF)
    assert report["overloaded_branch_intervals_before_redispatch"] == 1
    assert report["overloaded_branch_intervals_after_redispatch"] == 0
    assert report["redispatch_up_mwh"] == pytest.approx(5)
    assert report["redispatch_down_mwh"] == pytest.approx(5)
    result = pd.read_csv(output / "grid_branches.csv.gz").iloc[0]
    assert result.unconstrained_flow_mw == pytest.approx(60)
    assert result.constrained_flow_mw == pytest.approx(40)

    dispatch = forecast / "day_ahead_dispatch.csv"
    dispatch.write_bytes(dispatch.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="dispatch.csv does not match the forecast manifest"):
        run_forecast_grid_check(forecast, forecast_inputs, output)


def test_forecast_preflight_checks_price_and_auction_availability(forecast_inputs):
    calendar, prices, output = (forecast_inputs / name for name in ("calendar.csv", "prices.csv", "preflight.json"))
    calendar.write_text(
        "start_utc,end_utc,as_of_utc,auction_close_utc,inputs\n"
        f"{START},{END},{CUTOFF},{AUCTION_CLOSE},.\n",
        encoding="utf-8",
    )
    targets = pd.Timestamp(START) - pd.to_timedelta([7, 1, 0], unit="D")
    revisions = pd.DataFrame({
        "utc_start": targets, "area": "A", "observed_price_eur_per_mwh": [40, 50, 60],
        "available_at_utc": ["2026-03-15T12:15Z", "2026-03-21T12:15Z", "2026-03-22T12:15Z"],
    })
    revisions.to_csv(prices, index=False)
    args = (calendar, prices, output, START, END)
    report = run_forecast_preflight(*args, area="A", min_lead_minutes=60)
    assert report["ready"], report["issues"]

    evaluation = forecast_inputs / "evaluation.csv"
    missing_outcome_report = run_forecast_preflight(*args, area="A", min_lead_minutes=60, evaluation_path=evaluation)
    assert not missing_outcome_report["ready"]
    assert missing_outcome_report["evaluation_price_intervals"] == 0
    assert any(str(evaluation) in issue for issue in missing_outcome_report["issues"])

    features = forecast_inputs / "features.csv"
    weather = pd.DataFrame({
        "utc_start": [START], "area": ["A"], "value": [20.0], "native_minutes": [15],
        "feature": ["wind"], "source_ref": ["test-weather"], "revision_id": ["1"],
        "available_at_utc": ["2026-03-22T11:01Z"], "published_at_utc": [CUTOFF],
    })
    weather.to_csv(features, index=False)
    delayed_weather = run_forecast_preflight(*args, area="A", min_lead_minutes=60, evaluation_path=evaluation,
                                             feature_archive=features)
    assert not delayed_weather["ready"]
    assert delayed_weather["archived_feature_coverage"]["missing_by_feature"] == {"wind": 1}
    assert delayed_weather["evaluation_price_intervals"] is None
    assert all(str(evaluation) not in issue for issue in delayed_weather["issues"])
    weather["available_at_utc"] = CUTOFF
    weather.to_csv(features, index=False)
    assert run_forecast_preflight(*args, area="A", min_lead_minutes=60, feature_archive=features)["ready"]

    revisions.loc[0, "available_at_utc"] = "2026-03-22T11:01Z"
    revisions.loc[2, "available_at_utc"] = "2026-03-22T11:59Z"
    revisions.to_csv(prices, index=False)
    report = run_forecast_preflight(*args, area="A", min_lead_minutes=60, evaluation_path=evaluation)
    assert not report["ready"]
    assert report["missing_lag_intervals"] == {"previous_day": 0, "previous_week": 1}
    assert report["evaluation_price_intervals"] is None
    assert all(str(evaluation) not in issue for issue in report["issues"])
    assert any("predate auction closure" in issue for issue in report["issues"])

    report = run_forecast_preflight(*args, area="A", min_lead_minutes=61)
    assert report["calendar_intervals"] == 0
    assert report["first_missing_calendar_intervals"] == ["2026-03-23T12:00:00+00:00"]

    demand = forecast_inputs / "demand.csv"
    demand.write_text(demand.read_text().replace(f"{START},{CUTOFF},B,80\n", ""), encoding="utf-8")
    report = run_forecast_preflight(*args, area="A", min_lead_minutes=60)
    assert report["calendar_intervals"] == 0
    assert any("demand.csv lacks 1 pre-cutoff inputs" in issue for issue in report["issues"])


def test_preflight_seals_evaluation_until_validation_price_labels_are_eligible(tmp_path, monkeypatch):
    start = pd.Timestamp("2026-03-22T00:00Z")
    selection = pd.Timestamp("2026-03-24T00:00Z")
    holdout = pd.Timestamp("2026-03-26T00:00Z")
    end = pd.Timestamp("2026-03-27T00:00Z")
    deliveries = pd.date_range(start, end, freq="15min", inclusive="left")
    auction = deliveries.floor("d") - pd.Timedelta(hours=12)
    keys = pd.DataFrame({
        "area": pd.Series("A", index=range(len(deliveries)), dtype="string"), "utc_start": deliveries,
        "as_of_utc": auction - pd.Timedelta(hours=1), "auction_close_utc": auction,
    })
    keys.loc[keys.utc_start.eq(holdout), "as_of_utc"] = pd.Timestamp("2026-03-25T09:00Z")
    monkeypatch.setattr("euroenergy.forecast_preflight._calendar_keys", lambda *_: keys)
    history = pd.date_range(start - pd.Timedelta(days=7), end, freq="15min", inclusive="left")
    revisions = pd.DataFrame({"area": "A", "utc_start": history,
                              "available_at_utc": history.floor("d") - pd.Timedelta(hours=11),
                              "observed_price_eur_per_mwh": 50.0})
    changed = revisions.utc_start.eq(pd.Timestamp("2026-03-25T10:00Z"))
    revisions.loc[changed, "available_at_utc"] = pd.Timestamp("2026-03-25T10:00Z")
    prices = tmp_path / "revisions.csv"
    revisions.to_csv(prices, index=False)
    args = (tmp_path / "calendar.csv", prices, tmp_path / "report.json", start, end)
    assert run_forecast_preflight(*args, area="A")["ready"]

    evaluation = tmp_path / "sealed.csv"
    report = run_forecast_preflight(*args, area="A", evaluation_path=evaluation,
                                    selection_start=selection, holdout_start=holdout)
    coverage = report["pre_holdout_model_selection"]
    assert coverage["initial_training_price_intervals"] == 192
    assert coverage["validation_price_intervals"] == 191
    assert coverage["validation_labels_available_as_of_utc"] == "2026-03-25T09:00:00+00:00"
    assert report["evaluation_price_intervals"] is None
    assert not report["ready"]
    assert all(str(evaluation) not in issue for issue in report["issues"])

    revisions.loc[changed, "available_at_utc"] = pd.Timestamp("2026-03-25T08:00Z")
    revisions.to_csv(prices, index=False)
    verified = run_forecast_preflight(*args, area="A", selection_start=selection, holdout_start=holdout)
    assert verified["ready"]
    assert verified["pre_holdout_model_selection"]["validation_price_intervals"] == 192
