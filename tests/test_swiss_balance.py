from datetime import datetime

import pandas as pd
import pytest

from euroenergy.swiss_balance import (
    EXPORT_COLUMNS,
    IMPORT_COLUMNS,
    SWISSGRID_GENERATION,
    SWISSGRID_LOAD,
    _read_swissgrid_balance,
    run_swiss_input_sensitivity,
)


def test_swiss_metered_balance_converts_local_quarter_hour_energy_to_mw(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    path = tmp_path / "metered.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Zeitreihen0h15"
    fields = [SWISSGRID_LOAD, SWISSGRID_GENERATION, *EXPORT_COLUMNS, *IMPORT_COLUMNS]
    sheet.append([None, *[f"German\n{field}" for field in fields]])
    sheet.append(["Zeitstempel", *(["kWh"] * len(fields))])
    sheet.append([datetime(2026, 3, 29, 1, 45), 25_000, 30_000, 5_000, 0, 0, 0, 0, 0, 0, 0])
    sheet.append([datetime(2026, 3, 29, 3, 0), 25_000, 20_000, 0, 0, 0, 0, 0, 5_000, 0, 0])
    workbook.save(path)

    timeline = pd.date_range("2026-03-29T00:45Z", periods=2, freq="15min", name="utc_start")
    result = _read_swissgrid_balance(path, timeline)

    assert result.swissgrid_load_mw.tolist() == [100, 100]
    assert result.swissgrid_generation_mw.tolist() == [120, 80]
    assert result.swissgrid_workbook_net_export_mw.tolist() == [20, -20]


def test_swiss_input_sensitivity_uses_common_pairs_and_counts_added_shortfalls(tmp_path):
    timestamps = pd.date_range("2026-03-23T00:00Z", periods=4, freq="15min")
    balance = pd.DataFrame({
        "utc_start": timestamps, "archived_load_mw": [120, 100, 120, 120],
        "archived_scheduled_net_export_mw": 0, "replay_shortfall_mw": [20, 0, 20, 20],
        "swissgrid_load_mw": [110, 110, 110, None], "swissgrid_generation_mw": [112, 90, 112, 112],
        "diagnostic_interval": [False, False, True, False],
    })
    balance.to_csv(tmp_path / "swissgrid_balance_comparison.csv", index=False)
    schedule = balance.rename(columns={
        "archived_load_mw": "demand_mw", "archived_scheduled_net_export_mw": "archived_net_export_mw",
        "replay_shortfall_mw": "unserved_mw",
    }).assign(available_mw=100, swissgrid_net_export_mw=[5, 0, 5, 5])
    schedule.to_csv(tmp_path / "swissgrid_shortfall_comparison.csv", index=False)

    result = run_swiss_input_sensitivity(tmp_path)

    assert result["matched_nondiagnostic_intervals"] == 2
    assert result["diagnostic_intervals"] == 1
    assert result["missing_input_intervals"] == 1
    original = result["cases_by_schedule"]["archived_schedule"]
    assert original["metered_generation_floor"]["shortfall_mwh"] == pytest.approx(2)
    assert original["both_metered_inputs"] == {
        "shortfall_intervals": 1, "shortfall_mwh": 2.5, "shortfalls_removed": 1, "shortfalls_added": 1,
    }
    intraday = result["cases_by_schedule"]["swissgrid_intraday_schedule"]
    assert intraday["both_metered_inputs"]["shortfall_mwh"] == pytest.approx(3.25)

    schedule.loc[0, "archived_net_export_mw"] = 1
    schedule.to_csv(tmp_path / "swissgrid_shortfall_comparison.csv", index=False)
    with pytest.raises(ValueError, match="disagree on archived_scheduled_net_export_mw"):
        run_swiss_input_sensitivity(tmp_path)
