import hashlib
import json

import pandas as pd
import pytest

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.entsoe_schedule import API_URL
from euroenergy.grid import Grid, physical_dispatch
from euroenergy.zonal_flow import EXTERIOR, _cut_signs, _meter_and_schedule, _regional_inputs


TIMES = pd.date_range("2026-03-23T00:00Z", periods=4, freq="15min")


def _grid():
    buses = pd.DataFrame({
        "country": ["NO", "NO", "SE"], "area": ["NO5", "NO2", "SE"],
        "voltage": 300, "x": [1, 2, 3], "y": 61, "is_ac": True,
    }, index=["a", "b", "c"])
    branches = pd.DataFrame({
        "bus0": ["a", "b", "b", "c"], "bus1": ["b", "a", "c", "b"], "rating_mw": [70, 30, 60, 30],
    }, index=["ab", "ba", "bc", "cb"])
    return Grid(buses, branches, {})


def test_cut_direction_and_domestic_imports(tmp_path):
    grid = _grid()
    assert _cut_signs(grid, "NO5", "NO2").to_dict() == {"ab": 1, "ba": -1}
    with pytest.raises(ValueError, match="crossing"):
        _cut_signs(grid, "NO5", "SE")
    data = pd.DataFrame({
        "utc_start": list(TIMES) * 2, "area": ["NO5"] * 4 + ["NO2"] * 4, "demand_mw": [100] * 4 + [200] * 4,
        "unserved_mw": 0, "unmodelled_generation_mw": 0, "unmodelled_absorption_mw": 0,
    })
    data.to_csv(tmp_path / "zonal_clearing.csv", index=False)
    data.assign(generation_mw=90, available_mw=100).to_csv(tmp_path / "generation_dispatch.csv", index=False)
    boundary = pd.DataFrame({"utc_start": TIMES, "origin": "NO2", "destination": "SE", "border": "NO2--SE",
                             "simulated_exchange_mw": -120})
    path = tmp_path / "border_exchanges.csv"
    boundary.to_csv(path, index=False)
    region, powers, cut = _regional_inputs(tmp_path, grid, "NO", ["NO2", "NO5"], TIMES)
    assert region.branches.index.tolist() == ["ab", "ba"]
    assert powers[0, 0].tolist() == pytest.approx([-10, 10])
    assert cut.schedule_excess.tolist() == pytest.approx([20] * 4)
    assert cut.limits["NO2--SE"]["maximum_excess_mw"] == pytest.approx(30)
    assert cut.limits["NO2--SE"]["excess_mwh"] == pytest.approx(30)
    boundary.assign(simulated_exchange_mw=120).to_csv(path, index=False)
    with pytest.raises(ValueError, match="Unbalanced"):
        _regional_inputs(tmp_path, grid, "NO", ["NO2", "NO5"], TIMES)


def test_isolated_boundary_sensitivity_preserves_schedules_and_fails_if_only_path(tmp_path):
    grid = _grid()
    grid.buses.loc["d"] = grid.buses.loc["b"]
    grid.buses.at["d", "x"] = 4
    grid.branches.loc["cd"] = ["c", "d", 120]
    data = pd.DataFrame({
        "utc_start": list(TIMES) * 2, "area": ["NO5"] * 4 + ["NO2"] * 4, "demand_mw": 100,
        "unserved_mw": 0, "unmodelled_generation_mw": 0, "unmodelled_absorption_mw": 0,
    })
    data.to_csv(tmp_path / "zonal_clearing.csv", index=False)
    data.assign(generation_mw=60, available_mw=80).to_csv(tmp_path / "generation_dispatch.csv", index=False)
    pd.DataFrame({"utc_start": TIMES, "origin": "NO2", "destination": "SE", "border": "NO2--SE",
                  "simulated_exchange_mw": -80}).to_csv(tmp_path / "border_exchanges.csv", index=False)
    args = (tmp_path, grid, "NO", ["NO2", "NO5"], TIMES)
    _, powers, cut = _regional_inputs(*args, exclude_isolated=True)
    assert cut.excluded_paths == {"cd": {"bus": "d", "rating_mw": 120.0}}
    assert cut.limits["NO2--SE"]["rating_sum_mw"] == 90
    assert powers[0, 0].tolist() == pytest.approx([-40, 40, 0])
    assert powers[0, 3].tolist() == pytest.approx([100, 100, 0])
    grid.branches.drop(index=["bc", "cb"], inplace=True)
    with pytest.raises(ValueError, match="boundary schedules"):
        _regional_inputs(*args, exclude_isolated=True)


