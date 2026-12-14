import json

import pandas as pd
import pytest

from euroenergy.scenario_adequacy import screen_scenario_adequacy
from euroenergy.scenario_run import run_chronological_scenario


def test_adequacy_screen_counts_mandatory_exports_and_optimistic_storage(tmp_path):
    start = "2035-01-01T00:00Z"
    case = {
        "name": "two zone test", "basis": "Illustrative supply limits",
        "market": {"available_at_utc": start, "areas": ["A", "B"], "offers": {"a": "A", "b": "B"},
                   "corridors": {"border": ["A", "B"]}},
        "technology": {"a": "Gas", "b": "Gas"},
        "storage": {"battery": {"area": "B", "kind": "battery", "charge_mw": 2., "discharge_mw": 4.,
                                "energy_mwh": 2., "initial_mwh": 0., "charge_efficiency": 1.,
                                "discharge_efficiency": 1., "retained_value_eur_per_mwh": 0.}},
        "profiles": {"normal": {"demand_mw": {"A": 10., "B": 10.}, "available_mw": {"a": 3., "b": 2.},
                                "offer_eur_per_mwh": {"a": 20., "b": 20.}, "lower_mw": {"border": 4.},
                                "upper_mw": {"border": 4.}, "inflow_mw": {"battery": 0.}}},
        "phases": [{"from_utc": start, "profiles_by_month": ["normal"] * 12}],
        "variants": {"storage_limit": {"storage_factors": {"battery": {"discharge_mw": 0.5}}}},
    }
    path = tmp_path / "inputs.json"
    path.write_text(json.dumps(case), encoding="utf-8")
    archive = tmp_path / "archive"
    run_chronological_scenario(path, archive, start, "2035-01-01T00:15Z", variants=("storage_limit",), compact=True)
    output = tmp_path / "check"
    report = screen_scenario_adequacy(archive, path, output)
    areas = pd.read_csv(output / "scenario_area_adequacy.csv").set_index("area")

    assert report["areas_with_minimum_shortfall"] == 2
    assert report["minimum_shortfall_mwh"] == pytest.approx(3.25)
    assert report["stock_conditioned_minimum_shortfall_mwh"] == pytest.approx(3.75)
    assert report["modeled_unserved_mwh"] == pytest.approx(3.5)
    assert report["artificial_generation_mwh"] == pytest.approx(0.25)
    assert areas.optimistic_net_import_mw.to_dict() == {"A": -4., "B": 4.}
    assert areas.optimistic_storage_discharge_mw.to_dict() == {"A": 0., "B": 2.}
    assert areas.peak_minimum_shortfall_mw.to_dict() == {"A": 11., "B": 2.}
    assert areas.stock_conditioned_minimum_shortfall_mwh.to_dict() == {"A": 2.75, "B": 1.0}


def test_adequacy_screen_uses_quarter_opening_stock_inflow_and_dated_floor(tmp_path):
    start = "2035-01-01T00:00Z"
    case = {
        "name": "limited reservoir", "basis": "Illustrative dated storage",
        "market": {"available_at_utc": start, "areas": ["A"], "offers": {"gas": "A"}, "corridors": {}},
        "technology": {"gas": "gas"},
        "storage": {"reservoir": {"area": "A", "kind": "reservoir", "charge_mw": 0., "discharge_mw": 4.,
                                  "energy_mwh": 4., "initial_mwh": 2., "charge_efficiency": 1.,
                                  "discharge_efficiency": 0.5, "retained_value_eur_per_mwh": 0.}},
        "profiles": {"normal": {
            "demand_mw": {"A": 3.}, "available_mw": {"gas": 0.}, "offer_eur_per_mwh": {"gas": 20.},
            "lower_mw": {}, "upper_mw": {},
            "inflow_mw": {"reservoir": 0.4}, "charge_limit_mw": {"reservoir": 0.},
            "discharge_limit_mw": {"reservoir": [4., 0., 0.4] + [0.] * 93},
            "minimum_energy_mwh": {"reservoir": 1.}, "maximum_energy_mwh": {"reservoir": 4.},
        }},
        "phases": [{"from_utc": start, "profiles_by_month": ["normal"] * 12}],
    }
    inputs = tmp_path / "inputs.json"
    inputs.write_text(json.dumps(case), encoding="utf-8")
    archive = tmp_path / "archive"
    run_chronological_scenario(inputs, archive, start, "2035-01-01T00:45Z", compact=True)
    output = tmp_path / "check"

    report = screen_scenario_adequacy(archive, inputs, output)
    areas = pd.read_csv(output / "scenario_area_adequacy.csv").set_index("area")

    assert report["minimum_shortfall_mwh"] == pytest.approx(1.40)
    assert report["stock_conditioned_minimum_shortfall_mwh"] == pytest.approx(1.60)
    assert report["modeled_unserved_mwh"] == pytest.approx(1.60)
    assert areas.loc["A", "quarters_with_stock_conditioned_shortfall"] == 3
