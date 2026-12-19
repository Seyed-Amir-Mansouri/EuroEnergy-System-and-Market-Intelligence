"""Audit the scope of the historical driver evidence without reading private outcomes."""

from scripts import scenario_drivers as drivers
from scripts.verify_scenario_drivers import PIN, REPORT


def test_controls_and_interactions():
    ledger = drivers.load(REPORT)
    assert drivers.fingerprint(REPORT) == "cc598c3d29cdedab0e97a77aca7d81fc9195f9e3aee781da5940c7cbaa726ee5"
    assert ledger["lock"] == PIN == drivers.fingerprint(drivers.LOCK)
    plan = drivers.load(drivers.LOCK)
    assert ledger["panels"]["joint"]["cases"] == drivers.load(drivers.HISTORICAL)["cases"]
    assert set(ledger["panels"]) == {"national", "joint"}
    for panel, expected in (("national", 33), ("joint", 47)):
        obj = ledger["panels"][panel]
        assert obj["output_sha256"] == plan["panels"][panel]["output_sha256"]
        assert obj["rows"]["prices.csv"] == 672*14*expected
        assert obj["original_differences"]["simulated_price_eur_per_mwh"] == 0
        assert len(obj["cases"]) == 14
        assert obj["cases"]["gas_fuel_cost+carbon_cost"]["interaction_area_quarters"] > 0
        for item in obj["cases"].values():
            assert len(item["zone_mean_price_change_eur_per_mwh"]) == expected
            assert item["artificial_absorption_mwh"] > 0
            assert item["artificial_supply_mwh"] == 0
            assert item["max_balance_error_mw"] < 1e-6
