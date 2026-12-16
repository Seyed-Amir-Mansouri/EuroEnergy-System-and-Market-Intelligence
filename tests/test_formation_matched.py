from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from scripts import formation_matched as paired


def frames(start="2020-03-23"):
    market = paired.scope()
    clock = pd.date_range(start, periods=672, freq="15min", tz="UTC")
    actual = pd.DataFrame(10., index=clock, columns=list(market["price_eic"]))
    models = {k: actual.copy() for k in paired.ROLES}
    profiles = {k: actual.copy() for k in paired.PROFILES}
    flags = pd.Series(False, index=clock)
    return actual, models, profiles, flags, market


def test_zone_signed_spread_tails_and_common_energy_weights():
    actual, models, profiles, flags, market = frames()
    first, second = actual.index[:2]
    actual.loc[first, ["DK1", "DK2"]] = [0., -5.]
    actual.loc[second, ["DK1", "DK2"]] = [160., 161.]
    models["candidate"].loc[first, "DK2"] = -2.
    flags.loc[first] = True
    profiles["Solar"].loc[:, "DK2"] = 0.
    profiles["Solar"].loc[[first, second], "DK2"] = [3., 1.]
    report = paired.price_slices(actual, models, profiles, flags, market)
    assert [report[k]["quarters"] for k in paired.SAMPLES] == [672, 671, 1]
    row = report["all"]["models"]["candidate"]
    assert row["prices"]["negative"]["hits"] == 1
    assert row["prices"]["above_160"]["misses"] == 1
    assert row["prices"]["count"] == 672*38 and row["spreads"]["count"] == 672*17
    assert row["capture_eur_per_mwh"]["Solar"]["DK2"]["observed"] == 36.5
    assert row["capture_eur_per_mwh"]["Solar"]["DK2"]["simulated"] == 1.
    each = report["flagged"]["models"]
    assert each["candidate"]["by_border"]["DK1--DK2"]["bias"] == 7.
    assert each["joint"]["by_border"]["DK1--DK2"]["bias"] == -5.
    assert report["clean"]["models"]["joint"]["by_border"]["DK1--DK2"]["bias"] == 1/671


@pytest.mark.parametrize("change", ["model_order", "profile_clock", "missing", "role", "negative", "flag", "clock"])
def test_mismatched_labels_diagnostics_and_profiles_reject_pairing(change):
    actual, models, profiles, flags, market = frames()
    if change == "model_order":
        models["joint"] = models["joint"].iloc[:, ::-1]
    elif change == "profile_clock":
        profiles["Solar"] = profiles["Solar"].shift(1, freq="15min")
    elif change == "missing":
        actual.iloc[0, 0] = np.nan
    elif change == "role":
        del models["national"]
    elif change == "negative":
        profiles["Wind onshore"].iloc[2, 0] = -1.
    elif change == "flag":
        flags = flags.iloc[::-1]
    elif change == "clock":
        models["candidate"] = models["candidate"].iloc[::-1]
    with pytest.raises(ValueError):
        paired.price_slices(actual, models, profiles, flags, market)


@pytest.mark.parametrize("start", ["2026-04-06", "2026-04-13", "2026-05-04", "2027-01-04", "2027-01-18"])
def test_excludes_sealed_upstream_partial_day_and_both_future_panels(start):
    with pytest.raises(ValueError, match="holdout|Reserved"):
        paired.price_slices(*frames(start))


def test_unobserved_event_or_profile_yields_no_estimate():
    actual, models, profiles, flags, market = frames()
    profiles["Wind offshore"].iloc[:, :] = 0.
    rows = paired.price_slices(actual, models, profiles, flags, market)
    assert rows["flagged"]["models"]["candidate"] is None
    assert rows["all"]["models"]["joint"]["capture_eur_per_mwh"]["Wind offshore"]["ES"]["observed"] is None


def test_product_contract():
    market = paired.scope()
    rows = {z: dict(sequence="1" if z in ("DE-LU", "AT") else "unnumbered", native_minutes=15, eic=eic)
            for z, eic in market["price_eic"].items()}
    report = dict(price_panel=dict(zones=rows))
    paired.check_products(report, market)
    for wrong in (dict(sequence="1"), dict(native_minutes=60), dict(eic=rows["DK2"]["eic"])):
        saved = rows["ES"]
        rows["ES"] = dict(saved, **wrong)
        with pytest.raises(ValueError, match="EIC"):
            paired.check_products(report, market)
        rows["ES"] = saved


def test_shortage_certificate_is_matched_by_quarter(monkeypatch):
    clock = pd.date_range("2020-01-06", periods=2, freq="15min", tz="UTC")
    ref = dict(by_area={"ES": dict(max_abs_balance_mw=0.)}, total={})
    monkeypatch.setattr(paired, "reconcile", lambda *_args, **_kwargs: ref)
    model = SimpleNamespace(clock=clock, values={"unserved_mw": np.array([[8.], [3.]]),
                                                "unmodelled_generation_mw": np.zeros((2, 1))})
    event = dict(utc=clock[0].isoformat(), recorded_mw=8., minimum_mw=8.)
    audit = paired.physical(model, [event], 1., ref)
    assert audit["unexplained_utc"] == [clock[1].isoformat()] and audit["unexplained_mwh"] == .75
    with pytest.raises(ValueError, match="duplicate"):
        paired.physical(model, [event, event], 1., ref)
    with pytest.raises(ValueError, match="below"):
        paired.physical(model, [dict(event, utc=clock[1].isoformat())], 1., ref)
