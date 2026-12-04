import json

import numpy as np
import pandas as pd
import pytest
from scipy.optimize import OptimizeResult

from euroenergy.grid import Grid, _solve_grid_lp, add_hvdc_links, apply_hvdc_ratings, physical_dispatch
from euroenergy.grid_scope_audit import compare_swiss_grid_scopes
from euroenergy.hvdc_replay import _compare_chunk, _read_schedule
from euroenergy.regional_grid import SWISS_BORDERS, _mean_blocks, _regional_grid, _scale_ac_ratings, _solve_chunk


def test_grid_solver_retries_an_optimal_result_with_invalid_residual(monkeypatch):
    methods = []

    def solve(_, *, method, **kwargs):
        methods.append(method)
        value = 5.00016 if method == "highs-ds" else 5.0
        return OptimizeResult(success=True, status=0, x=np.array([value]))

    monkeypatch.setattr("euroenergy.grid.linprog", solve)
    result = _solve_grid_lp(np.array([1.0]), A_eq=np.array([[1.0]]), b_eq=np.array([5.0]))
    assert result.tolist() == [5.0]
    assert methods == ["highs-ds", "highs-ipm"]


def test_regional_cut_reweights_detached_bus_without_losing_scheduled_trade():
    buses = pd.DataFrame({
        "area": ["AT", "CH", "DE-LU", "FR", "IT", "IT", "SI"],
        "x": range(7), "y": 0.0, "is_ac": True, "voltage": 220,
    }, index=["at", "ch", "de", "fr", "it", "detached", "si"])
    branches = pd.DataFrame({
        "bus0": ["ch", "ch", "ch", "ch", "it", "detached"],
        "bus1": ["at", "de", "fr", "it", "si", "si"],
        "rating_mw": [100, 100, 100, 100, 60, 40],
    }, index=["at-link", "de-link", "fr-link", "it-link", "cut-1", "cut-2"])

    grid, allocation, boundary, cut_count, detached = _regional_grid(Grid(buses, branches, {}), ["IT--SI"])

    assert detached == cut_count == 1
    assert set(grid.buses.index) == {"at", "ch", "de", "fr", "it"}
    assert allocation.sum().eq(1).all()
    assert boundary["IT--SI"].to_dict() == {"at": 0.0, "ch": 0.0, "de": 0.0, "fr": 0.0, "it": -1.0}


def test_hourly_observation_requires_all_four_quarters():
    periods = pd.date_range("2026-03-23T00:00Z", periods=7, freq="15min")
    values = pd.DataFrame({"flow": [20, 40, 60, 80, 90, 90, 90]}, index=periods)
    averaged = _mean_blocks(values, 60)
    assert averaged.flow.iloc[0] == 50
    assert pd.isna(averaged.flow.iloc[1])


def test_ac_rating_sensitivity_preserves_reactances_and_controllable_limits():
    branches = pd.DataFrame({
        "kind": ["lines", "transformers", "links", "converters"],
        "rating_mw": [100, 200, 300, 400],
        "susceptance_mw": [50, 60, None, None],
    })
    grid = Grid(pd.DataFrame(), branches, {})

    adjusted = _scale_ac_ratings(grid, 1.1)

    assert adjusted.branches.rating_mw.tolist() == pytest.approx([110, 220, 300, 400])
    pd.testing.assert_series_equal(adjusted.branches.susceptance_mw, branches.susceptance_mw)
    assert grid.branches.rating_mw.tolist() == [100, 200, 300, 400]


def test_supplemental_hvdc_links_transfer_in_both_directions_with_ac_limits_relaxed():
    buses = pd.DataFrame({"is_ac": True}, index=["gb-interior", "gb", "ie"])
    branches = pd.DataFrame([{
        "bus0": "gb-interior", "bus1": "gb", "rating_mw": 600, "kind": "lines", "susceptance_mw": 1000.0,
    }], index=["gb-line"])
    grid = Grid(buses, branches, {})
    links = pd.DataFrame([{"branch": "greenlink", "bus0": "gb", "bus1": "ie", "rating_mw": 500}])
    augmented = add_hvdc_links(grid, links)

    for injection, expected_flow in ((np.array([550, 0, -550]), 500), (np.array([-550, 0, 550]), -500)):
        generation = injection.clip(min=0)
        load = (-injection).clip(min=0)
        flows, dispatch = physical_dispatch(augmented, injection, np.zeros(3), generation, load, enforce_thermal=False)

        assert flows["greenlink"] == pytest.approx(expected_flow)
        assert dispatch.unserved_mw.sum() == pytest.approx(50)

    assert grid.branches.index.tolist() == ["gb-line"]
    with pytest.raises(ValueError, match="new, nonempty branch IDs"):
        add_hvdc_links(augmented, links)


