import json
from io import BytesIO
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pytest

from euroenergy.scenario_compare import compare_scenarios


def _archive(root, areas, price, unserved, absorption, start="2035-01-01T00:00Z"):
    root.mkdir()
    boundaries = pd.date_range(start, periods=3, freq="D")
    (root / "summary.json").write_text(json.dumps({
        "name": root.name, "scenario_sha256": root.name, "start": start,
        "end_exclusive": boundaries[-1].isoformat(), "intervals": 192, "solved_windows": 1,
        "areas": areas, "market_artificial_balance_intervals": 2, "export_format": "window_archive_v1",
    }), encoding="utf-8")
    (root / "window_index.csv").write_text(
        "utc_start,intervals,window\n" + "".join(f"{day.isoformat()},96,1\n" for day in boundaries[:-1]),
        encoding="utf-8",
    )
    memory = BytesIO()
    np.savez(memory, price=price, unserved=unserved, unmodelled_absorption_mw=absorption,
             unmodelled_generation_mw=np.zeros_like(unserved))
    with ZipFile(root / "scenario_windows.zip", "w") as archive:
        archive.writestr("windows/1.npz", memory.getvalue())


def test_scenario_comparison_matches_areas_and_filters_common_quarters(tmp_path):
    baseline, candidate, output = (tmp_path / name for name in ("baseline", "candidate", "comparison"))
    before_price = np.tile([10., 20.], (96, 1))
    after_price = np.tile([23., 15.], (96, 1))
    unserved = np.zeros_like(after_price)
    absorption = np.zeros_like(before_price)
    unserved[1, 1] = 4.
    absorption[2, 1] = 8.
    after_price[1:3] = 9000.
    _archive(baseline, ["A", "B"], before_price, np.zeros_like(before_price), absorption)
    _archive(candidate, ["B", "A"], after_price, unserved, np.zeros_like(after_price))

    result = compare_scenarios(baseline, candidate, output, start="2035-01-01T00:15Z", end="2035-01-02T00:45Z")
    areas = pd.read_csv(output / "scenario_area_comparison.csv").set_index("area")

    assert result["quarters"] == 98
    assert result["paired_clean_quarters"] == 94
    assert result["mean_absolute_clean_price_change_eur_per_mwh"] == 4.
    assert areas.mean_clean_price_change_eur_per_mwh.to_dict() == {"A": 5., "B": 3.}
    assert areas.candidate_unserved_mwh.to_dict() == {"A": 2., "B": 0.}
    assert areas.baseline_unmodelled_absorption_mwh.to_dict() == {"A": 0., "B": 4.}


def test_scenario_comparison_matches_rebased_windows_by_utc_delivery(tmp_path):
    baseline, candidate, output = (tmp_path / name for name in ("baseline", "candidate", "comparison"))
    price = np.arange(96, dtype=float)[:, None]
    zeros = np.zeros_like(price)
    unserved = zeros.copy()
    unserved[94, 0] = 4.
    absorption = zeros.copy()
    absorption[1, 0] = 8.
    _archive(baseline, ["A"], price, zeros, absorption)
    _archive(candidate, ["A"], price + 100., unserved, zeros, start="2035-01-01T00:30Z")

    with pytest.raises(ValueError, match="Specify both comparison bounds"):
        compare_scenarios(baseline, candidate, output)
    with pytest.raises(ValueError, match="within both scenario archives"):
        compare_scenarios(baseline, candidate, output, start="2035-01-01T00:00Z", end="2035-01-02T01:00Z")
    result = compare_scenarios(baseline, candidate, output, start="2035-01-01T23:45Z", end="2035-01-02T01:00Z")
    assert result["quarters"] == 5
    assert result["paired_clean_quarters"] == 3
    assert result["mean_absolute_clean_price_change_eur_per_mwh"] == 98.
    assert result["candidate"]["unserved_mwh"] == 1.
    assert result["baseline"]["unmodelled_absorption_mwh"] == 2.
