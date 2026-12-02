import json

import pandas as pd

from euroenergy.scorecard import OBSERVED, RECONSTRUCTION
from euroenergy.transfer_audit import run_transfer_audit


def test_transfer_audit_scores_the_intersection_and_identifies_spare_capacity(tmp_path):
    stamps = pd.date_range("2026-03-20T00:00Z", periods=2, freq="15min")
    areas = pd.DataFrame({
        "utc_start": stamps.repeat(2), "model_market_area": ["AT", "CZ"] * 2,
        "geography_match": "same_area", "native_minutes": 15, "diagnostic_interval": False,
        OBSERVED: [40, 50] * 2, RECONSTRUCTION: [45, 45] * 2,
    })
    border = pd.DataFrame({
        "utc_start": stamps, "border": "AT--CZ", "origin": "AT", "destination": "CZ",
        "fixed_trade": False, "simulated_exchange_mw": 20, "observed_exchange_mw": 40,
        "lower_mw": -100, "upper_mw": 100,
    })
    reference, experiment = tmp_path / "reference", tmp_path / "experiment"
    for path, case in ((reference, "symmetric_peak"), (experiment, "directional_peak")):
        path.mkdir()
        (path / "summary.json").write_text(json.dumps({
            "start": "2026-03-20T00:00Z", "end_exclusive": "2026-03-20T00:30Z",
            "offer_case": "reference", "transfer_case": case,
        }), encoding="utf-8")
    areas.to_csv(reference / "price_comparison.csv", index=False)
    border.to_csv(reference / "border_exchanges.csv", index=False)
    areas.assign(**{
        RECONSTRUCTION: [40, 50] * 2, "diagnostic_interval": [False, False, True, True],
    }).to_csv(experiment / "price_comparison.csv", index=False)
    border.assign(simulated_exchange_mw=30, upper_mw=30).to_csv(experiment / "border_exchanges.csv", index=False)

    report = run_transfer_audit(reference, experiment, tmp_path / "audit")

    assert report["eligible_before_matching"] == {"reference": 2, "experiment": 1}
    old, new = (report["case_metrics"][case] for case in ("reference", "experiment"))
    assert old["common_quarter_hours"] == new["common_quarter_hours"] == 1
    assert old["spread_mae_eur_per_mwh"] == 10
    assert old["observed_separated_with_modelled_spare_capacity_and_no_modelled_spread"] == 1
    assert new["direction_hits"] == new["limit_touch_quarter_hours"] == 1
    assert new["spread_mae_eur_per_mwh"] == 0
    assert new["exchange_mae_mw"] == 10
