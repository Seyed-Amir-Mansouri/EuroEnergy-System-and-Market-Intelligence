import numpy as np
import pandas as pd
import pytest

from euroenergy.replay_integrity import _check_dispatch, _metrics


TIMES = pd.date_range("2026-03-23T00:00Z", periods=2, freq="15min")
SUMMARY = {"market_areas": ["NO1", "NO2"], "market_corridors": 1,
           "market_unmodelled_balance_mwh": .25, "market_unserved_mwh": 0.}


def _exports(folder):
    pd.DataFrame({
        "utc_start": list(TIMES)*2, "area": ["NO1"]*2+["NO2"]*2,
        "demand_mw": [12., 11., 4., 4.], "unserved_mw": 0.,
        "unmodelled_generation_mw": 0., "unmodelled_absorption_mw": [0., 1., 0., 0.],
        "balance_residual_mw": 0., "diagnostic_interval": [False, True]*2,
    }).to_csv(folder / "zonal_clearing.csv", index=False)
    pd.DataFrame({
        "utc_start": TIMES, "area": "NO1", "offer": "hydro", "country": "NO", "fuel": "Hydro water reservoir",
        "generation_mw": 16., "available_mw": 20.,
    }).to_csv(folder / "generation_dispatch.csv", index=False)
    pd.DataFrame({
        "utc_start": TIMES, "origin": "NO1", "destination": "NO2", "border": "NO1--NO2",
        "simulated_exchange_mw": 4., "lower_mw": -4., "upper_mw": 4., "fixed_trade": False,
        "fixed_trade_source": None, "observed_exchange_mw": [2., np.nan],
    }).to_csv(folder / "border_exchanges.csv", index=False)


def test_balance_requires_generation_and_net_import_and_separates_missing_measurements(tmp_path):
    _exports(tmp_path)
    facts, generation, trades, measured = _check_dispatch(tmp_path, SUMMARY, TIMES)
    assert facts["artificial_absorption_mwh"] == .25 and facts["max_abs_recomputed_balance_mw"] == 0
    assert facts["free_trade_quarters_without_observations"] == 1
    assert generation.shape == trades.shape == (2, 1)
    assert _metrics(trades, measured, pd.Series(True, index=TIMES)) == {"count": 1, "mae_mw": 2., "bias_mw": 2.}
    assert _metrics(trades, measured, pd.Series([False, True], index=TIMES)) is None


@pytest.mark.parametrize("file,field,value,reason", [
    ("generation_dispatch", "generation_mw", 16.1, "energy balance"),
    ("generation_dispatch", "available_mw", 15., "bounds"),
    ("generation_dispatch", "area", "NO2", "stable keys"),
    ("border_exchanges", "upper_mw", 3., "bounds"),
    ("border_exchanges", "fixed_trade_source", "observed", "Fixed trade"),
    ("border_exchanges", "observed_exchange_mw", np.inf, "inventory"),
    ("zonal_clearing", "diagnostic_interval", True, "diagnostic flags"),
    ("zonal_clearing", "utc_start", TIMES[1].isoformat(), "stable keys"),
])
def test_export_tampering_invalidates_the_comparison(tmp_path, file, field, value, reason):
    _exports(tmp_path)
    path = tmp_path / (file+".csv")
    frame = pd.read_csv(path, dtype={"fixed_trade_source": "string"})
    frame.loc[0, field] = value
    frame.to_csv(path, index=False)
    with pytest.raises(ValueError, match=reason):
        _check_dispatch(tmp_path, SUMMARY, TIMES)
