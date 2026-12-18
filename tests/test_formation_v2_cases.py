"""Synthetic tests for the predeclared thermal, segment and transfer contrasts."""

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from scripts.formation_development import signature
from scripts.formation_inputs import Replay
from scripts.formation_v2_cases import (EXCLUDED, LIGNITE, fuel_cost, make_cases, split_tranche,
                                        thermal, verify_peaks, westbound, without_outputs)
from scripts.formation_v2_plan import registered


def quotes():
    gas = dict(efficiency_ncv=.56, kg_co2_per_net_gj=57, vom_reference_eur_per_mwh=1.6)
    coal = dict(efficiency_ncv=.40, kg_co2_per_net_gj=94, vom_reference_eur_per_mwh=3.3)
    tech = {"CCGT present 1": gas, "CCGT old 2": dict(gas, efficiency_ncv=.48)}
    events = {k: dict(tonnes=t, contract="T3PA", price_eur_per_tco2=p)
              for k, t, p in [("a", 3, 70.), ("b", 1, 110.)]}
    row = dict(gas=dict(index_eur_per_mwh=dict.fromkeys(range(6), 36.)), auction_count=2, carbon_auctions=events)
    return dict(technology=tech, weeks={"march": row}), coal


def test_parity_and_marginal_costs_use_consistent_heat_basis():
    data, coal = quotes()
    r = thermal("march", data, coal)
    assert r["allowance_eur_per_tonne"] == 80
    bids = r["bid_eur_per_mwh"]
    assert bids["gas"] == pytest.approx((40+80*.0036*57)/.56+1.6)
    assert bids["gas_old"] == pytest.approx((40+80*.0036*57)/.48+1.6)
    assert bids["gas_no_carbon"] == pytest.approx(40/.56+1.6)
    assert fuel_cost(r["coal_parity_eur_per_tonne"]/6.978, 80., coal) == pytest.approx(bids["gas"])
    assert "coal" not in bids
    data["weeks"]["march"]["carbon_auctions"]["a"]["contract"] = "wrong"
    with pytest.raises(ValueError, match="auction"):
        thermal("march", data, coal)


def example():
    offers = pd.DataFrame(dict(country=["DK", "DK", "GB", "DE", "DE", "DE", "NO"],
                               area=["DK1", "DK2", "GB", "DE-LU", "DE-LU", "DE-LU", "NO1"],
                               fuel=["Fossil gas", "Fossil gas", "Fossil gas", LIGNITE, "Fossil hard coal",
                                     "Nuclear", "Hydro water reservoir"]),
                          index=["gas", "gas2", "british", "brown", "hard", "nuclear", "NO1/B12"])
    links = pd.DataFrame(dict(origin=["DK1", "DK1"], destination=["DK2", "GB"], fixed_trade=[False, True]),
                         index=["DK1--DK2", "DK1--GB"])
    clock = pd.date_range("2026-03-23", periods=672, freq="15min", tz="UTC")

    def block(row):
        return np.tile(np.array(row, dtype=float), (len(clock), 1))

    values = dict(price=block([95, 95, 95, 75, 85, 18, 90]), available_mw=block([88, 22, 55, 60, 33, 75, 115]),
                  lower_mw=block([-180, -1]), upper_mw=block([180, -1]), demand_mw=block([10]*5))
    data = Replay("march", "joint", clock, pd.Index(["DK1", "DK2", "GB", "DE-LU", "NO1"]), offers,
                  links, values, {}, {}, block([np.nan]*5), block([np.nan]*5), np.ones(672, bool), "dummy")
    prior = pd.DataFrame({("DE", LIGNITE): 28., ("DE", "Nuclear"): 10., ("DK", "Fossil gas"): 100.,
                          ("GB", "Fossil gas"): 50., ("DE", "Fossil hard coal"): 30.},
                         index=clock-pd.Timedelta(days=7))
    prior.iloc[0, 1] = np.nan
    return data, prior


def test_all_and_only_available_contrasts_and_no_label_leakage():
    joint, prior = example()
    plan, _ = registered()
    before = signature(joint)
    reservoir = without_outputs(joint)
    price = reservoir.values["price"].copy()
    price[:, -1] = 45.
    reservoir = replace(reservoir, values=dict(reservoir.values, price=price))
    cases, note = make_cases(joint, prior, reservoir, thermal("march", *quotes()), plan)
    assert set(cases) == set(plan["experiments"])-set(EXCLUDED)
    assert note["low_tranche"]["skipped"] == ["DE/Nuclear"]
    for key, r in cases.items():
        assert r.actual is None and r.simulated is None
        assert np.all(r.values["upper_mw"] == [180., -1.])
        assert np.all(r.values["lower_mw"] == ([-600., -1.] if "westbound" in key else [-180., -1.]))
        assert (r.values["price"][:, 2] == 95).all()
        assert (r.values["price"][:, 6] == (45 if key.startswith("reservoir") else 90)).all()
        if key == "peak_only":
            assert np.allclose(r.values["available_mw"], [80, 20, 50, 60, 30, 75, 115])
        else:
            assert np.allclose(r.aggregate("available_mw"), joint.aggregate("available_mw"))
        if key in ("low_tranche", "reservoir_low"):
            assert (r.values["price"][:, -1] == -5).all()
            assert (r.values["available_mw"][:, -1] == 28).all()
    assert signature(joint) == before


def test_unverified_peak_nonprior_tranche_and_reversed_border_are_rejected():
    joint, prior = example()
    assert verify_peaks(joint, prior, {})["DK/Fossil gas"]["offers"] == 2
    prior.iloc[0, 2] += 1
    with pytest.raises(ValueError, match="capacity proxy"):
        verify_peaks(joint, prior, {})
    with pytest.raises(ValueError, match="Non-prior"):
        split_tranche(joint, prior.set_axis(joint.clock))
    joint.links.loc["DK1--DK2", ["origin", "destination"]] = ["DK2", "DK1"]
    with pytest.raises(ValueError, match="directional"):
        westbound(joint)