def test_dated_hvdc_cap_binds_in_both_directions_and_stays_within_its_validity(tmp_path):
    buses = pd.DataFrame(index=["it", "me"])
    branches = pd.DataFrame({
        "bus0": ["it"], "bus1": ["me"], "rating_mw": [1200], "kind": ["links"],
        "susceptance_mw": [np.nan],
    }, index=["monita"])
    grid = Grid(buses, branches, {})
    start = pd.Timestamp("2026-03-23T12:00Z")
    end = pd.Timestamp("2026-03-23T12:15Z")
    path = tmp_path / "ratings.csv"
    pd.DataFrame({
        "branch": ["monita"], "rating_mw": [600.5], "valid_from_utc": [start.isoformat()],
        "valid_to_utc": [end.isoformat()], "source": ["Published engineering rating"],
    }).to_csv(path, index=False)

    adjusted, provenance = apply_hvdc_ratings(grid, path, start, end)
    assert provenance["hvdc_operating_ratings"]["monita"]["original_rating_mw"] == 1200
    assert grid.branches.loc["monita", "rating_mw"] == 1200
    for flow in (700, -700):
        injection = np.array([flow, -flow])
        for enforce_thermal in (False, True):
            flows, dispatch = physical_dispatch(
                adjusted, injection, np.zeros(2), injection.clip(min=0), (-injection).clip(min=0), enforce_thermal,
            )
            assert flows["monita"] == pytest.approx(np.sign(flow) * 600.5)
            assert dispatch.unserved_mw.sum() == pytest.approx(99.5)
    with pytest.raises(ValueError, match="entire physical check window"):
        apply_hvdc_ratings(grid, path, end, end + pd.Timedelta(minutes=15))
    with pytest.raises(ValueError, match="existing links or converters"):
        apply_hvdc_ratings(Grid(buses, branches.assign(kind="lines"), {}), path, start, end)


def test_hvdc_schedule_replay_flips_the_branch_direction_and_reports_infeasible_schedules(tmp_path, monkeypatch):
    from euroenergy import hvdc_replay

    setpoints = []

    def trace_dispatch(*args, **kwargs):
        setpoints.append(kwargs.get("hvdc_setpoints"))
        return physical_dispatch(*args, **kwargs)

    monkeypatch.setattr(hvdc_replay, "physical_dispatch", trace_dispatch)
    buses = pd.DataFrame({"area": ["IT", "ME"]}, index=["it", "me"])
    branches = pd.DataFrame({
        "bus0": ["me"], "bus1": ["it"], "rating_mw": [100], "kind": ["links"],
        "susceptance_mw": [np.nan],
    }, index=["cable"])
    grid = Grid(buses, branches, {})
    timeline = pd.date_range("2026-03-23T12:00Z", periods=4, freq="15min", name="utc_start")
    path = tmp_path / "border_exchanges.csv"
    pd.DataFrame({
        "utc_start": timeline, "border": "IT--ME", "origin": "IT", "destination": "ME",
        "simulated_exchange_mw": [50, 50, 101, 80], "fixed_trade_source": "observed",
    }).to_csv(path, index=False)
    targets, border, direction = _read_schedule(path, timeline, grid, "cable")
    powers = np.tile([[80, -80], [0, 30], [80, 0], [0, 80]], (len(timeline), 1, 1))
    powers[1, 1] = 0
    rows = _compare_chunk(grid, "cable", direction, timeline, targets.simulated_exchange_mw, powers)
    assert border == "IT--ME"
    assert rows[0]["free_flow_mw"] == pytest.approx(80)
    assert rows[0]["fixed_flow_mw"] == pytest.approx(50)
    assert rows[0]["fixed_redispatch_up_mw"] == pytest.approx(30)
    assert rows[0]["status"] == "scheduled"
    assert rows[1]["fixed_unserved_mw"] == pytest.approx(30)
    assert rows[1]["status"] == "additional_shortfall"
    assert rows[2]["status"] == "above_rating"
    assert rows[2]["fixed_flow_mw"] is None
    assert rows[3]["fixed_flow_mw"] == rows[3]["free_flow_mw"] == 80
    assert rows[3]["status"] == "scheduled"
    assert setpoints == [None, {"cable": -50}, None, {"cable": -50}, None, None]
    with pytest.raises(ValueError, match="within the ratings"):
        physical_dispatch(grid, *powers[0], enforce_thermal=True, hvdc_setpoints={"cable": -101})


