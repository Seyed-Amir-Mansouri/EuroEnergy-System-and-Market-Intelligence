import json

import pandas as pd
import pytest

from euroenergy.scarcity import run_scarcity_audit
from euroenergy.sources import market_folder


def test_scarcity_audit_preserves_imports_and_combines_offer_tranches(tmp_path):
    first, last = "2026-03-16T00:00Z", "2026-03-30T00:00Z"
    delivery = pd.date_range("2026-03-23T00:00Z", periods=2, freq="15min")
    (tmp_path / "summary.json").write_text(json.dumps({
        "start": delivery[0].isoformat(), "end_exclusive": "2026-03-23T00:30Z",
        "calibration_start": first, "input_archive_end_exclusive": last,
    }), encoding="utf-8")
    pd.DataFrame({
        "area": "CH", "utc_start": delivery, "demand_mw": [90, 130],
        "unserved_mw": [20, 20], "diagnostic_interval": False, "simulated_price_eur_per_mwh": 4000,
    }).to_csv(tmp_path / "zonal_clearing.csv", index=False)
    pd.DataFrame({
        "origin": "AT", "destination": "CH", "utc_start": delivery,
        "simulated_exchange_mw": [-30, 10], "fixed_trade": True,
    }).to_csv(tmp_path / "border_exchanges.csv", index=False)
    pd.DataFrame({
        "area": "CH", "country": "CH", "fuel": "Nuclear",
        "utc_start": delivery.repeat(2), "available_mw": [8, 92, 8, 92],
    }).to_csv(tmp_path / "generation_dispatch.csv", index=False)
    archive = market_folder(tmp_path, first, last) / "public_power"
    archive.mkdir(parents=True)
    (archive / "CH.json").write_text(json.dumps({
        "unix_seconds": [int(stamp.timestamp()) for stamp in delivery],
        "production_types": [{"name": "Nuclear", "data": [115, 123]}],
    }), encoding="utf-8")

    result = run_scarcity_audit(tmp_path, tmp_path, first, last, ["CH"])["areas"]["CH"]

    assert result["scarcity_pairs"] == 2
    assert result["modelled_unserved_mwh"] == pytest.approx(10)
    assert result["pairs_resolved_without_positive_fixed_net_exports"] == 1
    assert result["pairs_resolved_with_reported_generation_floor"] == 1
    assert result["pairs_resolved_with_both_adjustments"] == 2
    detail = pd.read_csv(tmp_path / "scarcity_audit.csv")
    assert detail.net_export_mw.tolist() == [30, -10]
    assert detail.reported_nuclear_excess_mw.tolist() == [15, 23]
