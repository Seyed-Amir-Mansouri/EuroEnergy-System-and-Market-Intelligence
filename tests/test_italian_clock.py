import numpy as np
import pandas as pd
import pytest

from euroenergy.italian_clock import _requests, compare
from euroenergy.terna import _quarters


def test_repeated_hour_checks_both_occurrences_without_using_workbook_order():
    clock = pd.date_range("2026-10-25T00:00Z", periods=8, freq="15min")
    local = clock.tz_convert("Europe/Rome").tz_localize(None)
    frame = pd.DataFrame({"Date": local, "Bidding Zone": "North", "mw": range(8)})
    utc = pd.DataFrame({"North": range(8)}, index=clock)
    result = compare(frame.iloc[::-1], utc, "mw")["North"]
    assert result["repeated_quarters"] == 8 and result["maximum_unordered_difference_mw"] == 0
    assert compare(frame, utc + 1, "mw")["North"]["within_half_mw_all_repeated_quarters"] is False
    with pytest.raises(ValueError, match="multiplicity"):
        compare(frame.iloc[:-1], utc, "mw")
    with pytest.raises(ValueError, match="UTC offsets"):
        _quarters(frame, "Bidding Zone", "mw", {"North"}, clock)


def test_native_rome_month_requires_both_offsets_and_complete_grid():
    times = pd.date_range("2026-10-01", "2026-11-01", freq="15min", inclusive="left", tz="Europe/Rome")
    assert len(times) == 2980
    study = pd.date_range("2026-10-19T00:00Z", periods=672, freq="15min")
    frame = pd.DataFrame({"Date": times, "Bidding Zone": "North", "mw": np.arange(len(times))})
    output = _quarters(frame, "Bidding Zone", "mw", {"North"}, study)
    assert output.index.equals(study) and output.North.nunique() == 672
    with pytest.raises(ValueError, match="complete native"):
        _quarters(frame.iloc[1:].copy(), "Bidding Zone", "mw", {"North"}, study)


@pytest.mark.parametrize("forecast", [True, False])
def test_time_cross_checks_cover_only_the_seven_frozen_areas(forecast):
    queries = _requests(forecast)
    assert len(queries) == 7
    for query in queries.values():
        assert query["documentType"] == "A65" and query["processType"] == ("A01" if forecast else "A16")
        assert query["periodStart"] == "202610120000" and query["periodEnd"] == "202610260000"
