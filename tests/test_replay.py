from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from euroenergy.clearing import Market
from euroenergy.example import example
from euroenergy.grid import load_grid
from euroenergy.history import (
    GOSGEN_MARCH_NET_MWH,
    GOSGEN_NET_MW,
    GOSGEN_RESTART,
    OFFER_CASES,
    SWISS_MARCH_END,
    _gosgen_recovery_mw,
    _interpolate_load,
    _offer_segments,
    _series_frame,
    _swiss_auction_cutoffs,
    _swiss_lagged_profile,
    _transfer_limits,
)
from euroenergy.replay import _day_ahead_exchange_overrides, _quarter_hour, run_replay


def test_offline_case_separates_prices_and_resolves_congestion():
    result = example()
    assert result["prices_eur_per_mwh"] == {"A": 20, "B": 90}
    assert result["market_exchange_mw"] == {"A--B": 60}
    assert result["physical_flow_before_mw"]["B1--B2"] == pytest.approx(60)
    assert result["physical_flow_after_mw"]["B1--B2"] == pytest.approx(20)
    assert result["redispatch_after_mw"] == {"A1": -40, "B1": 0, "B2": 40}
    assert result["unserved_mw"] == 0


def test_inconsistent_fixed_trade_preserves_schedule_and_exposes_missing_supply():
    offers = pd.DataFrame({"area": ["A", "B"], "price": [20, 90]})
    border = pd.DataFrame({"origin": ["A"], "destination": ["B"]}, index=["A--B"])
    result = Market(["A", "B"], offers, border).clear([10, 100], [50, 100], [80], [80])
    assert result.exchanges["A--B"] == 80
    assert result.areas.loc["A", "unserved_mw"] == pytest.approx(10)
    assert result.areas.loc["A", "unmodelled_generation_mw"] == pytest.approx(30)
    assert result.areas.loc["B", "unmodelled_generation_mw"] == pytest.approx(0)
    assert result.areas.balance_residual_mw.abs().max() < 1e-8


def test_inflexible_offer_can_clear_negative_without_adding_capacity():
    index = pd.date_range("2026-03-16T00:00Z", periods=4, freq="15min")
    generation = pd.Series([50, 50, 60, 200], index=index)
    segments = list(_offer_segments(
        generation, index[:3], index[3:], "Nuclear", 18, OFFER_CASES["inflexible"],
    ))
    offers = pd.DataFrame({"area": ["A", "A"], "price": [segment[1] for segment in segments]})
    capacity = [segment[2] for segment in segments]
    assert capacity == pytest.approx([50, 16])
    borders = pd.DataFrame(columns=["origin", "destination"])
    market = Market(["A"], offers, borders)
    assert market.clear([40], capacity, [], []).areas.simulated_price_eur_per_mwh["A"] == -5
    assert market.clear([55], capacity, [], []).areas.simulated_price_eur_per_mwh["A"] == 18


def test_gosgen_recovery_starts_at_restart_and_matches_march_net_generation():
    timeline = pd.date_range(GOSGEN_RESTART - pd.Timedelta(hours=1), SWISS_MARCH_END, freq="15min", inclusive="left")
    recovered = _gosgen_recovery_mw(timeline)

    assert recovered.loc[recovered.index < GOSGEN_RESTART].eq(0).all()
    assert 0 < recovered.loc[GOSGEN_RESTART] < GOSGEN_NET_MW
    assert recovered.diff().dropna().min() >= -1e-8
    assert recovered.iloc[-1] == pytest.approx(GOSGEN_NET_MW)
    assert recovered.sum() / 4 == pytest.approx(GOSGEN_MARCH_NET_MWH)


def test_swiss_chronological_inputs_preserve_local_clock_at_dst():
    targets = pd.DatetimeIndex(["2026-03-29T10:00Z", "2026-03-30T10:00Z"])
    archived = pd.DataFrame({"Load": [100, 200]}, index=pd.DatetimeIndex(["2026-03-22T11:00Z", "2026-03-23T11:00Z"]))
    assert _swiss_lagged_profile(archived, targets, days=7).Load.tolist() == [100, 200]
    assert _swiss_auction_cutoffs(targets).equals(pd.DatetimeIndex(["2026-03-28T10:00Z", "2026-03-29T09:00Z"]))


def test_hourly_observations_expire_at_native_boundary():
    index = pd.date_range("2026-03-23T00:00Z", periods=13, freq="15min")
    record = {"unix_seconds": [int(index[i].timestamp()) for i in [0, 4, 12]]}
    frame, native = _series_frame(record, {"value": [7, 9, 15]}, index)
    assert native == 60
    assert frame.value.iloc[0:4].tolist() == [7] * 4
    assert frame.value.iloc[4:8].tolist() == [9] * 4
    assert frame.value.iloc[8:12].isna().all()
    assert frame.value.iloc[-1] == 15


def test_load_interpolation_keeps_large_and_unbounded_gaps_missing():
    index = pd.date_range("2026-03-23T00:00Z", periods=20, freq="15min")
    load = pd.Series(np.nan, index=index)
    load.iloc[[1, 3, 18]] = [20, 40, 100]
    interpolated = _interpolate_load(load)
    assert interpolated.iloc[2] == 30
    assert interpolated.iloc[4:18].isna().all()
    assert pd.isna(interpolated.iloc[0]) and pd.isna(interpolated.iloc[-1])


