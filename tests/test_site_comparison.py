import pandas as pd
import pytest

from euroenergy.scorecard import OBSERVED
from euroenergy.site_comparison import Battery, run_site_comparison


def test_site_comparison_respects_connection_and_storage_limits_at_negative_prices(tmp_path):
    start, end = "2026-03-23T00:00Z", "2026-03-23T01:00Z"
    periods = pd.date_range(start, end, freq="15min", inclusive="left")
    replay = tmp_path / "replay"
    replay.mkdir()
    pd.DataFrame({
        "utc_start": periods, "observed_zone": "ES", "geography_match": "same_area", "native_minutes": 15,
        "source_license": "fixture", OBSERVED: [-100, 25, 100, -25],
    }).to_csv(replay / "price_comparison.csv", index=False)
    solar = pd.DataFrame({
        "utc_start": periods, "available_solar_mw": [0, 4, 0, 0],
        "import_limit_mw": 0.0, "export_limit_mw": 1.0,
        "import_tariff_eur_per_mwh": 10.0, "export_tariff_eur_per_mwh": 5.0,
    })
    profiles = tmp_path / "profiles.csv"
    pd.concat([solar.assign(site="limited"), solar.assign(
        site="flexible", import_limit_mw=1.0, export_limit_mw=2.0,
    )]).to_csv(profiles, index=False)
    out = tmp_path / "out"
    battery = Battery(1.0, 0.25, charge_efficiency=1.0, discharge_efficiency=1.0, discharge_cost_eur_per_mwh=0)

    report = run_site_comparison(replay, profiles, out, "ES", start, end, battery)

    assert report["intervals"] == 4
    results = pd.read_csv(out / "site_comparison.csv").set_index(["site", "design"])
    assert results.at[("limited", "solar"), "operating_margin_eur"] == pytest.approx(5.0)
    assert results.at[("limited", "solar_plus_battery"), "operating_margin_eur"] == pytest.approx(28.75)
    assert results.at[("flexible", "solar_plus_battery"), "operating_margin_eur"] == pytest.approx(56.25)
    assert results.at[("flexible", "solar_plus_battery"), "grid_import_mwh"] == pytest.approx(0.25)
    intervals = pd.read_csv(out / "site_dispatch.csv")
    assert (intervals.export_mw <= intervals.export_limit_mw + 1e-8).all()
    assert (intervals.grid_import_mw <= intervals.import_limit_mw + 1e-8).all()
    assert (intervals.grid_import_mw * intervals.export_mw).abs().max() < 1e-8
    assert intervals.groupby(["site", "design"]).end_soc_mwh.last().abs().max() < 1e-8
