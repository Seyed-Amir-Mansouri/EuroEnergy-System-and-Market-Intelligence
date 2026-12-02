from datetime import datetime

import pandas as pd
import pytest

from euroenergy.swiss_balance import (
    EXPORT_COLUMNS,
    IMPORT_COLUMNS,
    SWISSGRID_GENERATION,
    SWISSGRID_LOAD,
    _read_swissgrid_balance,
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
