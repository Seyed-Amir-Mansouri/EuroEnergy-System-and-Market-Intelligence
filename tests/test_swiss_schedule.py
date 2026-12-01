import pandas as pd
import pytest

from euroenergy.swiss_schedule import SWISSGRID_BORDER_COLUMNS, SWISSGRID_TOTAL, run_swiss_schedule_audit


def test_swiss_audit_aligns_local_clock_and_requires_all_four_borders(tmp_path):
    timestamp = pd.date_range("2026-03-29T00:45Z", periods=3, freq="15min")
    csv = tmp_path / "swissgrid.csv"
    pd.DataFrame({
        "Date Time": ["29.03.2026 01:45", "29.03.2026 03:00", "29.03.2026 03:15"],
        **dict(zip(SWISSGRID_BORDER_COLUMNS, [[-20, None, -20], [0, 0, 0], [20, 20, 30], [0, 0, 0]], strict=True)),
        SWISSGRID_TOTAL: [0, None, 10],
    }).to_csv(csv, sep=";", encoding="utf-8-sig", index=False)
    pd.DataFrame({
        "area": "CH", "utc_start": timestamp, "demand_mw": 95,
        "unserved_mw": 5, "diagnostic_interval": [False, False, True],
    }).to_csv(tmp_path / "zonal_clearing.csv", index=False)
    pd.DataFrame({
        "border": list(SWISSGRID_BORDER_COLUMNS.values()) * 3,
        "origin": ["AT", "CH", "CH", "CH"] * 3,
        "destination": ["CH", "DE-LU", "FR", "IT"] * 3,
        "utc_start": timestamp.repeat(4), "fixed_trade": True,
        "simulated_exchange_mw": [20, 0, 30, 0] * 3,
    }).to_csv(tmp_path / "border_exchanges.csv", index=False)
    pd.DataFrame({"area": "CH", "utc_start": timestamp, "available_mw": 100}).to_csv(
        tmp_path / "generation_dispatch.csv", index=False,
    )

    result = run_swiss_schedule_audit(csv, tmp_path)

    assert result["complete_swissgrid_intervals"] == 2
    assert result["nondiagnostic_matched_intervals"] == 1
    assert result["shortfalls_removed"] == 1
    assert result["archived_shortfall_mwh"] == pytest.approx(1.25)
    assert result["swissgrid_shortfall_mwh"] == 0
    assert result["borders"]["AT--CH"]["maximum_absolute_difference_mw"] == 0
    assert result["borders"]["CH--FR"]["maximum_absolute_difference_mw"] == 10
