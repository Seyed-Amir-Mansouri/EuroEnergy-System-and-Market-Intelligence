import pandas as pd
import pytest

from euroenergy.clearing import Market
from euroenergy.flow_based import FlowBasedConstraints, FlowBasedDomain


def test_flow_based_domain_limits_simultaneous_exports(tmp_path):
    domain_file = tmp_path / "domain.csv"
    domain_file.write_text(
        "utc_start,constraint,area,ptdf,ram_mw\n"
        "2026-03-23T12:00Z,shared,A,1.0,80\n"
        "2026-03-23T12:15Z,shared,A,1.0,90\n", encoding="utf-8",
    )
    periods = pd.date_range("2026-03-23T12:00Z", periods=2, freq="15min")
    domain = FlowBasedDomain(domain_file, periods, ["A", "B", "C"])
    offers = pd.DataFrame({"area": ["A", "B", "C"], "price": [10, 50, 80]})
    corridors = pd.DataFrame({"origin": ["A", "A"], "destination": ["B", "C"]}, index=["A--B", "A--C"])
    market = Market(["A", "B", "C"], offers, corridors)
    demand, availability, lower, upper = [0, 70, 70], [200, 200, 200], [-100, -100], [100, 100]

    reference = market.clear(demand, availability, lower, upper)
    assert reference.exchanges.sum() == pytest.approx(140)
    assert reference.areas.simulated_price_eur_per_mwh.tolist() == pytest.approx([10, 10, 10])
    for period, limit in zip(periods, (80, 90), strict=True):
        cleared = market.clear(demand, availability, lower, upper, flow_based=domain.at(period))
        assert cleared.exchanges.tolist() == pytest.approx([limit - 70, 70])
        assert cleared.areas.simulated_price_eur_per_mwh.tolist() == pytest.approx([10, 50, 50])
        assert cleared.areas.unserved_mw.sum() == 0
        assert cleared.flow_based.loc["shared", "slack_mw"] == pytest.approx(0)
        assert cleared.flow_based.loc["shared", "marginal_value_eur_per_mwh"] == pytest.approx(40)
    with pytest.raises(ValueError, match="missing 1 replay periods"):
        FlowBasedDomain(domain_file, pd.date_range(periods[0], periods=3, freq="15min"), market.areas)


def test_flow_based_constraint_remains_active_during_diagnostic_clearing():
    offers = pd.DataFrame({"area": ["A", "B"], "price": [20, 90]})
    corridors = pd.DataFrame({"origin": ["A"], "destination": ["B"]}, index=["A--B"])
    market = Market(["A", "B"], offers, corridors)
    coefficients = pd.DataFrame({"A": [1.0]}, index=["cap"])
    permitted = FlowBasedConstraints(coefficients, pd.Series([80.0], index=coefficients.index))
    result = market.clear([10, 100], [50, 100], [80], [80], flow_based=permitted)
    assert result.areas.loc["A", "unmodelled_generation_mw"] == pytest.approx(30)
    assert result.flow_based.loc["cap", "slack_mw"] == pytest.approx(0)

    prohibited = FlowBasedConstraints(coefficients, pd.Series([79.0], index=coefficients.index))
    with pytest.raises(ValueError, match="Market clearing failed"):
        market.clear([10, 100], [50, 100], [80], [80], flow_based=prohibited)
