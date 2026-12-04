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
    assert report["modeled_unserved_mwh"] == pytest.approx(3.5)
    assert report["artificial_generation_mwh"] == pytest.approx(0.25)
    assert areas.optimistic_net_import_mw.to_dict() == {"A": -4., "B": 4.}
    assert areas.optimistic_storage_discharge_mw.to_dict() == {"A": 0., "B": 2.}
    assert areas.peak_minimum_shortfall_mw.to_dict() == {"A": 11., "B": 2.}
