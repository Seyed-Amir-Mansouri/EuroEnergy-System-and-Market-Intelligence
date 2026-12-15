"""Circuit evidence, terminal matching, physical feasibility and paired meter scoring."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from euroenergy import balkan_grid as study
from euroenergy import balkan_grid_audit as audit
from euroenergy import balkan_topology as topo
from euroenergy.converter_path import ConverterPath
from euroenergy.grid import Grid
from euroenergy.grid_routing import GridRouting
from euroenergy.sources import _sha256


def test_area_boundary_uses_all_and_only_grid_crossings():
    countries = sorted({c for pair in study.PAIRS for c in pair} | {"TR"})
    buses = pd.DataFrame({"area": countries}, index=countries)
    lines = pd.DataFrame([*study.PAIRS, ("GR", "BG"), ("RO", "IT-South")], columns=["bus0", "bus1"])
    grid = Grid(buses, lines, {})
    cuts = study.boundaries(grid)
    assert list(cuts) == audit.BORDERS
    assert list(cuts["BG--GR"]) == [1, 0, 0, 0, 0, 0, 0, -1, 0]
    lines.loc[9] = ["BG", "TR"]
    with pytest.raises(ValueError, match="Incomplete"):
        study.boundaries(grid)
    with pytest.raises(ValueError, match="No physical"):
        study.boundaries(Grid(buses, lines.drop(index=2), {}))


def test_a11_uses_four_quarters_and_never_averages_a_partial_hour():
    model = pd.DataFrame(0., index=study.TIMES, columns=audit.BORDERS)
    model["BG--GR"] = [5., 1., -8., -2.]*7
    net = {("A11", a, b): pd.Series(0., index=study.CLOCK[::4]) for a, b in study.PAIRS}
    net["A11", "BG", "GR"] += 2.
    meters = audit.observed(net)
    row = audit.errors(audit.hourly(model), meters)
    assert row["border_hours"] == 49 and row["mae_mw"] == pytest.approx(3/7)
    assert row["by_border"]["BG--GR"]["opposite"] == 7
    assert row["by_border"]["BG--GR"]["bias_mw"] == -3.
    assert row["matched_net_exports"]["GR"]["bias_mw"] == 3.
    for bad in (model.iloc[:-1], model.iloc[::-1], model.replace(-8., np.nan), model.iloc[:, ::-1]):
        with pytest.raises(ValueError):
            audit.hourly(bad)
    with pytest.raises(ValueError):
        audit.errors(audit.hourly(model), meters.iloc[::-1])
    net["A11", "BG", "GR"].loc[audit.HOURS[0]] = np.nan
    with pytest.raises(ValueError):
        audit.observed(net)


def test_same_injection_diagnostic_distinguishes_overloads_from_redispatch():
    buses = pd.DataFrame(index=["bg", "gr"])
    lines = pd.DataFrame({"bus0": ["bg", "gr"], "bus1": ["gr", "bg"], "kind": ["lines", "lines"],
                          "rating_mw": [100., 30.], "susceptance_mw": [50., 50.]})
    grid = GridRouting(Grid(buses, lines, {}))
    first = np.full((28, 1), 80.)
    second = np.tile([30., -30.], (28, 1))
    row = audit.line_effect(grid, first, second, {"BG--GR": np.array([1, -1])})
    assert row["quarters_over_limit"] == 28 and row["max_overload_mw"] == pytest.approx(10.)
    assert row["max_abs_bg_gr_change_at_fixed_injections_mw"] == pytest.approx(0.)
    assert row["max_reoptimized_vs_fixed_export_gap_mw"]["BG--GR"] == pytest.approx(20.)
    with pytest.raises(ValueError):
        audit.line_effect(grid, first, second[:-1], {})


def test_receipt_rejects_replaced_result_or_unrequested_algorithm(tmp_path):
    path = tmp_path / "sample.npz"
    np.savez(path, flow=np.zeros(2), actions=np.zeros((5, 2)))
    spec = {"case": "both", "utc_start": study.TIMES[0].isoformat(), "fingerprint": "study"}
    row = {**spec, "seconds": .1, "used": "highs-ipm", "sha256": _sha256(path)}
    path.with_suffix(".json").write_text(json.dumps(row), encoding="utf-8")
    assert audit.receipt(path, spec, "highs-ipm")[0] == row
    for changes, solver in (({"case": "reference"}, "highs-ipm"), ({}, "highs-ds")):
        with pytest.raises(ValueError):
            audit.receipt(path, {**spec, **changes}, solver)
    path.write_bytes(b"changed")
    with pytest.raises(ValueError):
        audit.receipt(path, spec, "highs-ipm")


def test_greek_match_requires_two_shared_lines_and_consistent_voltage():
    ids = [topo.BULGARIA, topo.JUNCTION, topo.GREECE, "gr", "bg"]
    buses = pd.DataFrame({"country": ["BG", "GR", "GR", "GR", "BG"], "x": [25., 24., 24., 23., 22.],
                          "y": 41., "voltage": 400, "dc": "f", "under_construction": "f"}, index=ids)
    lines = pd.DataFrame({"bus0": [topo.JUNCTION, topo.GREECE, "gr", "gr"],
                          "bus1": [topo.BULGARIA, topo.JUNCTION, topo.GREECE, "bg"],
                          "voltage": 400, "under_construction": "f", "circuits": 1,
                          "s_nom": 1200., "length": 34000., "x": 4., "kind": "lines"},
                         index=[topo.NEW, topo.SEGMENT, topo.INLAND, topo.EXISTING])
    old = buses.rename(index=topo.MATCH).assign(area=buses.country.to_numpy(), is_ac=True)
    branches = lines.drop(index=topo.NEW).replace(topo.MATCH)
    grid = Grid(old, branches, {})
    result = topo.link(grid, buses, lines)
    assert result[topo.JUNCTION]["basis"] == "geographic_candidate"
    assert result[topo.BULGARIA]["basis"] == "same_OSM_identifier"
    assert not any(v["operator_confirmed"] for v in result.values())
    for col, value in (("x", 23.), ("country", "BG"), ("voltage", 220), ("under_construction", "t")):
        bad = buses.copy()
        bad.loc[topo.JUNCTION, col] = value
        with pytest.raises(ValueError):
            topo.link(grid, bad, lines)
    branches.loc[topo.INLAND, "bus1"] = "gr"
    with pytest.raises(ValueError, match="Shared Greek"):
        topo.link(grid, buses, lines)


def test_common_branch_comparison_keeps_internal_controls_and_checks_solver_objectives():
    buses = pd.DataFrame({"area": ["GB", "GB"]}, index=["a", "b"])
    branches = pd.DataFrame({"kind": ["links"], "bus0": ["a"], "bus1": ["b"],
                             "rating_mw": [100.]}, index=["internal"])
    grid = Grid(buses, branches, {})
    model = pd.DataFrame(0., index=study.TIMES, columns=audit.BORDERS)
    meters = audit.hourly(model)
    f = np.full((28, 1), 100.)
    u = np.full(28, 10.)
    result = audit.paired((f, model, u, {}), (-f, model, u, {}), meters, grid, same_problem=True)
    assert result["max_quarterly_export_difference_mw"] == 0.
    assert result["max_common_branch_difference_mw"] == 200.
    assert result["largest_branch_change"]["areas"] == ["GB", "GB"]
    with pytest.raises(ValueError, match="objectives"):
        audit.paired((f, model, u, {}), (-f, model, u+1, {}), meters, grid, same_problem=True)


def test_isolated_link_interval_respects_an_ac_bottleneck_and_reversed_converter():
    buses = pd.DataFrame(index=["a", "b", "c", "d"])
    lines = pd.DataFrame({"bus0": ["a", "a", "b", "c"], "bus1": ["b", "c", "d", "d"],
                          "kind": ["lines", "converters", "converters", "links"],
                          "rating_mw": [30., 80., 50., 100.], "susceptance_mw": [20., np.nan, np.nan, np.nan]},
                         index=["ac", "left", "right", "dc"])
    grid = Grid(buses, lines, {})
    routing = GridRouting(grid)
    circuit = ConverterPath(routing, grid, "dc")
    assert circuit.terminals == ["left", "right"]
    np.testing.assert_allclose(circuit.response, [-1., 1., -1., 1.])
    start = np.array([25., 0., 0., 0.])
    lo, hi = circuit.bounds(start)
    np.testing.assert_allclose(lo, [30., -5., 5., -5.])
    np.testing.assert_allclose(hi, [-25., 50., -50., 50.])
    cut = np.eye(4)[[3]]
    np.testing.assert_allclose(routing.limits(start, cut)[0], [lo, hi])
    with pytest.raises(ValueError, match="controllable"):
        ConverterPath(routing, grid, "ac")
    more = pd.concat([lines, lines.loc[["left"]].rename(index={"left": "another"})])
    grid = Grid(buses, more, {})
    with pytest.raises(ValueError, match="isolated"):
        ConverterPath(GridRouting(grid), grid, "dc")


def test_published_physical_panel_reconciles_every_observation_and_pair():
    report = json.loads(Path("docs/benchmarks/march-2026-balkan-grid.json").read_bytes())
    assert not report["forecast_eligible"] and report["market_sha256"] == study.benchmark_hash()
    assert report["grid_sha256"] == study.GRID_HASH and report["quarters_per_case"] == 28
    assert report["hours_utc"] == [t.isoformat() for t in audit.HOURS]
    assert report["crossings"]["BG--GR"] == 1 and not report["added_line"]["operator_rating_verified"]
    assert report["added_line"]["source_receipt_sha256"] == topo.RECEIPT
    assert report["meter"]["product"] == "A11"
    meters = pd.DataFrame(report["meter"]["net_mw"], index=audit.HOURS)
    assert set(report["solutions"]) == {g+"_"+m for g in ("original", "extended") for m in study.METHODS}
    for k, cases in report["solutions"].items():
        assert report["market_changes"][k]["max_common_branch_difference_mw"] == 0.
        for case in study.CASES:
            row = cases[case]
            assert row["seconds"] > 0 and max(row["max_residuals"].values()) <= 1e-4
            model = pd.DataFrame({a: v["model_mw"] for a, v in row["by_border"].items()}, index=audit.HOURS)
            for key, value in audit.errors(model, meters).items():
                if key == "matched_net_exports":
                    for zone in ("BG", "GR"):
                        assert row[key][zone] == pytest.approx(value[zone])
                elif key == "by_border":
                    for border, score in value.items():
                        assert row[key][border]["mae_mw"] == pytest.approx(score["mae_mw"])
                        assert row[key][border]["opposite"] == score["opposite"]
                else:
                    assert row[key] == pytest.approx(value)
    for label in ("original", "extended"):
        row = report["british_control"][label]
        assert row["verified_endpoints"] == 112 and row["solver_quarters_full_range"] == 56
        assert row["max_regional_border_span_mw"] <= 1e-4
        assert row["max_line_difference_at_minimum_abs_link_mw"] <= 1e-4
        assert row["min_line_span_mw"] == pytest.approx(2*row["link_rating_mw"])
