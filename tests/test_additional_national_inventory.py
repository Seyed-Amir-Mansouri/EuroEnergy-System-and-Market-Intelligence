import numpy as np
import pandas as pd
import pytest

from euroenergy import british_demand_check as gb
from euroenergy.british_audit import partial_evidence
from euroenergy.german_swedish_exchange import RECEIPTS, requests_for
from euroenergy.national_contract import identity
from euroenergy.national_observations import britain
from euroenergy.national_periods import additional_periods, clock, periods
from euroenergy.source_contract import summarize


def test_new_reporter_windows_are_separate_from_previous_archives_and_forecast_delivery():
    assert set(additional_periods()) == {"winter_trade", "summer_trade", "may", "late_november"}
    assert set(periods(routing=True)).isdisjoint(additional_periods())
    assert len(set(RECEIPTS.values())) == 11
    for name in additional_periods():
        times = clock(name)
        assert len(times) == 1344
        assert times[0] >= pd.Timestamp("2026-05-10T22:00Z") or times[-1] < pd.Timestamp("2026-04-12T22:00Z")
        requests = requests_for(name)
        assert len(requests) == 4 and {q["documentType"] for q in requests.values()} == {"A09", "A11"}
        for q in requests.values():
            assert q["periodStart"] == times[0].strftime("%Y%m%d%H%M")
            assert q["periodEnd"] == (times[-1]+pd.Timedelta(minutes=15)).strftime("%Y%m%d%H%M")
        with pytest.raises(ValueError):
            identity(name, "price/DE-LU.json", "price")


def test_initial_demand_keeps_national_values_and_validates_both_clocks():
    times = pd.date_range("2026-11-16T00:00Z", periods=2, freq="30min")
    rows = [dict(initialDemandOutturn=101+i, initialTransmissionSystemDemandOutturn=111+i,
                 startTime=t.isoformat(), publishTime=(t+pd.Timedelta(minutes=30)).isoformat(),
                 settlementPeriod=i+1, settlementDate="2026-11-16") for i, t in enumerate(times)]
    values, _ = gb.initial_demand(rows, times)
    assert list(values) == [101, 102]
    for change in ({"settlementPeriod": 1}, {"startTime": times[0].isoformat()}, {"initialDemandOutturn": np.nan},
                   {"publishTime": times[0].isoformat()}, {"publishTime": "2026-11-16T01:00"}):
        with pytest.raises(ValueError):
            gb.initial_demand([rows[0], rows[1] | change], times)


def test_demand_overlap_separates_source_difference_from_unobserved_half_hours():
    stamps = pd.date_range("2026-11-24T23:00Z", periods=4, freq="30min")
    original = pd.Series([20., 25., np.nan, np.nan], index=stamps)
    repeat = original.dropna().astype(int)
    alternative = pd.Series([19., 28., 21., 23.], index=stamps)
    result = gb.compare(original, repeat, alternative)
    assert result["indo_only_mwh"] == 22 and result["mean_indo_minus_neso_mw"] == 1
    assert result["mae_mw"] == 2 and result["observed_neso_half_hours"] == 2
    assert result["missing_neso_utc"] == [["2026-11-25T00:00:00+00:00", "2026-11-25T01:00:00+00:00"]]
    with pytest.raises(ValueError):
        gb.compare(original, repeat+1, alternative)
    with pytest.raises(ValueError):
        gb.compare(original, repeat, alternative.iloc[:-1])


def test_audited_partial_neso_source_preserves_its_mask_and_cannot_silently_fill_it():
    native = clock("late_november")[::2]
    meta = identity("late_november", "gb/demand.json", "ND")
    file = dict(source_id="gb/demand.json", native_minutes=30, geography="GB", reuse="review_provider_terms",
                unit="MW", url=meta["provider"], parameters=meta["parameters"], sha256="d"*64, status="available",
                local_file_time_utc="2026-12-01T10:00Z", missing_native_starts=[t.isoformat() for t in native[432:]])
    raw = {"result": {"records": [dict(SETTLEMENT_DATE=t.strftime("%Y-%m-%d"), SETTLEMENT_PERIOD=i%48+1, ND=10)
                                   for i, t in enumerate(native[:432])]}}
    rows, values, _ = britain("late_november", "a"*64, file, raw)
    assert summarize(rows)["records"] == 1
    assert rows[0]["coverage"] == "partial" and rows[0]["native_intervals"] == 432
    proof = partial_evidence(values)
    assert len(proof["missing_demand_quarters"]) == 480
    assert partial_evidence(values.fillna(10.)) != proof
    with pytest.raises(ValueError):
        britain("late_november", "a"*64, file | {"missing_native_starts": []}, raw)
