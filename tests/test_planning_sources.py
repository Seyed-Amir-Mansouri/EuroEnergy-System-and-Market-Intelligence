import numpy as np
import pytest

from euroenergy.eraa_bridge import _commodity_rows
from euroenergy.tyndp_scenario import planning_profiles


def prices():
    return [("ERAA 2024", 2026, label, "2023 €/ton" if label == "CO2 price" else "2023 €/GJ", 12.5)
            for label in ("CO2 price", "Gas", "Hard coal", "Heavy oil", "Hydrogen", "Light oil", "Nuclear",
                          "Shale oil", "Lignite G1 (BG)", "Lignite G2", "Lignite G3", "Lignite G4")]


def test_eraa_price_selection_retains_currency_basis_and_regional_labels():
    rows = prices() + [("ERAA 2025 final", 2028, "Gas", "2024 €/GJ", 25)]
    selected = _commodity_rows(rows, 2026)
    assert selected["Gas"]["currency_base_year"] == 2023
    assert selected["Gas"]["value"] == 12.5
    assert selected["Lignite G1"]["label"] == "Lignite G1 (BG)"
    for invalid in [rows[:-3], rows + [rows[1]], rows[1:], rows + [(*rows[8][:2], "Lignite G1", "2023 €/GJ", 1)]]:
        with pytest.raises(ValueError):
            _commodity_rows(invalid, 2026)


@pytest.mark.parametrize("index,unit,value", [(0, "2023 €/GJ", 25), (1, "2024 €/GJ", 25),
                                               (1, "2023 €/ton", 25), (1, "2023 €/GJ", np.nan)])
def test_wrong_eraa_price_unit_or_year(index, unit, value):
    rows = prices()
    rows[index] = (*rows[index][:3], unit, value)
    with pytest.raises(ValueError, match="commodity"):
        _commodity_rows(rows, 2026)


def test_native_annual_clock_and_geography(tmp_path):
    p = tmp_path / "profiles.npz"
    key = "DKKF_OFF:Wind_Offshore"
    data = np.linspace(0, 1, 8760)
    np.savez(p, **{key: data})
    np.testing.assert_array_equal(planning_profiles(p, renewable=True)[key], data)
    with pytest.raises(ValueError, match="identifier"):
        planning_profiles(p, renewable=False)
    for wrong in [data[:-1], data + 0.1, data - 0.1, np.full(8760, np.inf)]:
        np.savez(p, **{key: wrong})
        with pytest.raises(ValueError, match="hourly"):
            planning_profiles(p, renewable=True)
    np.savez(p, DE00=np.full(8760, 5000.))
    assert planning_profiles(p, renewable=False)["DE00"].sum() == 43800000
