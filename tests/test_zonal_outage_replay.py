import numpy as np
import pandas as pd
import pytest

from euroenergy.italian_generation_verify import verify_errors
from euroenergy.italian_validation import _cut_scores
from euroenergy.zonal_outage_verify import compare
from euroenergy.zonal_outage_replay import (
    BASE, BASE_PIN, CLOCK, FULL, LIMITS, LIMITS_PIN, PLAN, adjust, corrections, score_profile, verified,
)


def sample():
    offers = pd.DataFrame([("NO2", "NO", "Hydro water reservoir"), ("IT-North", "IT", "Fossil gas")],
                          columns=["area", "country", "fuel"], index=["NO2/B12", "IT-North/Fossil gas"])
    available = pd.DataFrame(110., index=CLOCK, columns=offers.index)
    market = (None, offers, available, None, None, None)
    actual = pd.DataFrame(100., index=FULL, columns=offers.index)
    restrictions = pd.DataFrame(0., index=FULL, columns=["NO2/B12", "IT-North/B04", "IT-North/B16",
                                                         "NO1/B04", "SE3/B14"])
    restrictions.loc[CLOCK, "NO2/B12"] = 20.
    restrictions.loc[CLOCK, "IT-North/B04"] = 30.
    return market, actual, restrictions


def test_paired_changes_only_touch_eligible_regions_and_prior_output():
    market, actual, restrictions = sample()
    changes, info = corrections(restrictions, actual, market)
    assert set(info["applied"]) == {"NO2/B12", "IT-North/B04"}
    assert set(info["excluded"]) == {"IT-North/B16", "NO1/B04", "SE3/B14"}
    modified = adjust(market, ("NO",), changes, market[2])
    assert np.allclose(modified[2], [90., 110.])
    assert market[2].eq(110.).all().all()
    both = adjust(market, ("IT", "NO"), changes, market[2])
    assert np.allclose(both[2], [90., 80.])
    actual.loc[CLOCK] = 100000.
    _, check = corrections(restrictions, actual, market)
    assert check == info
    with pytest.raises(ValueError, match="Different control"):
        adjust(market, ("IT",), changes, market[2]+10)


def test_wrong_geography_or_method_cannot_be_used_as_zonal_peak():
    market, actual, restrictions = sample()
    market[1].at["NO2/B12", "area"] = "NO1"
    with pytest.raises(ValueError, match="same geography"):
        corrections(restrictions, actual, market)
    market, actual, restrictions = sample()
    market[2].loc[CLOCK[0], "NO2/B12"] = 90.
    with pytest.raises(ValueError, match="same geography"):
        corrections(restrictions, actual, market)


def test_observed_excess_and_dispatch_use_the_same_unmodified_panel():
    market, actual, restrictions = sample()
    changes, _ = corrections(restrictions, actual, market)
    both = adjust(market, ("IT", "NO"), changes, market[2])
    results = score_profile(both, {"dispatch": both[2]}, actual, changes)
    assert results["NO"]["above_ceiling_cells"] == 672
    assert np.isclose(results["NO"]["above_ceiling_mwh"], 1680.)
    assert np.isclose(results["IT"]["dispatch"]["mae_mw"], 20.)
    actual.loc[CLOCK[1], "NO2/B12"] = np.nan
    with pytest.raises(ValueError, match="Missing validation"):
        score_profile(both, {"dispatch": both[2]}, actual, changes)


def test_signed_cut_check_rejects_reversal_and_different_clock():
    pairs = [("IT-South", "IT-Centre-South")]
    actual = pd.DataFrame({pairs[0]: 30.}, index=CLOCK)
    model = actual-5
    metrics = _cut_scores(actual, model, pairs)
    verify_errors(metrics, actual, model, pairs)
    with pytest.raises(ValueError, match="signed"):
        verify_errors(metrics, actual, -model, pairs)
    with pytest.raises(ValueError, match="time axis"):
        verify_errors(metrics, actual, model.iloc[:-1], pairs)


def test_benchmarks_bind_the_same_three_controls_and_eight_cases():
    control = verified(BASE, BASE_PIN)
    limits = verified(LIMITS, LIMITS_PIN)
    assert control["quarters"] == limits["quarters"]//2 == 672
    assert set(control["cases"]).intersection(PLAN) == {"reference", "zonal_peak", "charging"}
    assert len(PLAN) == 8


def test_equal_cost_needs_a_common_feasible_dispatch_to_prove_overlap():
    price = pd.DataFrame({"price": [50., 50.]}, index=["one", "two"])
    demand = pd.DataFrame({"zone": 10.}, index=CLOCK)
    bounds = pd.DataFrame(index=CLOCK)
    a = pd.DataFrame({"one": 10., "two": 0.}, index=CLOCK)
    b = pd.DataFrame({"one": 0., "two": 10.}, index=CLOCK)
    def model(capacity):
        return demand, price, capacity, bounds, bounds, bounds

    balance = pd.DataFrame(dict(utc_start=CLOCK, unserved_mw=0., unmodelled_generation_mw=0.,
                                unmodelled_absorption_mw=0.))
    control, alternative = [dict(balance=balance, dispatch=q) for q in (a, b)]
    disjoint = compare(control, alternative, model(a), model(b), b, ["one"])
    assert disjoint["equal_cost_changes"] == 672 and disjoint["shared_optimum_demonstrated"] == 0
    valid = compare(control, alternative, model(a+b), model(b), b, ["one"])
    assert valid["candidate_also_optimal"] == 672 and valid["control_also_optimal"] == 0
    assert valid["shared_optimum_contribution_mw"] == -10.
    alternative["balance"] = balance.assign(unmodelled_absorption_mw=1.)
    different = compare(control, alternative, model(a+b), model(b), b, ["one"])
    assert different["equal_cost_changes"] == different["shared_optimum_demonstrated"] == 0
