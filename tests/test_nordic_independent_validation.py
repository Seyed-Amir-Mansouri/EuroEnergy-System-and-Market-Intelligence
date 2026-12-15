import numpy as np
import pandas as pd
import pytest

from euroenergy.nordic_archive import study_clock
from euroenergy.nordic_independent_validation import _physical
from euroenergy.nordic_meter_panel import requests_for
from euroenergy.nordic_plan import norwegian_archive, read_nordic_plan
from euroenergy.nordic_replay import measured_swedish_demand, reservoir_curve


@pytest.mark.parametrize("window", ["august", "october"])
def test_meter_queries_and_calibration_are_separate(window):
    plan = read_nordic_plan()
    clock = study_clock(window)
    queries = requests_for(window)
    assert len(queries) == 24
    for border in plan["validation"]["meter_quarters_utc"]:
        a, b = border.split("--")
        for source, target in ((a, b), (b, a)):
            q = queries[f"A11-{source}-to-{target}"]
            assert q["documentType"] == "A11" and q["periodStart"] == clock[0].strftime("%Y%m%d%H%M")
            assert q["periodEnd"] == (clock[-1] + pd.Timedelta(minutes=15)).strftime("%Y%m%d%H%M")
    earlier = pd.Series(10., index=clock - pd.Timedelta(days=7))
    assert reservoir_curve(earlier, earlier, 12, window=window)
    with pytest.raises(ValueError, match="prior-week"):
        reservoir_curve(earlier, earlier.set_axis(clock), 12, window=window)
    with pytest.raises(ValueError, match="frozen"):
        requests_for("march")


def test_swedish_alternative_requires_national_identity_and_exact_window():
    areas = pd.DataFrame(10., index=study_clock("august"), columns=["SE1", "SE2", "SE3", "SE4"])
    observed = areas.copy()
    observed["SE3"] -= 1
    observed["SE4"] += 1
    (changed,), evidence = measured_swedish_demand((areas,), observed, window="august")
    assert changed.equals(observed) and evidence["reallocated_mwh"] == 168
    observed.iloc[0, 0] += 0.000002
    with pytest.raises(ValueError, match="national load changed"):
        measured_swedish_demand((areas,), observed, window="august")
    with pytest.raises(ValueError, match="Incomplete"):
        measured_swedish_demand((areas,), areas, window="october")


def test_hourly_observations_require_all_four_retained_quarters_and_matched_projections():
    clock = study_clock("october")[-8:]
    meters = pd.DataFrame({"NO2--NO5": [1., 1., 1., np.nan, 2., 2., 2., 2.]}, index=clock)
    hourly = pd.DataFrame({"west": [3., 1.], "east": [1., 2.]}, index=clock[::4])
    flows = pd.DataFrame({"NO2--NO5": [1., np.nan, 1., 1., 1., 1., 1., 1.], "DK1--DK2": 1.}, index=clock)
    retained = pd.Series(True, index=clock)
    score = _physical(meters, hourly, flows, retained)
    assert score["quarterly"]["count"] == 6 and score["quarterly"]["mae"] == pytest.approx(4/6)
    assert score["great_belt"]["west"]["mae"] == 1
    retained.iloc[0] = False
    score = _physical(meters, hourly, flows, retained)
    assert score["quarterly"]["count"] == 5
    assert score["great_belt"]["west"]["count"] == 1 and score["great_belt"]["west"]["mae"] == 0
    assert score["great_belt"]["east"]["mae"] == 1


def test_norwegian_retry_must_match_known_vintages(tmp_path):
    assert norwegian_archive(tmp_path, "august") == tmp_path / "no"
    for folder in ("no", "no-retry-1"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "source-receipt.json").write_text("{}")
    with pytest.raises(ValueError, match="retry receipts"):
        norwegian_archive(tmp_path, "august")
    assert norwegian_archive(tmp_path, "october") == tmp_path / "no"