def test_net_exchange_reallocation_respects_domestic_and_external_ratings(tmp_path):
    grid = _grid()
    grid.branches["kind"] = "lines"
    grid.branches["susceptance_mw"] = [70, 30, 60, 30]
    grid.branches.loc["cb", "bus1"] = "a"
    market = pd.DataFrame({
        "utc_start": list(TIMES) * 2, "area": ["NO5"] * 4 + ["NO2"] * 4, "demand_mw": 100,
        "unserved_mw": 0, "unmodelled_generation_mw": 0, "unmodelled_absorption_mw": 0,
    })
    market.to_csv(tmp_path / "zonal_clearing.csv", index=False)
    market.assign(generation_mw=60, available_mw=60).to_csv(tmp_path / "generation_dispatch.csv", index=False)
    pd.DataFrame({
        "utc_start": list(TIMES) * 2, "origin": ["NO2"] * 4 + ["NO5"] * 4, "destination": "SE",
        "border": ["NO2--SE"] * 4 + ["NO5--SE"] * 4, "simulated_exchange_mw": [-80] * 4 + [0] * 4,
    }).to_csv(tmp_path / "border_exchanges.csv", index=False)
    region, powers, boundary = _regional_inputs(tmp_path, grid, "NO", ["NO2", "NO5"], TIMES, preserve_net=True)
    assert region.buses.index[-1] == EXTERIOR
    assert powers[0, :, -1].tolist() == pytest.approx([80, 0, 0, 0])
    assert boundary.schedule_excess[0] == pytest.approx(20)
    anchor = (boundary.anchor(region), boundary.targets[0])
    flows, buses = physical_dispatch(region, *powers[0], enforce_thermal=True, border_anchor=anchor)
    assert flows.loc[["bc", "cb"]].tolist() == pytest.approx([60, 20], abs=1e-4)
    assert boundary.changes(flows, 0).tolist() == pytest.approx([-20, 20], abs=1e-4)
    assert buses.balance_residual_mw.abs().max() < 1e-5
    assert buses.unserved_mw.sum() == 0
    assert grid.branches.at["cb", "bus0"] == "c"
    with pytest.raises(ValueError, match="national net"):
        boundary.changes(flows + 1, 0)


def test_directional_validation_uses_raw_meter_and_schedule_checksums(tmp_path):
    entries = []
    for kind in ("A11", "A09"):
        for a, b in (("NO2", "NO5"), ("NO5", "NO2")):
            value = (10 if a == "NO2" else 60) * (1 if kind == "A11" else 2)
            step = 15 if kind == "A11" else 60
            raw = f"""<Document><type>{kind}</type><TimeSeries>
              <out_Domain.mRID>{BIDDING_ZONE_EIC[a]}</out_Domain.mRID>
              <in_Domain.mRID>{BIDDING_ZONE_EIC[b]}</in_Domain.mRID>
              <businessType>A66</businessType><contract_MarketAgreement.type>A01</contract_MarketAgreement.type>
              <quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>A03</curveType>
              <Period><timeInterval><start>2026-03-23T00:00Z</start><end>2026-03-23T01:00Z</end></timeInterval>
              <resolution>PT{step}M</resolution><Point><position>1</position><quantity>{value}</quantity></Point>
              </Period></TimeSeries></Document>""".encode()
            name = f"{kind}-{a}-to-{b}.xml"
            (tmp_path / name).write_bytes(raw)
            entries.append({"file": name, "sha256": hashlib.sha256(raw).hexdigest()})
    (tmp_path / "source-receipt.json").write_text(json.dumps({"source": API_URL, "series": entries}))
    meter, schedule = _meter_and_schedule(tmp_path, "NO5", "NO2", TIMES)
    assert meter.tolist() == [50] * 4
    assert schedule.tolist() == [100] * 4
    (tmp_path / "A11-NO2-to-NO5.xml").write_text("different")
    with pytest.raises(ValueError, match="Unverified"):
        _meter_and_schedule(tmp_path, "NO5", "NO2", TIMES)
