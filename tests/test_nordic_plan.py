import pandas as pd
import pytest

from euroenergy.independent_prices import _requests
from euroenergy.nordic_plan import (
    INHERITED_PLAN, NORDIC_PLAN, _validate_windows, configurations, read_nordic_plan,
)
from euroenergy.nordic_replay import CASES
from euroenergy.validation_plan import read_plan


def test_nordic_controls_and_march_configurations_are_fixed():
    plan = read_nordic_plan()
    assert list(plan["cases"]) == ["national-eur", "joint"]
    assert plan["reference"] == "joint"
    assert [len(plan[key]) for key in ("observed_zones", "internal_spreads", "commercial_corridors")] == [38, 17, 27]
    cases = configurations(plan)
    assert cases == tuple(f"{demand}/{case}" for demand in ("settlement_shares", "observed_load") for case in CASES)
    assert len(set(cases)) == 18
    assert plan["design"]["reference"] in cases
    assert set(plan["design"]["hypotheses"].values()) < set(cases)
    assert len(set(plan["validation"]["meter_quarters_utc"])) == 12


def test_deadlines_and_local_clock_change():
    plan = read_nordic_plan()
    assert list(plan["windows"]) == ["august", "october"]
    for name, window in plan["windows"].items():
        clock = pd.date_range(window["start"], window["end_exclusive"], freq="15min", inclusive="left")
        assert len(clock) == 672 and clock.is_unique
        local = clock.tz_convert("Europe/Stockholm")
        if name == "october":
            assert (local.day == 25).sum() == 100
    for kind, count in (("prices", 76), ("italian-capacity", 32)):
        requests = list(_requests(plan, kind))
        assert len({(n, z) for n, z, _ in requests}) == len(requests) == count
        assert {(n, q["periodStart"], q["periodEnd"]) for n, _, q in requests} == {
            ("august", "202608170000", "202608310000"), ("october", "202610120000", "202610260000"),
        }


@pytest.mark.parametrize("start, conflict", [
    ("2026-03-30", "march_rehearsal"), ("2026-04-06", "DE-LU holdout"),
    ("2026-07-13", "july"), ("2026-08-31", "august"), ("2026-11-09", "november"),
])
def test_protected_dates_include_local_first_evening_and_both_calibrations(start, conflict):
    plan = read_nordic_plan()
    for i, key in enumerate(("calibration_start", "start", "end_exclusive")):
        plan["windows"]["october"][key] = (pd.Timestamp(start, tz="UTC") + pd.Timedelta(weeks=i-1)).isoformat()
    with pytest.raises(ValueError, match=conflict):
        _validate_windows(plan, read_plan(INHERITED_PLAN))


def test_each_design_rejects_changes_and_substitution(tmp_path):
    copy = tmp_path / "study.json"
    copy.write_bytes(NORDIC_PLAN.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert read_nordic_plan(copy) == read_nordic_plan()
    with pytest.raises(ValueError, match="frozen"):
        read_plan(copy)
    with pytest.raises(ValueError, match="frozen"):
        read_nordic_plan(inherited_path=copy)
    copy.write_bytes(copy.read_bytes().replace(b"observed_load", b"settlement_shares"))
    with pytest.raises(ValueError, match="frozen"):
        read_nordic_plan(copy)
