"""Resume a matched week and preserve independent market inputs at each timestamp."""

import json

import numpy as np
import pandas as pd
import pytest

from euroenergy import balkan_grid_week as week
from euroenergy import balkan_grid_week_audit as score
from euroenergy.grid import Grid


def tiny_inputs(monkeypatch):
    nodes = pd.DataFrame(index=["a", "b"])
    edges = pd.DataFrame({"bus0": ["a"], "bus1": ["b"], "kind": ["lines"],
                          "rating_mw": [100.], "susceptance_mw": [500.]}, index=["line"])
    grid = Grid(nodes, edges, {})
    times = week.study.CLOCK[:2]
    monkeypatch.setattr(week.study, "CLOCK", times)
    samples = {}
    for t in times:
        for case in week.study.CASES:
            headroom = 3. if t == times[1] and case == "both" else 2.
            samples[t, case] = (np.array([0., 10.]), np.array([10., 0.]), np.array([headroom, 0.]),
                                np.zeros(2), np.zeros(2))
    spec = {"forecast_eligible": False, "quarters": len(times), "branches": 1}
    monkeypatch.setattr(week, "setup", lambda *args: (grid, {"a--b": np.ones(1)}, samples, spec))
    return samples, spec


def test_reuse_requires_same_time_and_all_five_bus_arrays(monkeypatch):
    samples, spec = tiny_inputs(monkeypatch)
    work = list(week.tasks(samples, spec))
    assert [row[0] for row in work] == ["000-reference.npz", "000-reference.npz",
                                      "001-reference.npz", "001-both.npz"]
    assert work[0][2]["inputs_sha256"] == work[2][2]["inputs_sha256"] != work[3][2]["inputs_sha256"]
    assert work[0][2]["utc_start"] != work[2][2]["utc_start"]
    assert week.array_digest(np.ones((2, 2))) != week.array_digest(np.ones(4))
    with pytest.raises(ValueError):
        week.array_digest(np.array([np.nan]))


def test_week_resume_rechecks_inputs_arrays_and_summary_without_solving(tmp_path, monkeypatch):
    samples, _ = tiny_inputs(monkeypatch)
    calls = []

    def solve(*_):
        calls.append(True)
        if len(calls) == 2:
            raise RuntimeError("interruption")
        return np.array([10.]), np.zeros((5, 2)), "highs-ipm", 1.5

    monkeypatch.setattr(week.study, "solve", solve)
    with pytest.raises(RuntimeError):
        week.run(None, tmp_path)
    assert len(list(tmp_path.glob("*.npz"))) == 1
    with pytest.raises(ValueError, match="No complete"):
        week.run(None, tmp_path, verify_only=True)
    report = week.run(None, tmp_path)
    assert len(calls) == 4 and len(report["solutions"]) == 4
    assert report["seconds"] == 4.5 and report["distinct_solves"] == 3
    assert week.run(None, tmp_path, verify_only=True) == report and len(calls) == 4
    assert week.run(None, tmp_path) == report and len(calls) == 4
    path = tmp_path / "summary.json"
    changed = {**report, "seconds": 0.}
    path.write_text(json.dumps(changed), encoding="utf-8")
    with pytest.raises(ValueError, match="Previously completed"):
        week.run(None, tmp_path)
    samples[week.study.CLOCK[0], "reference"][2][0] += 1.
    with pytest.raises(ValueError, match="Unverified"):
        week.run(None, tmp_path)
    assert len(calls) == 4


def test_stored_week_point_rejects_replaced_powers_or_solution(tmp_path):
    path = tmp_path / "point.npz"
    spec = {"utc_start": "2026-03-23T00:00:00+00:00", "case": "reference"}
    week.save(path, spec, np.array([10.]), np.zeros((5, 2)), "highs-ipm", 1.)
    with pytest.raises(FileExistsError):
        week.save(path, spec, np.array([10.]), np.zeros((5, 2)), "highs-ipm", 1.)
    with pytest.raises(ValueError, match="Unverified"):
        week.read(path, {**spec, "case": "both"})
    with np.load(path, allow_pickle=False) as pack:
        original = dict(pack)
    np.savez(path, **{**original, "flow": np.array([9.])})
    with pytest.raises(ValueError, match="Unverified"):
        week.read(path, spec)


def test_full_panel_checks_every_quarter_noon_replication_and_paired_changes():
    meters = pd.DataFrame(10., columns=score.audit.BORDERS, index=score.HOURS)
    fields = {"forecast_eligible": False, "market_sha256": week.study.benchmark_hash(),
              "grid_sha256": week.study.GRID_HASH}
    noon = {**fields, "hours_utc": [h.isoformat() for h in score.audit.HOURS],
            "meter": {"net_mw": meters.loc[score.audit.HOURS].to_dict("list"), "evidence_digest": "test"},
            "added_line": {"branch": "test"}, "solutions": {}}
    reports = {}
    for i, key in enumerate(("original", "extended")):
        rows = []
        prior = {}
        for j, case in enumerate(week.study.CASES):
            estimate = 5.+i+2*j
            prior[case] = {"by_border": {k: {"model_mw": [estimate]*7} for k in meters}}
            for h, t in enumerate(week.study.CLOCK):
                rows.append({"utc_start": t.isoformat(), "case": case, "market_case": case, "used": "highs-ipm",
                             "file": f"{h}-{case}.npz", "exports_mw": dict.fromkeys(meters, estimate),
                             "redispatch_mw": 4., "unserved_mw": 0., "artificial_mw": 0.,
                             "residuals": {"balance_mw": 0., "overload_mw": 0., "angle_mw": 0.}})
        noon["solutions"][key+"_highs-ipm"] = prior
        reports[key] = {**fields, "added_crossing": bool(i), "extension": noon["added_line"] if i else None,
                        "solutions": rows, "distinct_solves": len(rows)}
    out = score.compare(reports, meters, noon)
    assert out["combined_change"]["improved"] == 1176 and out["combined_change"]["mae_change_mw"] == -3.
    assert out["topology_changes"]["both"]["mae_change_mw"] == -1.
    assert out["market_changes"]["extended"]["mae_change_mw"] == -2.
    assert out["grids"]["original"]["reference"]["redispatch_mwh"] == 672.
    missing = meters.copy()
    missing.iloc[1, 0] = np.nan
    with pytest.raises(ValueError, match="hourly samples"):
        score.compare(reports, missing, noon)
    control = reports["original"]["solutions"]
    control[48]["exports_mw"]["BG--GR"] += 1.
    with pytest.raises(ValueError, match="noon sample"):
        score.compare(reports, meters, noon)
    control[1]["utc_start"] = control[0]["utc_start"]
    with pytest.raises(ValueError, match="unordered"):
        score.compare(reports, meters, noon)