def test_hvdc_headroom_stress_preserves_the_setpoint_and_exposes_a_local_shortfall():
    buses = pd.DataFrame({"area": ["IT", "ME"]}, index=["it", "me"])
    branches = pd.DataFrame({
        "bus0": ["it"], "bus1": ["me"], "rating_mw": [100], "kind": ["links"],
        "susceptance_mw": [np.nan],
    }, index=["cable"])
    grid = Grid(buses, branches, {})
    at = pd.Timestamp("2026-03-23T12:00Z")
    powers = np.array([[[80, -80], [25, 30], [80, 0], [0, 80]]])
    row, = _compare_chunk(grid, "cable", 1, [at], [50], powers, ("ME", 0.5))

    assert row["fixed_flow_mw"] == row["stress_flow_mw"] == 50
    assert row["fixed_unserved_mw"] == 0
    assert row["area_nominal_redispatch_up_mw"] == pytest.approx(30)
    assert row["area_stress_headroom_mw"] == row["area_stress_redispatch_up_mw"] == pytest.approx(15)
    assert row["stress_unserved_mw"] == pytest.approx(15)
    assert row["status"] == "grid_shortfall"


def test_unserved_load_export_distinguishes_thermal_limit_shortfall():
    buses = pd.DataFrame({"area": ["CH", "AT", "DE-LU", "FR", "IT"]}, index=["ch", "at", "de", "fr", "it"])
    branches = pd.DataFrame({
        "bus0": "ch", "bus1": ["at", "de", "fr", "it"],
        "rating_mw": [100, 100, 20, 100], "kind": "lines", "susceptance_mw": 1000,
    })
    period = pd.Timestamp("2026-03-19T00:00Z")
    generation = np.array([40, 0, 0, 0, 0])
    load = np.array([0, 0, 0, 40, 0])
    powers = [(generation - load, np.zeros(5), generation, load)]

    intervals, _, unserved = _solve_chunk(Grid(buses, branches, {}), [period], powers)

    assert intervals[0]["regional_unserved_mw"] == pytest.approx(20)
    assert unserved == [(period, "fr", "FR", 40, 0, 0, 20, 0)]


def test_scope_comparison_uses_common_diagnostic_mask_and_separates_net_flow_error(tmp_path):
    start, end = "2026-03-23T00:00Z", "2026-03-23T02:00Z"
    timeline = pd.date_range(start, end, freq="h", inclusive="left")
    keys = pd.MultiIndex.from_product([timeline, SWISS_BORDERS], names=["utc_start", "border"]).to_frame(index=False)
    pattern = [2, -2, 2, -2]
    for scope, after, eligible in (
        ("regional", [2] * 4 + pattern, [True] * 8),
        ("europe", pattern * 2, [True] * 4 + [False] * 4),
    ):
        folder = tmp_path / scope
        folder.mkdir()
        (folder / "nodal_scorecard.json").write_text(json.dumps({
            "network_scope": scope, "start": start, "end_exclusive": end, "resolution_minutes": 60,
            "market_manifest_sha256": "same market", "operator_sha256": {"physical": "same observations"},
            "grid_diagnostic_periods": 0 if scope == "regional" else 1,
        }), encoding="utf-8")
        keys.assign(
            swissgrid_physical_mw=0.0, market_schedule_mw=1.0, model_before_mw=3.0, model_after_mw=after,
            eligible_for_scoring=eligible,
        ).to_csv(folder / "nodal_border_comparison.csv", index=False)

    report = compare_swiss_grid_scopes(tmp_path / "regional", tmp_path / "europe", tmp_path / "results")
    all_periods = report["samples"]["all_periods"]
    assert all_periods["regional_after"]["net_component_of_squared_error"] == pytest.approx(0.5)
    assert all_periods["europe_after"]["net_component_of_squared_error"] == pytest.approx(0.0)
    clean = report["samples"]["both_without_diagnostics"]
    assert clean["regional_after"]["matched_periods"] == clean["europe_after"]["matched_periods"] == 4
    assert clean["regional_after"]["net_exchange_mae_mw"] == 8
    assert clean["europe_after"]["net_exchange_mae_mw"] == 0
