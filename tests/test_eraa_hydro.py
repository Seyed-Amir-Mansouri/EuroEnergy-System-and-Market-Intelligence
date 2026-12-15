from copy import deepcopy

import numpy as np
import pandas as pd
import pytest

from euroenergy.closed_loop_benchmark import DE, LU, _controlled_change
from euroenergy.eraa_hydro import KIND, _split
from euroenergy.tyndp_reference import BASE_WEATHER
from euroenergy.tyndp_scenario import build_tyndp_scenario


def inputs():
    rows = pd.DataFrame([("DE00", KIND, 7623, "Market"), ("DE00", "Reservoir", 1002, "Market"),
                         ("LUG1", "Run of river", 27, "Market")],
                        columns=["node", "technology", "capacity_mw", "market_status"])
    limits = pd.DataFrame({"charge_mw": [6428.6, 1100], "discharge_mw": [6322.84, 1300],
                           "energy_mwh": [336129.7772, 5000]}, index=["DE00", "LUV1"])
    stocks = limits.drop(columns="discharge_mw").assign(technology=KIND).set_index("technology", append=True)
    links = pd.DataFrame([("DE00", "LUV1", np.full(8760, -1300.), np.full(8760, 1300.))],
                         columns=["origin", "destination", "lower_mw", "upper_mw"])
    return rows, stocks, links, limits


def test_replace_rounded_generation_total_without_counting_it_twice():
    rows, stocks, links, limits = inputs()
    split, evidence = _split(rows, stocks, links, limits)
    assert rows.capacity_mw.iloc[0] == 7623
    assert split.loc[split.technology.eq(KIND)].set_index("node").capacity_mw.to_dict() == {
        "DE00": 6322.84, "LUV1": 1300,
    }
    assert split.capacity_mw.sum() == pytest.approx(rows.capacity_mw.sum() - 0.16)
    assert evidence["rounding_difference_mw"] == -0.16
    assert split.loc[split.node.eq("LUG1")].capacity_mw.tolist() == [27]


@pytest.mark.parametrize("change", ["discharge", "pump", "volume", "missing", "extra", "ntc", "one_way"])
def test_split_requires_compatible_stock_power_and_network(change):
    rows, stocks, links, limits = inputs()
    if change == "discharge":
        limits.loc["DE00", "discharge_mw"] = 7623
    if change == "pump":
        limits.loc["LUV1", "charge_mw"] = 0
    if change == "volume":
        limits.loc["LUV1", "energy_mwh"] = 10000
    if change == "missing":
        stocks = stocks.iloc[:1]
    if change == "extra":
        rows = pd.concat([rows, rows.iloc[:1].assign(node="LUV1")])
    if change == "ntc":
        links.lower_mw.iloc[0][120] = -1100
    if change == "one_way":
        links.upper_mw.iloc[0][:] = 0
    with pytest.raises(ValueError):
        _split(rows, stocks, links, limits)


def test_hydro_split_requires_eraa_anchors(tmp_path):
    with pytest.raises(ValueError, match="requires the ERAA"):
        build_tyndp_scenario(tmp_path, tmp_path / "out", [2030], eraa_hydro_archive="unused")


def test_paired_case_rejects_an_unrelated_change_and_preserves_asset_order():
    control = {"storage": {DE: {"discharge_mw": 7623}, LU: {"initial_mwh": 0.}},
               "profiles": {"2026": {"charge_limit_mw": {LU: 0.}, "discharge_limit_mw": {DE: 7623, LU: 0.},
                                     "maximum_energy_mwh": {LU: 0.}}, "2028": {"discharge_limit_mw": {DE: 6341}}}}
    candidate = {"weather_scenarios": {str(k): v for k, v in BASE_WEATHER.items()},
                 "storage": {LU: {"initial_mwh": 2500.}, DE: {"discharge_mw": 6341}},
                 "profiles": {"2026": {"charge_limit_mw": {LU: 1100}, "discharge_limit_mw": {DE: 6322.84, LU: 1300},
                                       "maximum_energy_mwh": {LU: 5000}}, "2028": {"discharge_limit_mw": {DE: 6341}}}}
    result = _controlled_change(deepcopy(control), deepcopy(candidate))
    assert list(result["storage"]) == [DE, LU]
    assert result["storage"][DE]["discharge_mw"] == 6341
    candidate["profiles"]["2028"]["discharge_limit_mw"][DE] = 6450
    with pytest.raises(ValueError, match="beyond"):
        _controlled_change(control, candidate)
