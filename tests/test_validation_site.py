import numpy as np
import pandas as pd
import pytest

from euroenergy.site_comparison import Battery, _dispatch_case
from scripts.validation_site import reconcile


@pytest.fixture
def example():
    index = pd.date_range("2026-03-23", periods=5, freq="15min", tz="UTC")
    prices = pd.Series([50, -20, 10, 100, 50], index=index)
    profile = pd.DataFrame(dict(available_solar_mw=[1, 0, 3, 0, 0], import_limit_mw=1.,
                                export_limit_mw=2., import_tariff_eur_per_mwh=5.,
                                export_tariff_eur_per_mwh=1.), index=index)
    battery = Battery(1., 1.)
    rows, summary = _dispatch_case(profile, prices.to_numpy(), battery)
    summary["design"] = "solar_plus_battery"
    return rows, profile, prices, battery, summary, {"power_or_energy": 1e-5, "eur": .01}


def test_site_cashflow_and_energy_reconstruction(example):
    reconcile(*example)
    example[4]["operating_margin_eur"] += .02
    with pytest.raises(ValueError, match="operating_margin"):
        reconcile(*example)


@pytest.mark.parametrize("field", ["market_purchases_eur", "grid_tariff_eur", "battery_discharge_cost_eur",
                                   "unused_solar_mw", "solar_charge_mw", "grid_import_mw", "end_soc_mwh",
                                   "export_mw", "export_limit_mw", "battery_discharge_mw"])
def test_dispatch_and_settlement_edits_are_rejected(example, field):
    rows = example[0]
    rows.loc[rows.index[0], field] += 1
    with pytest.raises(ValueError):
        reconcile(*example)


def test_missing_or_nonfinite_interval_cannot_pass(example):
    rows, *rest = example
    with pytest.raises(ValueError):
        reconcile(rows.iloc[:-1], *rest)
    rows.loc[rows.index[0], "grid_import_mw"] = np.nan
    with pytest.raises(ValueError):
        reconcile(rows, *rest)
