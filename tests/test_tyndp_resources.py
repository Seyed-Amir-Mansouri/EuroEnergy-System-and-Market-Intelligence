import numpy as np
import pytest

from euroenergy.tyndp_resources import dashboard_entry, spain_envelope
from euroenergy.tyndp_scenario import weather_coverage


def test_separate_potential_csp_overlap_without_losing_native_records():
    unmatched = {"ES00:Solar_Thermal_Storage": 3534., "PT00:Solar_Thermal": 540.,
                 "PT00:Solar_Thermal_Storage": 540., "EE00:Solar_PV_Utility": 4000.}
    coverage = weather_coverage(unmatched)
    assert coverage["unmatched_excluding_csp_storage_mw"] == 4540
    assert coverage["csp_storage_rows_with_unverified_additivity_mw"] == {
        "ES00:Solar_Thermal_Storage": 3534., "PT00:Solar_Thermal_Storage": 540.,
    }
    assert len(unmatched) == 4
    with pytest.raises(ValueError):
        weather_coverage({"EE00:Solar_PV_Utility": np.nan})


def test_rooftop_prosumer_and_shared_solar_do_not_fill_a_missing_utility_profile():
    installed = [("Name", "E-Market", "Prosumer"), ("Zone", "HR00", "HR00RETE"),
                 ("Solar (Photovoltaic) [GW_e]", None, 2.2982)]
    headers = [()] * 5 + [(None, "Market Zone", "HR00"), (None, "Category", "SRES Solar PV [MW_e]")]
    result = dashboard_entry(installed, headers, "HR00", "Solar_PV_Utility")
    assert result == {"status": "product_not_listed_for_zone", "dashboard_category": "Solar (Photovoltaic)",
                      "dashboard_mw": None, "hourly_column_present": False}
    assert dashboard_entry(installed, headers, "FR15", "Solar_PV_Utility")["status"] == "zone_not_listed"
    installed[2] = ("Solar (Photovoltaic) [GW_e]", 0, 2.2982)
    result = dashboard_entry(installed, headers, "HR00", "Solar_PV_Utility")
    assert result["dashboard_mw"] == 0 and result["status"] == "partial_evidence"
    with pytest.raises(ValueError, match="Ambiguous"):
        dashboard_entry(installed + installed[2:], headers, "HR00", "Solar_PV_Utility")


def test_solar_thermal_dispatch_is_a_comparison_not_an_availability_profile():
    capacity = {"thermal_mw": 5, "storage_equipped_mw": 3, "dashboard_mw": 5,
                "kpi_mw": 5, "kpi_mwh": 8760}
    output = np.ones(8760)
    factors = np.full(8760, 0.2)
    factors[42] = 0.15
    results = spain_envelope(capacity, output, factors)
    assert results["thermal_total"]["hours_dispatch_above_availability"] == 1
    assert results["three_decimal_factor_diagnostic"]["hours_equal_within_0_0001_mw"] == 8759
    assert results["add_storage_rating"]["hours_dispatch_above_availability"] == 0
    assert results["add_storage_rating"]["disagreement_with_published_rating_mw"] == 3
    for changed in ({"kpi_mwh": 0}, {"dashboard_mw": 8}, {"kpi_mw": 8}):
        with pytest.raises(ValueError):
            spain_envelope({**capacity, **changed}, output, factors)
    with pytest.raises(ValueError):
        spain_envelope(capacity, output[:-1], factors)