def test_directional_transfer_limits_use_observed_peaks_in_both_directions():
    history = pd.Series([-50.0, 100.0] * 48)
    assert _transfer_limits(history, 1000, directional=True) == (50, 100, "directional_pre_replay_trade_peaks")
    assert _transfer_limits(history, 1000) == (100, 100, "observed_pre_replay_trade_peak")
    assert _transfer_limits(history.iloc[:-1], 1000, directional=True)[:2] == (100, 100)
    assert _transfer_limits(history.clip(lower=0), 1000, directional=True)[:2] == (100, 100)
    assert _transfer_limits(history * 0, 1000, directional=True)[:2] == (300, 300)


@pytest.mark.parametrize(
    "start,end,expected", [("2026-03-29", "2026-03-30", 92), ("2026-10-25", "2026-10-26", 100)],
)
def test_local_delivery_day_retains_dst_boundaries(start, end, expected):
    a = pd.Timestamp(start, tz="Europe/Amsterdam").tz_convert("UTC")
    b = pd.Timestamp(end, tz="Europe/Amsterdam").tz_convert("UTC")
    index = pd.date_range(a, b, inclusive="left", freq="15min")
    assert len(index) == expected
    assert not index.has_duplicates


@pytest.mark.parametrize("value", ["2026-03-23 09:00", "2026-03-23T09:05Z", "2026-03-23T09:00+01:00"])
def test_replay_requires_aligned_explicit_utc(value):
    with pytest.raises(ValueError):
        _quarter_hour(value)


def test_day_ahead_exchange_overrides_validate_coverage_and_orientation(tmp_path):
    timeline = pd.date_range("2026-03-23T12:00Z", periods=2, freq="15min")
    border = pd.DataFrame({"origin": ["DE-LU"], "destination": ["NL"]}, index=["DE-LU--NL"])
    source = tmp_path / "dayahead.csv"
    heading = "utc_start,origin,destination,exchange_mw\n"
    forward = "2026-03-23T12:00Z,DE-LU,NL,10\n"
    reverse = "2026-03-23T12:15Z,NL,DE-LU,20\n"
    source.write_text(heading + forward + reverse, encoding="utf-8")
    values, receipt = _day_ahead_exchange_overrides(source, border, timeline)
    assert values.index.equals(timeline)
    assert values["DE-LU--NL"].tolist() == [10, -20]
    assert receipt["quarters_per_border"] == 2
    assert receipt["borders"] == ["DE-LU--NL"]
    source.write_text(heading + forward, encoding="utf-8")
    with pytest.raises(ValueError, match="every replay quarter"):
        _day_ahead_exchange_overrides(source, border, timeline)
    source.write_text(heading + forward + reverse + reverse.replace("NL,DE-LU,20", "DE-LU,NL,-20"), encoding="utf-8")
    with pytest.raises(ValueError, match="exactly one row"):
        _day_ahead_exchange_overrides(source, border, timeline)


@pytest.mark.parametrize("scheduled", [False, True])
def test_real_archive_replay_conserves_power(tmp_path, scheduled):
    root = Path("data")
    source_start, source_end = "2026-03-16T00:00Z", "2026-03-30T00:00Z"
    if not (root / "market" / "2026-03-16T0000Z_2026-03-30T0000Z" / "sources.json").exists():
        pytest.skip("Run the download command to enable the real-data test")
    replay_time = "2026-03-23T12:00Z"
    exchange_file = tmp_path / "dayahead.csv" if scheduled else None
    if exchange_file is not None:
        exchange_file.write_text("utc_start,origin,destination,exchange_mw\n2026-03-23T12:00Z,NL,DE-LU,250\n",
                                 encoding="utf-8")
    report = run_replay(
        root, tmp_path, source_start, source_end, replay_time, "2026-03-23T12:15Z", replay_time,
        day_ahead_exchanges=exchange_file,
    )
    if scheduled:
        exchanges = pd.read_csv(tmp_path / "border_exchanges.csv", index_col="border")
        conditioned = exchanges.loc["DE-LU--NL"]
        assert conditioned.simulated_exchange_mw == pytest.approx(-250)
        assert conditioned.fixed_trade
        assert conditioned.fixed_trade_source == "supplied_day_ahead"
        assert report["day_ahead_exchange_overrides"]["borders"] == ["DE-LU--NL"]
    else:
        assert "day_ahead_exchange_overrides" not in report
    assert report["replay_intervals"] == 1
    assert len(report["network_countries"]) == 36
    assert len(report["market_areas"]) >= 25
    assert report["matched_price_intervals"] >= 20
    assert 0 < report["same_area_price_intervals"] < report["matched_price_intervals"]
    assert report["matched_free_exchange_intervals"] > 0
    assert report["market_balance_max_abs_mw"] < 1e-6
    assert report["grid_balance_max_abs_mw"] < 1e-4
    assert report["constrained_overloaded_branches"] == 0
    grid = load_grid(root / "grid")
    flows = pd.read_csv(tmp_path / "grid_branches.csv", index_col="branch").constrained_flow_mw
    buses = pd.read_csv(tmp_path / "grid_redispatch.csv", index_col="bus_id")
    outflow = flows.groupby(grid.branches.bus0).sum().sub(
        flows.groupby(grid.branches.bus1).sum(), fill_value=0,
    ).reindex(buses.index, fill_value=0)
    injection = (
        buses.scheduled_injection_mw + buses.up_mw - buses.down_mw + buses.unserved_mw
        + buses.unmodelled_injection_mw - buses.unmodelled_withdrawal_mw
    )
    assert np.max(np.abs(outflow - injection)) < 1e-4
