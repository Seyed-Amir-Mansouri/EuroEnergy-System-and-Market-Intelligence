from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from scripts.formation_native import NativeBlock, ROLES, SAMPLES, native_errors, summarize, validate_clock
from scripts.formation_native_labels import british, charts
from scripts.formation_native_replay import combine
from scripts.formation_reproduction import BENCH, FROZEN, verified


CLOCK = pd.date_range("2020-03-23", periods=672, freq="15min", tz="UTC")
COLUMNS = pd.MultiIndex.from_tuples([("XX", "Fuel one"), ("YY", "Fuel two"), ("ZZ", "Fuel three")])


def example():
    model = pd.DataFrame(10., index=CLOCK, columns=COLUMNS)
    models = {k: model.copy() for k in ROLES}
    native = []
    for i, n in enumerate((1, 2, 4)):
        rows = model.iloc[::n, [i]].copy()
        native.append(NativeBlock(n*15, rows, rows.isna()))
    return native, models, pd.Series(False, index=CLOCK)


def test_one_error_for_each_native_value_and_signed_mw():
    blocks, models, flags = example()
    models["joint"].iloc[:4, 2] = [0., 20., 0., 20.]
    models["national"].iloc[:2, 1] = [0., 12.]
    models["candidate"].iloc[:4, 2] = [10., 14., 18., 22.]
    flags.iloc[1] = True
    result = native_errors(blocks, models, flags, generation=True)
    full, clean, excluded = [summarize(result, k) for k in SAMPLES]
    assert full["expected"] == full["paired"] == 672+336+168
    assert clean["paired"] == full["paired"]-3 and excluded["paired"] == 3
    assert full["losses"]["joint"]["mae_mw"] == 0.
    assert clean["losses"]["candidate"]["mae_mw"] == 0.
    assert excluded["losses"]["national"] == {"mae_mw": 4/3, "bias_mw": -4/3}
    assert excluded["losses"]["candidate"] == {"mae_mw": 2., "bias_mw": 2.}
    assert full["losses"]["candidate"]["mae_mw"] == 6/full["paired"]


def test_keep_native_missingness_types_and_empty_diagnostics_separate():
    blocks, models, flags = example()
    for b in blocks:
        b.labels.iloc[:3, 0] = [np.nan, np.nan, -1]
        b.missing_starts.iloc[0, 0] = True
    rows = native_errors(blocks, models, flags, generation=True)
    full, clean, flagged = [summarize(rows, k) for k in SAMPLES]
    assert full == clean and not full["complete"]
    assert full["paired"] == full["expected"]-9
    assert full["negative_net"] == full["null_values"] == full["missing_timestamps"] == 3
    assert flagged["expected"] == flagged["paired"] == 0 and not flagged["complete"]
    assert flagged["losses"]["joint"]["mae_mw"] is None
    assert combine([full, flagged])["weekly_mean"] is None
    assert rows["60"]["missing_series"]["ZZ--Fuel three"]["negative_net"] == 1


def test_trade_retains_negative_signs_and_forbids_repeated_intervals():
    blocks, models, flags = example()
    with pytest.raises(ValueError, match="frequency"):
        native_errors(blocks, models, flags, generation=False)
    signed = blocks[0]
    signed.labels.iloc[:, 0] = -3.
    result = native_errors([signed], {k: v.iloc[:, :1] for k, v in models.items()}, flags, generation=False)
    row = summarize(result, "all")
    assert row["complete"] and row["negative_net"] == 0 and row["losses"]["candidate"]["bias_mw"] == 13.


@pytest.mark.parametrize("change", ["clock", "duplicate", "label", "flag", "model", "column", "partial", "role"])
def test_failed_pairing_rejects_the_entire_comparison(change):
    blocks, models, flags = example()
    if change == "clock":
        blocks[1] = replace(blocks[1], labels=blocks[1].labels.shift(1, freq="15min"))
    elif change == "duplicate":
        blocks.append(blocks[0])
    elif change == "label":
        blocks[0].missing_starts.iloc[0, 0] = True
    elif change == "flag":
        flags = flags.iloc[::-1]
    elif change == "model":
        models["national"].iloc[2, 2] = np.nan
    elif change == "column":
        models["candidate"] = models["candidate"].iloc[:, ::-1]
    elif change == "partial":
        blocks.pop()
    elif change == "role":
        del models["joint"]
    with pytest.raises(ValueError):
        native_errors(blocks, models, flags, generation=True)


def test_utc_week_survives_sunday_clock_change_and_rejects_wrong_dates():
    validate_clock(CLOCK)
    for bad in [CLOCK[1:], CLOCK.tz_convert("Europe/London"), CLOCK.tz_localize(None),
                CLOCK.shift(1, freq="15min"), CLOCK[::-1]]:
        with pytest.raises(ValueError):
            validate_clock(bad)


def test_unreported_tick_differs_from_an_empty_native_reading():
    dates = CLOCK[::4][:3]
    payload = dict(unix_seconds=[int(t.timestamp()) for t in dates[[0, 2]]],
                   production_types=[dict(name="Example", data=[4., None])])
    measured, missing = charts(payload, ["Example"], dates)
    assert missing.Example.tolist() == [False, True, False]
    assert measured.Example.isna().tolist() == [False, True, True]
    with pytest.raises(ValueError):
        charts(dict(payload, unix_seconds=payload["unix_seconds"]*2), ["Example"], dates)


def test_uk_generation_versions_and_missing_gas_component():
    dates = CLOCK[::2][:2]

    def row(fuel, period, version, mw):
        return dict(fuelType=fuel, startTime=dates[period].isoformat(),
                    publishTime=(dates[period]+pd.Timedelta(hours=version)).isoformat(), generation=mw)

    rows = [row("CCGT", 0, 2, 8.), row("OCGT", 0, 1, 2.), row("CCGT", 0, 1, 9.), row("CCGT", 1, 1, 12.)]
    values, absent = british(rows, ["Fossil gas"], dates)
    assert values.iloc[0, 0] == 10 and pd.isna(values.iloc[1, 0])
    assert absent.iloc[:, 0].tolist() == [False, True]
    with pytest.raises(ValueError, match="component"):
        british(rows, ["Fossil oil"], dates)


def test_frozen_native_report_reconciles_every_cadence_and_keeps_march_separate():
    report = verified(BENCH/"formation-native-v1.json",
                      "657353c6f0f71170234e0dfaafa8c4510f309582e60ebdd38d1913d744324772")
    assert report["nomination_sha256"] == FROZEN and report["selection_unchanged"]
    assert not report["trial_eligible"] and report["seasonal"]["winter"] is None
    result = report["regression"]
    assert result["generation"]["all"]["paired"] == 485432
    assert result["free_exchange"]["all"]["paired"] == 90720
    by_clock = report["regression_by_minutes"]
    assert sum(r["paired"]*(int(m)//15) for m, r in by_clock.items()) == 653979
    for product in result.values():
        for field in ("expected", "paired", "negative_net", "null_values", "missing_timestamps"):
            assert product["all"][field] == product["clean"][field]+product["flagged"][field]
    assert result["generation"]["all"]["weekly_mean"]["candidate"]["mae_mw"] == pytest.approx(496.516032)
    assert report["separate_march"]["generation"]["all"]["paired"] == 98675
