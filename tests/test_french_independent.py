import numpy as np
import pandas as pd
import pytest

from euroenergy.french_archive import SERIES
from euroenergy.french_geography import REGIONS
from euroenergy.french_independent import CASES, PRIMARY, improvements, read_arrays, score
from euroenergy.french_observations import BATTERY, LOAD
from euroenergy.french_spatial import FUELS, _calibration
from euroenergy.french_window_data import InvalidConsumption, NATIONAL_FIELDS, _read_frame
from euroenergy.french_windows import FINGERPRINT, PLAN, period, windows
from euroenergy.source_contract import RTE_FIELDS, source, summarize
from euroenergy.sources import _sha256


def test_frozen_plan_rejects_replacement_weeks_and_product_mixing(tmp_path):
    changed = tmp_path / "plan.json"
    changed.write_text(PLAN.read_text().replace("2026-06-08", "2026-06-09"))
    with pytest.raises(ValueError, match="frozen"):
        windows(changed)
    for window, product in [("february", "meter"), ("july", "national"), ("june", "price")]:
        with pytest.raises(ValueError):
            period(window, product)
    for w in windows():
        a, b = period(w, "calibration")
        start, end = period(w, "evaluation")
        assert b == start and b - a == end - start == pd.Timedelta(days=7)


def _rows(clock):
    paris = clock.tz_convert("Europe/Paris")
    return pd.DataFrame({"date_heure": clock.astype(str), "nature": "Données consolidées",
                         "date": paris.strftime("%Y-%m-%d"), "heure": paris.strftime("%H:%M")})


def test_national_generation_uses_native_half_hours_and_no_forecast_rows():
    start, end = period("june", "national")
    clock = pd.date_range(start, end, freq="15min", inclusive="left")
    data = _rows(clock).assign(perimetre="France")
    data[NATIONAL_FIELDS] = ""
    data.loc[::2, NATIONAL_FIELDS] = "2"
    data.loc[::2, "pompage"] = "-1"
    result = _read_frame(data, start, end, True)
    assert result.index.equals(clock[::2]) and result.thermique.eq(6).all()
    for pos, col, value in [(1, LOAD, "123"), (0, "heure", "07:00"), (0, LOAD, "0"), (0, "gaz", "-1"),
                            (2, "pompage", "1"), (2, "perimetre", "Corsica"), (0, "nature", "forecast")]:
        altered = data.copy()
        altered.loc[pos, col] = value
        with pytest.raises(ValueError):
            _read_frame(altered, start, end, True)


def test_native_regional_rejection_keeps_exact_failed_interval():
    start, end = period("august", "calibration")
    clock = pd.date_range(start, end, freq="30min", inclusive="left")
    rows = _rows(clock.repeat(12))
    rows["code_insee_region"] = rows["libelle_region"] = np.tile(REGIONS, len(clock))
    rows[[*RTE_FIELDS, *BATTERY]] = "0"
    rows[LOAD] = "20"
    assert len(_read_frame(rows, start, end, False)) == 4032
    for altered in (rows.iloc[1:], pd.concat([rows, rows.iloc[:1]])):
        with pytest.raises(ValueError):
            _read_frame(altered, start, end, False)
    rows.loc[0, LOAD] = "0"
    rows.loc[0, "ech_physiques"] = "-22"
    with pytest.raises(InvalidConsumption) as error:
        _read_frame(rows, start, end, False)
    assert error.value.failures == [{"utc": start.isoformat(), "region": "11", "load_mw": 0., "balance_mw": -22.}]


def test_frozen_regional_observations_cannot_be_promoted_to_inputs():
    start, end = period("july", "evaluation")
    row = source("rte_consommation", SERIES, "validation_only", ["FR"], "b"*64, "Etalab",
                 insee_region="11", series_id="11/consommation", native_minutes=30, french_window="july",
                 purpose="evaluation", plan_sha256=FINGERPRINT, availability_basis="retrospective_capture",
                 available_at_utc="2026-12-15T00:00Z", delivery_start_utc=start.isoformat(),
                 delivery_end_exclusive_utc=end.isoformat())
    assert summarize([row])["forecast_eligible_records"] == 0
    for change in ({"usage": "historical_reconstruction"}, {"french_window": "june"}, {"plan_sha256": "a"*64},
                   {"purpose": "calibration"}, {"insee_region": "FR"}, {"native_minutes": 15}):
        with pytest.raises(ValueError):
            summarize([{**row, **change}])


def test_half_hour_profiles_require_preceding_week_and_full_clock():
    calibration = pd.date_range(*period("february", "calibration"), freq="30min", inclusive="left")
    clock = pd.date_range(*period("february", "evaluation"), freq="30min", inclusive="left")
    prior = pd.DataFrame(1., index=pd.MultiIndex.from_product([calibration, REGIONS]), columns=[LOAD, *FUELS])
    _, shares = _calibration(prior, clock)
    assert shares.shape == (336, 12) and np.allclose(shares, 1/12)
    for shifted in (clock.shift(1), clock.shift(336), clock[:-1], clock.tz_localize(None)):
        with pytest.raises(ValueError):
            _calibration(prior, shifted)


def test_pair_quarters_by_time_preserve_pumping_and_physical_import_sign():
    clock = pd.date_range(*period("july", "evaluation"), freq="15min", inclusive="left")
    buses = pd.DataFrame({"region": list(REGIONS) + [None]})
    actual = pd.DataFrame(0., index=pd.MultiIndex.from_product([clock[::2], REGIONS]), columns=RTE_FIELDS)
    actual[LOAD], actual["pompage"], actual["thermique"], actual["ech_physiques"] = 4., -1., 8., -3.
    demand = np.full((672, len(buses)), 3.)
    demand[1::2] = 5.
    demand[:, -1] = 100.
    data = score((demand, np.full_like(demand, 8.)), buses, clock, actual)
    assert [data[k]["mae_mw"] for k in (*PRIMARY, "load_with_pumping")] == [0, 0, 1, 1]
    assert data["net_import"]["bias_mw"] == -1 and data["within_5mw_balance_pairs"] == 4032
    assert not any(improvements(dict.fromkeys(CASES, data)).values())
    with pytest.raises(ValueError):
        score((demand, demand), buses, clock, actual.iloc[:-1])


def test_array_checks_hash_clock_bus_ids_and_flexibility(tmp_path):
    clock = pd.date_range("2026-06-08", periods=336, freq="30min", tz="UTC")
    path = tmp_path / "arrays.npz"
    np.savez_compressed(path, bus_ids=["a"], utc_start_ns=clock.as_unit("ns").asi8,
                        load_mw=np.ones((336, 1)), generation_mw=np.zeros((336, 1)))
    digest = _sha256(path)
    assert len(read_arrays(path, digest, ["a"], clock, grid=False)) == 2
    for key, buses, time, grid in [(digest, ["b"], clock, False), (digest, ["a"], clock, True),
                                   (digest, ["a"], clock.shift(1), False), ("0"*64, ["a"], clock, False)]:
        with pytest.raises(ValueError):
            read_arrays(path, key, buses, time, grid=grid)
