import copy

import pandas as pd
import pytest

from euroenergy.italian_may_replay import decision, schedule_coverage
from euroenergy.italian_may_verify import check_balance, check_prices
from euroenergy.italian_validation_plan import read_italian_plan


def test_missing_may_schedule_allowed_only_outside_both_frozen_weeks():
    clock = pd.date_range("2026-05-18", periods=672, freq="15min", tz="UTC")
    month = pd.date_range("2026-05-01", "2026-06-01", freq="15min", inclusive="left")
    key = "Scheduled Internal Exchange"
    raw = pd.DataFrame({"Date": month, "Flow": "South -> Centre-South", key: 5.})
    raw.loc[month == "2026-05-10 12:30", key] = float("nan")
    labels = set(raw.Flow)
    series, gaps = schedule_coverage(raw, labels, clock)
    assert series.index.equals(clock) and series.eq(5.).all().all()
    assert gaps == {"South -> Centre-South": [["2026-05-10T10:30:00+00:00", "2026-05-10T10:45:00+00:00"]]}
    for when in ("2026-05-11 02:00", "2026-05-25 01:45"):
        changed = raw.copy()
        changed.loc[month == when, key] = float("nan")
        with pytest.raises(ValueError, match="coverage"):
            schedule_coverage(changed, labels, clock)
    with pytest.raises(ValueError, match="coverage"):
        schedule_coverage(raw.iloc[1:], labels, clock)


def test_price_verification_uses_the_export_and_signed_spreads(tmp_path):
    plan = read_italian_plan()
    clock = pd.date_range("2026-05-18", periods=672, freq="15min", tz="UTC")
    actual = pd.DataFrame(35., index=clock, columns=plan["observed_zones"])
    model = actual.copy() + 3.
    for i in range(9):
        model[f"other-{i}"] = 20.
    table = model.rename_axis(index="utc_start", columns="area").stack().rename("simulated_price_eur_per_mwh")
    path = tmp_path/"balance.csv"
    table.to_csv(path)
    stats = {"price_eur_per_mwh": {"mae": 3., "count": 25536},
             "spread_eur_per_mwh": {"mae": 0., "count": 11424},
             "italy": {"price_eur_per_mwh": {"mae": 3., "count": 4704},
                       "spread_eur_per_mwh": {"mae": 0., "count": 4704}}}
    check_prices(path, stats, actual, plan["internal_spreads"])
    stats["italy"]["spread_eur_per_mwh"]["mae"] = .01
    with pytest.raises(ValueError, match="spread"):
        check_prices(path, stats, actual, plan["internal_spreads"])


def test_unserved_energy_is_checked_across_every_area_and_quarter(tmp_path):
    clock = pd.date_range("2026-05-18", periods=672, freq="15min", tz="UTC")
    index = pd.MultiIndex.from_product([clock, range(47)], names=["utc_start", "area"])
    frame = pd.DataFrame(0., index=index, columns=["unserved_mw", "unmodelled_generation_mw",
                                                  "unmodelled_absorption_mw"])
    frame.iloc[:3, 0] = 4.
    path = tmp_path/"balance.csv"
    frame.to_csv(path)
    stats = {"unserved_mwh": 3., "artificial_supply_mwh": 0., "artificial_absorption_mwh": 0.}
    assert check_balance(path, stats, clock)["unserved_mwh"][0] == {"quarters": 1, "mwh": 1.}
    with pytest.raises(ValueError, match="energy total"):
        check_balance(path, dict(stats, unserved_mwh=0.), clock)


def cases():
    row = {
        "italy": {"price_eur_per_mwh": {"mae": 50., "count": 4704}},
        "price_eur_per_mwh": {"mae": 30., "count": 25536},
        "spread_eur_per_mwh": {"count": 11424},
        "unserved_mwh": 0., "artificial_supply_mwh": 0., "artificial_absorption_mwh": 0.,
        "grid": {"metered_flow_mw": {"mae_mw": 100., "count": 4704}, "artificial_mwh": 0., "unserved_mwh": 0.},
    }
    return {k: copy.deepcopy(row) for k in ("reference", "geography", "combined")}


def test_predeclared_primary_metrics_and_guardrails_are_independent():
    trial = cases()
    tied = decision(trial)
    assert not tied["geography"]["primary_improved"] and not tied["combined"]["primary_improved"]
    trial["geography"]["italy"]["price_eur_per_mwh"]["mae"] = 48.
    trial["geography"]["price_eur_per_mwh"]["mae"] = 31.
    trial["combined"]["grid"]["metered_flow_mw"]["mae_mw"] = 89.
    test = decision(trial)
    assert test["geography"]["primary_improved"] and not test["geography"]["guardrails_pass"]
    assert test["combined"]["primary_improved"] and test["combined"]["guardrails_pass"]
    assert not test["both_weeks_verified"]
    trial["combined"]["grid"]["unserved_mwh"] = 1.
    assert not decision(trial)["combined"]["guardrails_pass"]


def test_incomplete_or_nonfinite_panels_cannot_pass():
    trial = cases()
    trial["reference"]["price_eur_per_mwh"]["count"] -= 1
    with pytest.raises(ValueError, match="Incomplete"):
        decision(trial)
    trial = cases()
    trial["combined"]["artificial_absorption_mwh"] = float("nan")
    with pytest.raises(ValueError, match="Nonfinite"):
        decision(trial)
