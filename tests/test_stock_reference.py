import numpy as np
import pandas as pd
import pytest

from euroenergy import stock_reference as stock
from euroenergy.planning_identity import REGISTRY, read_identity
from euroenergy.stock_validation import HARD, PENALTY, TARGET, _compare, _score, _seasonal


def test_nve_uses_electricity_areas_consistent_with_capacity_and_iso_week(monkeypatch):
    identity = read_identity(REGISTRY)
    assert identity["bidding_zone_to_node"]["NO5"] == "NOS3"
    assert identity["bidding_zone_to_node"]["NO3"] == "NOM1"
    definitions = [{"omrnr": i, "omrType": "EL", "navn": f"NO {i}"} for i in range(1, 6)]
    records = [{"omrnr": i, "omrType": "EL", "iso_aar": d.isocalendar().year, "iso_uke": d.isocalendar().week,
                "dato_Id": d.date().isoformat(), "kapasitet_TWh": 10., "fylling_TWh": i, "fyllingsgrad": i / 10}
               for d in pd.date_range("1995-01-02", "2025-12-28", freq="W-SUN") for i in range(1, 6)]
    records[0].update(fylling_TWh=10.1, fyllingsgrad=1.01)
    source = {"HentOmråder": [{"elspot": definitions}], "HentOffentligData": records}
    monkeypatch.setattr(stock, "_nve_data", lambda _, name: source[name])
    history = stock.norwegian_history(None, identity)
    assert history.shape == (1617, 5)
    assert history["NO1"].max() == 1.01 and history["NO5"].eq(.5).all()
    checks = [{"week_number": week, "model_source_reservoir_min_fraction": .4} for week in (51, 52, 53)]
    seasonal = _seasonal(history, checks)
    assert len(seasonal[51]["NO3"]["years_below_minimum"]) == 31
    assert seasonal[51]["NO5"]["years_below_minimum"] == []
    assert seasonal[53]["NO5"]["years"] == 5
    for change in ({"iso_uke": 25}, {"fyllingsgrad": 1.}, {"omrnr": 0}):
        old = records[0]
        records[0] = old | change
        with pytest.raises(ValueError, match="Invalid NVE"):
            stock.norwegian_history(None, identity)
        records[0] = old
    records.append(records[0])
    with pytest.raises(ValueError, match="duplicate"):
        stock.norwegian_history(None, identity)
    records.pop()
    records.pop()
    with pytest.raises(ValueError, match="Incomplete"):
        stock.norwegian_history(None, identity)


@pytest.mark.parametrize("year,days", [(2040, 366), (2041, 365)])
def test_reserve_schedule_retains_daily_clock_and_caps_on_effective_maximum(year, days):
    config = {"profiles": {"p": {"maximum_energy_mwh": {stock.STORE: 45.}}},
              "storage": {stock.STORE: {"energy_mwh": 100.}},
              "phases": [{"from_utc": "2040-01-01T00:00Z", "profiles_by_month": ["p"] * 12}]}
    history = pd.DataFrame({"NO3": .25, "NO5": .5},
                           index=pd.date_range("1995-01-02", "2025-12-28", freq="W-SUN"))
    start, stop = pd.Timestamp(f"{year}-03-01T00:00Z"), pd.Timestamp(f"{year}-04-03T00:00Z")
    before, info = stock.target_curve(config, history, start, stop, "NO3")
    after, corrected = stock.target_curve(config, history, start, stop, "NO5")
    assert len(before) == len(after) == days * 96
    assert info["capped"] == 0 and corrected["capped"] == 33
    indices = np.flatnonzero(after)
    assert np.array_equal(indices, (start.dayofyear + np.arange(33)) * 96 - 1)
    assert (after[indices] == 45.).all() and (before[indices] == 25.).all()
    with pytest.raises(ValueError, match="one NVE"):
        stock.target_curve(config, history.iloc[52:], start, stop, "NO5")


def test_only_nos3_targets_can_change_and_openings_must_match():
    blocks = [{k: np.zeros((96, 2)) for k in (*HARD, TARGET, PENALTY, "initial_mwh")} for _ in range(3)]
    for i, block in enumerate(blocks[1:]):
        block[TARGET][-1, 0] = 50. + i
        block[PENALTY][-1, 0] = 30.
    assert _compare(blocks, 0, True, {}).sum() == 1.
    for field in ("initial_mwh", "demand", TARGET, PENALTY):
        blocks[2][field][-1, 1] = 10.
        with pytest.raises(ValueError, match="outside"):
            _compare(blocks, 0, True, {})
        blocks[2][field][-1, 1] = 0.
    blocks[2][TARGET][0, 0] = 8.
    with pytest.raises(ValueError, match="reserve close"):
        _compare(blocks, 0, True, {})


def test_native_load_price_error_is_distinct_from_nos3():
    results = _score({"demand": np.array([[1., 3., 1.], [0., 0., 2.]]),
                      "price": np.array([[40., 80., 15.], [40., 60., 55.]])},
                     {"EU": [0, 1], "NOS3": [2]}, {"EU": np.array([50.]), "NOS3": np.array([20.])},
                     {"EU": np.array([8.])}, np.array([0, 0]))
    assert results == {"native_areas": 1, "eu27_native_load_mwh": 4.,
                       "eu27_mae_eur_per_mwh": 10., "nos3_mae_eur_per_mwh": 20.}
