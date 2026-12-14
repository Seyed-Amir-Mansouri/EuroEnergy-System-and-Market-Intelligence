import gzip
import json
from io import BytesIO
from pathlib import Path
from shutil import copytree
from types import SimpleNamespace
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pytest

from euroenergy import scenario_run, tyndp_prosumer
from euroenergy.chronological import ChronologicalMarket, DailyActivationLimit, DailyWeightedActivationLimit
from euroenergy.clearing import Market
from euroenergy.flow_based import FlowBasedDomain
from euroenergy.forecast_benchmark import ACTUAL, STRUCTURAL, _score, run_forecast_benchmark
from euroenergy.grid import Grid
from euroenergy.price_drivers import run_price_driver_study
from euroenergy.scenario_adequacy import screen_scenario_adequacy
from euroenergy.scenario_audit import audit_scenario_archive
from euroenergy.scenario_checkpoint import recover_scenario_checkpoint
from euroenergy.scenario_compare import compare_scenarios
from euroenergy.scenario_grid import run_scenario_grid_check, seed_scenario_from_replay
from euroenergy.scenario_run import (
    _solve_identical_hours, _storage_minimum_envelope, _stores, export_scenario_archive, run_chronological_scenario,
)
from euroenergy.sources import _sha256
from euroenergy.tyndp_kpi import _calendar_year_windows, _hourly_price_references


START = "2026-03-23T12:00Z"
END = "2026-03-23T12:15Z"


def test_price_drivers_show_a_wind_and_transfer_interaction(tmp_path):
    replay = tmp_path / "replay"
    replay.mkdir()
    (replay / "summary.json").write_text(json.dumps({"start": START, "end_exclusive": END}))
    pd.DataFrame({"utc_start": START, "area": ["A", "B"], "demand_mw": [0, 100]}).to_csv(
        replay / "zonal_clearing.csv", index=False,
    )
    pd.DataFrame({
        "utc_start": START, "offer": ["wind", "local", "cheap", "expensive"], "area": ["A", "B", "B", "B"],
        "fuel": ["wind", "wind", "gas", "gas"], "available_mw": [0, 20, 50, 100], "price": [0, 0, 35, 70],
    }).to_csv(replay / "generation_dispatch.csv", index=False)
    pd.DataFrame({
        "utc_start": [START], "border": ["A--B"], "origin": ["A"], "destination": ["B"],
        "fixed_trade": [False], "lower_mw": [0], "upper_mw": [20],
    }).to_csv(replay / "border_exchanges.csv", index=False)
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps({
        "drivers": {"wind": [{"field": "available_mw", "ids": ["wind"], "add": 40}],
                    "grid": [{"field": "upper_mw", "ids": ["A--B"], "add": 30}]},
        "combinations": [["wind", "grid"]],
    }), encoding="utf-8")
    output = tmp_path / "output"
    run_price_driver_study(replay, cases, output)
    prices = pd.read_csv(output / "prices.csv").set_index(["case", "area"])
    assert prices.loc[("baseline", "B"), "price_eur_per_mwh"] == pytest.approx(70)
    assert prices.loc[("wind", "B"), "price_change_eur_per_mwh"] == pytest.approx(0)
    assert prices.loc[("wind+grid", "B"), "interaction_eur_per_mwh"] == pytest.approx(-35)
    assert prices.loc[("wind+grid", "B"), "net_import_change_mw"] == pytest.approx(40)
    transfers = pd.read_csv(output / "exchanges.csv").set_index("case")
    assert bool(transfers.loc["wind", "new_limit_touch"])


def test_flow_based_market_uses_latest_complete_domain_available_before_cutoff():
    rows = (
        "utc_start,available_at_utc,constraint,area,ptdf,ram_mw\n"
        f"{START},2026-03-22T09:00Z,retired,A,1,1\n"
        f"{START},2026-03-22T10:00Z,active,A,1,20\n"
        f"{START},2026-03-22T11:00Z,active,A,1,500\n"
    )
    timeline = pd.DatetimeIndex([pd.Timestamp(START)])
    domain = FlowBasedDomain.from_vintages(rows.encode(), timeline, ["A", "B"], pd.Timestamp("2026-03-22T10:30Z"))
    assert domain.at(timeline[0]).ram_mw.to_dict() == {"active": 20}
    assert domain.available_at.iloc[0] == pd.Timestamp("2026-03-22T10:00Z")


def test_battery_cannot_dissipate_negative_price_energy_by_cycling():
    offers = pd.DataFrame({"area": ["A"], "price": [0.0]})
    corridors = pd.DataFrame(columns=["origin", "destination"])
    stores = _stores({"battery": {"area": "A", "kind": "battery", "charge_mw": 5, "discharge_mw": 5,
                                  "energy_mwh": 2, "initial_mwh": 2, "charge_efficiency": 0.9,
                                  "discharge_efficiency": 0.9, "retained_value_eur_per_mwh": 0}})
    optimizer = ChronologicalMarket(Market(["A"], offers, corridors), stores)
    empty = np.empty((1, 0))
    result = optimizer.solve(np.array([[1.0]]), np.array([[10.0]]), np.array([[-50.0]]),
                             empty, empty, np.zeros((1, 1)), np.array([2.0]))
    assert result["repriced"]
    assert result["charge"][0, 0] == pytest.approx(0)
    assert result["discharge"][0, 0] == pytest.approx(0)
    assert result["energy"][0, 0] == pytest.approx(2)


def test_chronological_dispatch_reports_inconsistent_fixed_exchange_separately():
    offers = pd.DataFrame({"area": ["A", "B"], "price": [20.0, 30.0]})
    corridors = pd.DataFrame({"origin": ["A"], "destination": ["B"]})
    optimizer = ChronologicalMarket(Market(["A", "B"], offers, corridors), _stores({}))
    result = optimizer.solve(np.array([[0.0, 5.0]]), np.zeros((1, 2)), np.array([[20.0, 30.0]]),
                             np.array([[10.0]]), np.array([[10.0]]), np.empty((1, 0)), np.empty(0))

    assert result["exchange"].tolist() == [[10.0]]
    assert result["unserved"].tolist() == [[0.0, 0.0]]
    assert result["unmodelled_generation_mw"].tolist() == [[10.0, 0.0]]
    assert result["unmodelled_absorption_mw"].tolist() == [[0.0, 5.0]]
    assert result["residual"] < 1e-6


def test_chronological_dispatch_retries_physical_problem_without_presolve(monkeypatch):
    from euroenergy import chronological

    original = chronological.linprog
    presolves = []

    def solver(*args, **kwargs):
        presolve = kwargs["options"]["presolve"]
        presolves.append(presolve)
        if presolve:
            return SimpleNamespace(success=False, status=2)
        return original(*args, **kwargs)

    monkeypatch.setattr(chronological, "linprog", solver)
    offers = pd.DataFrame({"area": ["A"], "price": [20.0]})
    corridors = pd.DataFrame(columns=["origin", "destination"])
    optimizer = ChronologicalMarket(Market(["A"], offers, corridors), _stores({}))
    empty = np.empty((1, 0))
    result = optimizer.solve(np.array([[5.0]]), np.array([[10.0]]), np.array([[20.0]]),
                             empty, empty, empty, np.empty(0))
    assert presolves == [True, False]
    assert result["generation"].tolist() == [[5.0]]
    assert result["unmodelled_generation_mw"].tolist() == [[0.0]]


def test_demand_response_counts_partial_dispatch_as_a_full_quarter():
    offers = pd.DataFrame({"area": ["A", "A"], "price": [0.0, 0.0]}, index=["response", "gas"])
    corridors = pd.DataFrame(columns=["origin", "destination"])
    optimizer = ChronologicalMarket(Market(["A"], offers, corridors), _stores({}))
    empty = np.empty((3, 0))
    available = np.array([[10., 10.], [10., 10.], [10., 10.]])
    prices = np.array([[10., 100.], [10., 50.], [10., 30.]])
    result = optimizer.solve(np.full((3, 1), 2.), available, prices, empty, empty, empty, np.empty(0),
                             daily_activation_limits=[DailyActivationLimit(0, 3, 0, 1)],
                             certify_demand_response_with_lp=True)
    assert result["repriced"]
    np.testing.assert_array_equal(result["generation"], [[2., 0.], [0., 2.], [0., 2.]])
    assert result["price"][1:, 0].tolist() == [50., 30.]


def test_weighted_demand_response_uses_fraction_of_each_intervals_availability():
    offers = pd.DataFrame({"area": ["A", "A"], "price": [0., 0.]}, index=["response", "gas"])
    corridors = pd.DataFrame(columns=["origin", "destination"])
    optimizer = ChronologicalMarket(Market(["A"], offers, corridors), _stores({}))
    empty = np.empty((3, 0))
    available = np.array([[10., 10.], [4., 10.], [0., 10.]])
    result = optimizer.solve(np.array([[4.], [4.], [4.]]), available,
                             np.array([[10., 100.], [10., 50.], [10., 30.]]), empty, empty, empty, np.empty(0),
                             daily_weighted_activation_limits=[DailyWeightedActivationLimit(0, 3, 0, 0.25)])
    np.testing.assert_allclose(result["generation"], [[4., 0.], [2.4, 1.6], [0., 4.]])
    assert not result["repriced"]


@pytest.mark.parametrize("reject_first_relaxation", [False, True])
def test_duration_can_be_certified_by_feasible_dispatch_and_lp_bound(monkeypatch, reject_first_relaxation):
    from euroenergy import chronological

    original = chronological.linprog
    bounded_calls = []

    def solver(*args, **kwargs):
        bounded = "A_ub" in kwargs
        bounded_calls.append(bounded)
        if reject_first_relaxation and bounded and len(bounded_calls) <= 2:
            return SimpleNamespace(success=False, status=2)
        return original(*args, **kwargs)

    monkeypatch.setattr(chronological, "linprog", solver)
    offers = pd.DataFrame({"area": ["A", "A"], "price": [0.0, 0.0]}, index=["response", "gas"])
    corridors = pd.DataFrame(columns=["origin", "destination"])
    optimizer = ChronologicalMarket(Market(["A"], offers, corridors), _stores({}))
    empty = np.empty((2, 0))
    result = optimizer.solve(np.array([[9.9999], [0.0001]]), np.full((2, 2), 10.), np.array([[10., 100.], [10., 100.]]),
                             empty, empty, empty, np.empty(0),
                             daily_activation_limits=[DailyActivationLimit(0, 2, 0, 1)],
                             certify_demand_response_with_lp=True)
    assert result["demand_response_lp_certified"]
    assert not result["repriced"]
    assert result["integer_objective_gap_eur"] == pytest.approx(0.00225)
    np.testing.assert_array_equal(result["generation"], [[9.9999, 0.], [0., 0.0001]])
    assert bounded_calls == ([True, True, False, True, False] if reject_first_relaxation else [True, False])


@pytest.mark.parametrize("weighted", [False, True])
@pytest.mark.parametrize("opening_used", [False, True])
def test_duration_budget_carries_across_commit_boundary_and_resume(tmp_path, monkeypatch, weighted, opening_used):
    start, stop = "2030-01-01T23:00Z", "2030-01-03T01:00Z"
    gas_prices = [0.] * 96
    gas_prices[0], gas_prices[92] = 100., 40.
    config = {
        "name": "daily activation", "basis": "Illustrative UTC demand-response day",
        "market": {"available_at_utc": start, "areas": ["A"], "offers": {"response": "A", "gas": "A"},
                   "corridors": {}},
        "technology": {"response": "demand response", "gas": "Gas"},
        "profiles": {"year": {"demand_mw": {"A": 5}, "available_mw": {"response": 10, "gas": 10},
                             "offer_eur_per_mwh": {"response": 1, "gas": gas_prices},
                             "lower_mw": {}, "upper_mw": {}, "inflow_mw": {}}},
        "phases": [{"from_utc": start, "profiles_by_month": ["year"] * 12}],
    }
    key = "demand_response_max_daily_weighted_hours_by_profile" if weighted else "demand_response_max_daily_hours_by_profile"
    config[key] = {"year": {"response": 0.25}}
    if opening_used:
        config["opening_demand_response_usage"] = {
            "utc_start": start,
            "duration_hours": {} if weighted else {"response": 0.25},
            "weighted_hours": {"response": 0.25} if weighted else {},
        }
    source = tmp_path / "scenario.json"
    source.write_text(json.dumps(config), encoding="utf-8")
    baseline, output = tmp_path / "baseline", tmp_path / "interrupted"
    expected = run_chronological_scenario(source, baseline, start, stop, compact=True, use_cache=False)
    original_solve = ChronologicalMarket.solve

    def interrupted(*args, **kwargs):
        if len(args[1]) < 96:
            raise ValueError("Interrupted dispatch")
        return original_solve(*args, **kwargs)

    with monkeypatch.context() as context:
        context.setattr(ChronologicalMarket, "solve", interrupted)
        with pytest.raises(ValueError, match="Resume from"):
            run_chronological_scenario(source, output, start, stop, compact=True, use_cache=False)
    checkpoint, = output.glob("scenario-checkpoint-*")
    actual = run_chronological_scenario(source, output, start, stop, compact=True, use_cache=False, resume_from=checkpoint)
    hours_key = "weighted_demand_response_hours" if weighted else "duration_limited_demand_response_hours"
    total_hours = 0.5 if weighted else 0.75
    if opening_used:
        total_hours -= 0.125 if weighted else 0.25
        assert actual["opening_demand_response_usage"] == config["opening_demand_response_usage"]
    assert actual[hours_key] == expected[hours_key] == {"response": total_hours}
    audit = audit_scenario_archive(output, source, tmp_path / "audit.json")["demand_response_budgets"]
    checked = audit["weighted" if weighted else "duration"]
    assert checked["used_hours_by_offer"] == actual[hours_key]
    assert checked["checked_offer_days"] == 3
    assert audit["partial_utc_days"] == ["2030-01-01", "2030-01-03"]
    with ZipFile(output / "scenario_windows.zip") as resumed, ZipFile(baseline / "scenario_windows.zip") as full:
        for member in full.namelist():
            assert resumed.read(member) == full.read(member)
    export_scenario_archive(output, source, tmp_path / "csv", start, stop)
    generation = pd.read_csv(tmp_path / "csv" / "generation.csv.gz")
    dispatch_times = ["2030-01-01T23:00Z", "2030-01-02T00:00Z", "2030-01-03T00:00Z"]
    if weighted:
        dispatch_times.insert(2, "2030-01-02T23:00Z")
    if opening_used:
        dispatch_times.pop(0)
    response = generation.loc[generation.offer.eq("response") & generation.generation_mw.gt(0), "utc_start"]
    assert pd.to_datetime(response, utc=True).tolist() == pd.to_datetime(dispatch_times, utc=True).tolist()


def test_compact_scenario_resumes_with_the_same_committed_dispatch(tmp_path, monkeypatch):
    start, stop = "2027-01-01T00:00Z", "2027-01-04T00:00Z"
    source = Path(__file__).parents[1] / "data" / "illustrative-scenario.json"
    baseline, output = tmp_path / "baseline", tmp_path / "interrupted"
    expected = run_chronological_scenario(source, baseline, start, stop, compact=True, use_cache=False)
    original_solve = ChronologicalMarket.solve
    calls = 0

    def interrupted(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ValueError("Interrupted dispatch")
        return original_solve(*args, **kwargs)

    monkeypatch.setattr(ChronologicalMarket, "solve", interrupted)
    with pytest.raises(ValueError, match="Resume from"):
        run_chronological_scenario(source, output, start, stop, compact=True, use_cache=False)
    checkpoint, = output.glob("scenario-checkpoint-*")
    assert not (output / "summary.json").exists()
    monkeypatch.setattr(ChronologicalMarket, "solve", original_solve)
    with pytest.raises(ValueError, match="same scenario and run settings"):
        run_chronological_scenario(source, output, start, stop, lookahead_hours=72, compact=True, use_cache=False,
                                   resume_from=checkpoint)
    actual = run_chronological_scenario(source, output, start, stop, compact=True, use_cache=False, resume_from=checkpoint)
    assert actual["end_storage_mwh"] == expected["end_storage_mwh"]
    assert actual["market_unserved_mwh"] == expected["market_unserved_mwh"]
    assert (output / "window_index.csv").read_bytes() == (baseline / "window_index.csv").read_bytes()
    with ZipFile(output / "scenario_windows.zip") as resumed, ZipFile(baseline / "scenario_windows.zip") as full:
        assert resumed.namelist() == full.namelist()
        for member in resumed.namelist():
            assert resumed.read(member) == full.read(member)


def test_compact_recovery_discards_tail_beyond_the_committed_window(tmp_path, monkeypatch):
    start, stop = "2027-01-01T23:00Z", "2027-01-04T00:00Z"
    inputs = Path(__file__).parents[1] / "data" / "illustrative-scenario.json"
    baseline = tmp_path / "baseline"
    expected = run_chronological_scenario(inputs, baseline, start, stop, compact=True, use_cache=False)
    record_progress = scenario_run._record_compact_progress
    snapshot = tmp_path / "stopped"

    def copy_staged_run(staging, *args):
        record_progress(staging, *args)
        copytree(staging, snapshot)
        for name in (scenario_run.ARCHIVE_NAME, scenario_run.INDEX_NAME):
            with (snapshot / name).open("ab") as stream:
                stream.write(b"partial write after the last commit")
        raise RuntimeError("Stopped after journal commit")

    with monkeypatch.context() as context:
        context.setattr(scenario_run, "_record_compact_progress", copy_staged_run)
        with pytest.raises(RuntimeError, match="Stopped after journal commit"):
            run_chronological_scenario(inputs, tmp_path / "interrupted", start, stop, compact=True, use_cache=False)

    corrupt = tmp_path / "corrupt"
    copytree(snapshot, corrupt)
    with (corrupt / scenario_run.ARCHIVE_NAME).open("r+b") as stream:
        stream.write(b"bad!")
    with pytest.raises(ValueError, match="invalid compact archive header"):
        recover_scenario_checkpoint(corrupt, inputs, tmp_path / "invalid-checkpoint")
    assert not (tmp_path / "invalid-checkpoint").exists()

    checkpoint = tmp_path / "checkpoint"
    receipt = recover_scenario_checkpoint(snapshot, inputs, checkpoint)
    assert receipt["committed_quarters"] == 96
    assert receipt["resumes_at_utc"] == "2027-01-02T23:00:00+00:00"
    assert (snapshot / scenario_run.INDEX_NAME).read_bytes().endswith(b"partial write after the last commit")
    output = tmp_path / "resumed"
    actual = run_chronological_scenario(inputs, output, start, stop, compact=True, use_cache=False, resume_from=checkpoint)
    assert {key: value for key, value in actual.items() if key != "runtime_seconds"} == {
        key: value for key, value in expected.items() if key != "runtime_seconds"
    }
    assert (output / scenario_run.INDEX_NAME).read_bytes() == (baseline / scenario_run.INDEX_NAME).read_bytes()
    with ZipFile(output / scenario_run.ARCHIVE_NAME) as resumed, ZipFile(baseline / scenario_run.ARCHIVE_NAME) as full:
        assert resumed.namelist() == full.namelist()
        for member in full.namelist():
            assert resumed.read(member) == full.read(member)


def test_weekly_replay_profile_aligns_to_utc_weekday_in_a_compact_export(tmp_path):
    template = "2026-03-23T00:00Z"
    periods = pd.date_range(template, periods=7 * 96, freq="15min")
    replay = tmp_path / "replay"
    replay.mkdir()
    (replay / "summary.json").write_text(json.dumps({"start": template, "end_exclusive": "2026-03-30T00:00Z"}))
    pd.DataFrame({"utc_start": periods, "area": "A", "demand_mw": periods.dayofweek + 1}).to_csv(
        replay / "zonal_clearing.csv", index=False,
    )
    pd.DataFrame({"utc_start": periods, "offer": "gas", "area": "A", "fuel": "gas", "available_mw": 10,
                  "price": 20}).to_csv(replay / "generation_dispatch.csv", index=False)
    (replay / "border_exchanges.csv").write_text("utc_start,border,origin,destination,lower_mw,upper_mw\n")
    inputs = tmp_path / "weekly.json"
    start, stop = "2027-01-03T23:45Z", "2027-01-04T00:15Z"
    seed_scenario_from_replay(replay, template, start, inputs, template_days=7)
    archive, export = tmp_path / "archive", tmp_path / "export"
    run_chronological_scenario(inputs, archive, start, stop, compact=True)
    export_scenario_archive(archive, inputs, export, start, stop)

    prices = pd.read_csv(export / "prices.csv.gz")
    assert prices.demand_mw.tolist() == [7.0, 1.0]
    assert prices.unmodelled_generation_mw.tolist() == [0.0, 0.0]
    assert prices.unmodelled_absorption_mw.tolist() == [0.0, 0.0]


def test_coupled_scenario_prices_directed_conversion_and_audits_each_carrier(tmp_path):
    start, stop = "2050-01-01T00:00Z", "2050-01-01T01:00Z"
    case = {
        "name": "coupled balances", "basis": "Illustrative electricity and hydrogen",
        "market": {
            "available_at_utc": start, "areas": ["A", "B", "H2:A"], "offers": {"wind": "A"},
            "hydrogen_areas": ["H2:A"], "corridors": {"electrolyzer": ["A", "H2:A"], "turbine": ["H2:A", "B"]},
            "conversion_links": {
                "electrolyzer": {"efficiency": 0.75, "cost_eur_per_mwh_received": 2},
                "turbine": {"efficiency": 0.5, "cost_eur_per_mwh_received": 4},
            },
        },
        "technology": {"wind": "Wind"},
        "profiles": {"year": {
            "demand_mw": {"A": 0, "B": [3] + [0] * 95, "H2:A": [2, 20, 2, 2] + [0] * 92},
            "available_mw": {"wind": 20}, "offer_eur_per_mwh": {"wind": 30},
            "lower_mw": {"electrolyzer": 0, "turbine": 0}, "upper_mw": {"electrolyzer": 20, "turbine": 20},
            "inflow_mw": {},
        }},
        "phases": [{"from_utc": start, "profiles_by_month": ["year"] * 12}],
    }
    inputs = tmp_path / "inputs.json"
    inputs.write_text(json.dumps(case), encoding="utf-8")
    archive, export = tmp_path / "archive", tmp_path / "export"
    summary = run_chronological_scenario(inputs, archive, start, stop, compact=True)
    audit = audit_scenario_archive(archive, inputs, tmp_path / "audit.json")
    assert summary["market_unserved_mwh"] == audit["market_unserved_mwh"] == 0
    assert summary["hydrogen_balance"]["unserved_mwh"] == audit["hydrogen_balance"]["unserved_mwh"] == 1.25
    export_scenario_archive(archive, inputs, export, start, stop)
    prices = pd.read_csv(export / "prices.csv.gz")
    np.testing.assert_allclose(prices.iloc[:3].price_eur_per_mwh, [30, 88, 42])
    assert prices.iloc[:3].carrier.tolist() == ["electricity", "electricity", "hydrogen"]
    exchanges = pd.read_csv(export / "exchanges.csv.gz")
    np.testing.assert_allclose(exchanges.iloc[:2].received_mw, [8, 3])
    pair = compare_scenarios(archive, archive, tmp_path / "comparison", carrier="hydrogen")
    assert (pair["carrier"], pair["areas"], pair["baseline"]["unserved_mwh"]) == ("hydrogen", 1, 1.25)
    case["profiles"]["year"]["lower_mw"]["electrolyzer"] = -1
    inputs.write_text(json.dumps(case), encoding="utf-8")
    with pytest.raises(ValueError, match="nonnegative input flow"):
        run_chronological_scenario(inputs, tmp_path / "reverse", start, stop, compact=True)


def test_coupled_dispatch_excludes_profitable_simultaneous_storage_cycling():
    offers = pd.DataFrame({"area": ["A"], "price": [0.0]}, index=["wind"])
    corridors = pd.DataFrame({"origin": ["A"], "destination": ["H2:A"]}, index=["electrolyzer"])
    market = Market(["A", "H2:A"], offers, corridors, hydrogen_areas=["H2:A"],
                    conversion_links={"electrolyzer": {"efficiency": 0.75, "cost_eur_per_mwh_received": 0}})
    stores = _stores({"tank": {"area": "H2:A", "kind": "battery", "charge_mw": 20, "discharge_mw": 20,
                              "energy_mwh": 1, "initial_mwh": 0, "charge_efficiency": 0.8, "discharge_efficiency": 1,
                              "retained_value_eur_per_mwh": 0}})
    result = ChronologicalMarket(market, stores).solve(
        np.zeros((4, 2)), np.full((4, 1), 100.0), np.full((4, 1), -30.0),
        np.zeros((4, 1)), np.full((4, 1), 100.0), np.zeros((4, 1)), np.zeros(1),
    )
    assert result["generation"].sum() * 0.25 == pytest.approx(1 / (0.75 * 0.8))
    np.testing.assert_allclose(result["discharge"], 0)
    assert result["energy"][-1, 0] == pytest.approx(1)
    assert result["repriced"] is True
    assert result["integer_objective_gap_eur"] <= 1e-5


def test_synthetic_fuels_share_the_carbon_budget_across_commits_and_resume(tmp_path, monkeypatch):
    start, stop = "2050-01-01T00:00Z", "2050-01-03T00:00Z"
    case = {
        "name": "synthetic fuel carbon limit", "basis": "Synthetic fuels in hydrogen-equivalent energy",
        "market": {
            "available_at_utc": start, "areas": ["A", "H2:A", "sng", "eliquid"], "hydrogen_areas": ["H2:A"],
            "synthetic_fuel_areas": ["sng", "eliquid"],
            "offers": {"hydrogen": "H2:A", "gas_import": "sng", "liquid_import": "eliquid"},
            "corridors": {"gas_synthesis": ["H2:A", "sng"], "liquid_synthesis": ["H2:A", "eliquid"]},
            "conversion_links": {name: {"efficiency": 1.0, "cost_eur_per_mwh_received": 0.0}
                                 for name in ("gas_synthesis", "liquid_synthesis")},
        },
        "technology": {"hydrogen": "Hydrogen", "gas_import": "Import", "liquid_import": "Import"},
        "profiles": {"year": {
            "demand_mw": {"A": 0, "H2:A": 0, "sng": 1, "eliquid": 1},
            "available_mw": {"hydrogen": 2, "gas_import": 1, "liquid_import": 1},
            "offer_eur_per_mwh": {"hydrogen": [10] * 24 + [20] * (8760 - 24), "gas_import": 30, "liquid_import": 25},
            "lower_mw": {"gas_synthesis": 0, "liquid_synthesis": 0},
            "upper_mw": {"gas_synthesis": 1, "liquid_synthesis": 1}, "inflow_mw": {},
        }},
        "phases": [{"from_utc": start, "profiles_by_month": ["year"] * 12}],
        "aggregate_identical_hours": True,
        "synthetic_fuel_carbon": {"year": 2050, "limit_tonnes": 2.4,
                                 "tonnes_per_mwh_by_corridor": {"gas_synthesis": 0.1, "liquid_synthesis": 0.3}},
    }
    inputs = tmp_path / "synthetic.json"
    inputs.write_text(json.dumps(case), encoding="utf-8")
    archive = tmp_path / "archive"
    solve = ChronologicalMarket.solve

    def interrupted(self, demand, *args, **kwargs):
        if len(demand) in (24, 96):
            raise ValueError("Interrupted dispatch")
        return solve(self, demand, *args, **kwargs)

    with monkeypatch.context() as context:
        context.setattr(ChronologicalMarket, "solve", interrupted)
        with pytest.raises(ValueError, match="Resume from"):
            run_chronological_scenario(inputs, archive, start, stop, compact=True)
    checkpoint, = archive.glob("scenario-checkpoint-*")
    summary = run_chronological_scenario(inputs, archive, start, stop, compact=True, resume_from=checkpoint)
    audit = audit_scenario_archive(archive, inputs, tmp_path / "audit.json")
    assert audit["synthetic_fuel_carbon_tonnes"] == summary["synthetic_fuel_carbon_tonnes"]
    assert audit["synthetic_fuel_carbon_tonnes"] == pytest.approx({"limit": 2.4, "used": 2.4})
    assert audit["synthetic_fuel_balance"]["unserved_mwh"] == 0
    pair = compare_scenarios(archive, archive, tmp_path / "comparison", carrier="synthetic fuel")
    assert pair["areas"] == 2
    export = tmp_path / "export"
    export_scenario_archive(archive, inputs, export, start, stop)
    exchanges = pd.read_csv(export / "exchanges.csv.gz")
    np.testing.assert_allclose(exchanges.loc[exchanges.border == "gas_synthesis", "received_mw"], [1] * 96 + [0] * 96)
    np.testing.assert_allclose(exchanges.loc[exchanges.border == "liquid_synthesis", "received_mw"], 0)


@pytest.mark.parametrize("dated_factors", ([2, 3, 2, 3] * 24, [3] * 96))
def test_hybrid_heat_uses_the_dated_cop_in_dispatch_and_exports(tmp_path, dated_factors):
    start, stop = "2050-01-01T00:00Z", "2050-01-01T01:00Z"
    case = {
        "name": "hybrid heat", "basis": "Heat pump and gas boiler merit order",
        "market": {
            "available_at_utc": start, "areas": ["A", "heat:A"], "heat_areas": ["heat:A"],
            "offers": {"power": "A", "gas boiler": "heat:A"}, "corridors": {"heat pump": ["A", "heat:A"]},
            "variable_conversions": ["heat pump"],
            "conversion_links": {"heat pump": {"efficiency": 1.0, "cost_eur_per_mwh_received": 0.0,
                                               "cost_eur_per_mwh_drawn": 20.0}},
        },
        "technology": {"power": "Gas", "gas boiler": "methane heat boiler"},
        "profiles": {"year": {
            "demand_mw": {"A": 1, "heat:A": 6}, "available_mw": {"power": 20, "gas boiler": 10},
            "offer_eur_per_mwh": {"power": 40, "gas boiler": 25}, "lower_mw": {"heat pump": 0},
            "upper_mw": {"heat pump": 10}, "inflow_mw": {},
        }},
        "phases": [{"from_utc": start, "profiles_by_month": ["year"] * 12}],
        "conversion_factors_by_profile": {"year": {"heat pump": dated_factors}},
        "aggregate_identical_hours": True,
    }
    inputs = tmp_path / "heat.json"
    inputs.write_text(json.dumps(case), encoding="utf-8")
    archive = tmp_path / "archive"
    summary = run_chronological_scenario(inputs, archive, start, stop, compact=True)
    audit = audit_scenario_archive(archive, inputs, tmp_path / "audit.json")
    assert audit["heat_balance"]["unserved_mwh"] == 0
    assert summary["equivalent_hourly_lp_windows"] == int(dated_factors[0] == 3)
    adequacy = screen_scenario_adequacy(archive, inputs, tmp_path / "adequacy")
    assert adequacy["heat"]["minimum_shortfall_mwh"] == 0
    export = tmp_path / "export"
    export_scenario_archive(archive, inputs, export, start, stop)
    exchange = pd.read_csv(export / "exchanges.csv.gz")
    pumps = np.array(dated_factors[:4]) == 3
    np.testing.assert_allclose(exchange.exchange_mw, np.where(pumps, 2, 0))
    np.testing.assert_allclose(exchange.received_mw, np.where(pumps, 6, 0))
    assert compare_scenarios(archive, archive, tmp_path / "comparison", carrier="heat")["areas"] == 1


def test_prosumer_distribution_charges_only_grid_withdrawals(tmp_path, monkeypatch):
    start, stop = "2050-01-01T00:00Z", "2050-01-01T02:00Z"
    case = {
        "name": "prosumer retail tariff", "basis": "Illustrative rooftop PV and heat",
        "market": {
            "available_at_utc": start, "areas": ["A", "heat:A"], "heat_areas": ["heat:A"],
            "offers": {"power": "A", "A:Solar_PV_Rooftop": "A", "boiler": "heat:A"},
            "corridors": {"heat pump": ["A", "heat:A"]}, "variable_conversions": ["heat pump"],
            "conversion_links": {"heat pump": {"efficiency": 1.0, "cost_eur_per_mwh_received": 0.0,
                                               "cost_eur_per_mwh_drawn": 100.0}},
        },
        "technology": {"power": "Gas", "A:Solar_PV_Rooftop": "solar", "boiler": "methane heat boiler"},
        "profiles": {"2050": {
            "demand_mw": {"A": [14.0] * 8760, "heat:A": 4.0},
            "available_mw": {"power": 20.0, "A:Solar_PV_Rooftop": [7.0] + [0.0] * 8759, "boiler": 10.0},
            "offer_eur_per_mwh": {"power": 20.0, "A:Solar_PV_Rooftop": 0.0, "boiler": 40.0},
            "lower_mw": {"heat pump": 0.0}, "upper_mw": {"heat pump": 2.0}, "inflow_mw": {},
        }},
        "conversion_factors_by_profile": {"2050": {"heat pump": 2.0}},
        "phases": [{"from_utc": start, "profiles_by_month": ["2050"] * 12}],
        "weather_scenarios": {"2050": "WS092"},
    }
    inputs = tmp_path / "aggregate.json"
    inputs.write_text(json.dumps(case), encoding="utf-8")
    reference = tmp_path / "reference"
    reference.mkdir()
    series = {"source_prosumer_connection": 4.0, "source_prosumer_and_ev": 4.0, "demand": 10.0}
    for label, amount in series.items():
        np.savez(reference / f"{label}_hourly_mw.npz", A=np.full(8760, amount))
    line = tmp_path / "Line-data.zip"
    line.write_bytes(b"fixture")
    manifest = {"target_year": 2050, "weather_scenario": "WS092", "input_sha256": {line.name: _sha256(line)}}
    manifest.update({label: {"sha256": _sha256(reference / f"{label}_hourly_mw.npz")} for label in series if label != "demand"})
    (reference / "summary.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(tyndp_prosumer, "_prosumer_wheeling", lambda _: {"A": (100.0, 0.0)})

    split = tmp_path / "split"
    baseline, candidate = tmp_path / "baseline", tmp_path / "candidate"
    tyndp_prosumer.build_tyndp_prosumer_scenario(inputs, reference, tmp_path, split, 2050, "WS092")
    run_chronological_scenario(inputs, baseline, start, stop, compact=True)
    run_chronological_scenario(split / "scenario.json", candidate, start, stop, compact=True)
    audit = audit_scenario_archive(candidate, split / "scenario.json", tmp_path / "audit.json")
    assert audit["heat_balance"]["unserved_mwh"] == 0
    pair = compare_scenarios(baseline, candidate, tmp_path / "pair", carrier="electricity")
    assert pair["areas"] == 1
    export_scenario_archive(candidate, split / "scenario.json", tmp_path / "export", start, stop)
    dispatch = pd.read_csv(tmp_path / "export" / "exchanges.csv.gz")
    np.testing.assert_allclose(dispatch.loc[dispatch.border == "heat pump", "received_mw"], [4] * 4 + [0] * 4)
    np.testing.assert_allclose(dispatch.loc[dispatch.border == "distribution:import:A", "exchange_mw"], [0] * 4 + [4] * 4)
    np.testing.assert_allclose(dispatch.loc[dispatch.border == "distribution:export:A", "exchange_mw"], [1] * 4 + [0] * 4)


def test_scenario_relief_changes_only_fixed_schedules_in_the_requested_direction(tmp_path):
    start, stop = "2035-01-01T00:00Z", "2035-01-01T01:00Z"
    config = {
        "name": "directional schedule test", "basis": "Illustrative market with four delivery quarters",
        "market": {"available_at_utc": start, "areas": ["A", "B"], "offers": {"a": "A", "b": "B"},
                   "corridors": {"border": ["A", "B"]}},
        "technology": {"a": "Gas", "b": "Gas"},
        "profiles": {"normal": {"demand_mw": {"A": 20., "B": 10.}, "available_mw": {"a": 40., "b": 12.},
                                "offer_eur_per_mwh": {"a": 15., "b": 10.}, "inflow_mw": {},
                                "lower_mw": {"border": [-10, 10, -10, -2] + [0] * 92},
                                "upper_mw": {"border": [-10, 10, -2, -2] + [0] * 92}}},
        "phases": [{"from_utc": start, "profiles_by_month": ["normal"] * 12}],
        "variants": {"reverse_only": {"fixed_schedule_relief_mw": {"border": {"reverse": 6}}}},
    }
    inputs = tmp_path / "inputs.json"
    inputs.write_text(json.dumps(config), encoding="utf-8")
    archive, export = tmp_path / "archive", tmp_path / "export"
    summary = run_chronological_scenario(inputs, archive, start, stop, variants=("reverse_only",), compact=True)
    export_scenario_archive(archive, inputs, export, start, stop)

    exchange = pd.read_csv(export / "exchanges.csv.gz")
    assert exchange.lower_mw.tolist() == [-10., 10., -10., -2.]
    assert exchange.upper_mw.tolist() == [-4., 10., -2., 0.]
    assert exchange.exchange_mw.iat[0] == pytest.approx(-4.)
    assert summary["market_unserved_mwh"] == pytest.approx(0.5)
    assert summary["fixed_schedule_relief_mw"] == {"border": {"reverse": 6}}


def test_hourly_scenario_weather_preserves_utc_clock_through_leap_day(tmp_path):
    source = Path(__file__).parents[1] / "data" / "illustrative-scenario.json"
    config = json.loads(source.read_text())
    for profile in config["profiles"].values():
        demand = profile["demand_mw"]["INLAND"]
        hourly = [demand[hour % 24] if isinstance(demand, list) else demand for hour in range(365 * 24)]
        hourly[58 * 24 + 23] = 100
        hourly[59 * 24] = 110
        profile["demand_mw"]["INLAND"] = hourly
    case = tmp_path / "annual.json"
    case.write_text(json.dumps(config))
    output = tmp_path / "scenario"
    run_chronological_scenario(case, output, "2028-02-29T23:30Z", "2028-03-01T00:30Z")
    prices = pd.read_csv(output / "prices.csv.gz").query("area == 'INLAND'")
    assert prices.demand_mw.tolist() == [100, 100, 110, 110]


def test_tyndp_year_can_span_non_midnight_commit_windows():
    start, stop = pd.Timestamp("2040-01-01T00:00Z"), pd.Timestamp("2041-01-01T00:00Z")
    clock = pd.date_range(start - pd.Timedelta(hours=1), stop, freq="D")
    windows = pd.DataFrame({"utc_start": clock, "utc_end": clock + pd.Timedelta(days=1), "intervals": 96})
    selected = _calendar_year_windows(windows, start, stop)
    assert selected.intervals.sum() == 35_040
    counts = selected.set_index("utc_start")[["quarter_offset", "intervals"]]
    assert counts.loc[start].tolist() == [4, 92]
    assert counts.loc["2040-02-28T23:00Z"].tolist() == [0, 4]
    assert counts.loc["2040-03-01T00:00Z"].tolist() == [4, 92]
    assert counts.loc["2040-12-31T23:00Z"].tolist() == [0, 4]
    assert selected.utc_end.iat[-1] == stop
    before = pd.Timestamp("2040-02-28T23:15Z")
    after = pd.Timestamp("2040-03-01T01:00Z")
    partial = _calendar_year_windows(windows, before, after)
    assert partial.quarter_offset.tolist() == [1, 4]
    assert partial.intervals.tolist() == [3, 4]


def test_tyndp_price_weights_match_subzones_to_published_country_price(tmp_path):
    profile = tmp_path / "official_hourly.npz"
    (tmp_path / "summary.json").write_text(json.dumps({"year": 2050, "weather_scenario": "WS091"}))
    np.savez(profile, **{
        "DE00:price": np.full(8760, 40), "IT:price": np.full(8760, 50),
        "DE00:native_load": np.full(8760, 10), "ITN1:native_load": np.full(8760, 4),
        "ITCN:native_load": np.full(8760, 6), "IT:native_load": np.full(8760, 10),
        "LUF1:native_load": np.full(8760, 2), "CH00:native_load": np.full(8760, 3),
    })
    zones = ["DE00", "ITCN", "ITN1", "LUF1", "CH00"]
    mappings, _, weights, unmatched = _hourly_price_references(profile, 2050, zones)
    assert mappings == {"DE00": [0], "IT": [1, 2]}
    np.testing.assert_array_equal(weights["DE00"], np.full(8760, 10))
    np.testing.assert_array_equal(weights["IT"], np.full(8760, 10))
    assert unmatched.sum() == 17520


@pytest.mark.parametrize("interpolate", [False, True])
def test_dated_storage_limits_are_enforced_and_archived_across_a_phase_change(tmp_path, interpolate):
    source = Path(__file__).parents[1] / "data" / "illustrative-scenario.json"
    config = json.loads(source.read_text())
    template = config["profiles"][config["phases"][0]["profiles_by_month"][0]]
    before = json.loads(json.dumps(template))
    after = json.loads(json.dumps(template))
    for profile in (before, after):
        profile.update({
            "charge_limit_mw": {name: row["charge_mw"] for name, row in config["storage"].items()},
            "discharge_limit_mw": {name: row["discharge_mw"] for name, row in config["storage"].items()},
            "minimum_energy_mwh": dict.fromkeys(config["storage"], 0),
            "maximum_energy_mwh": {name: row["energy_mwh"] for name, row in config["storage"].items()},
        })
    for field in ("charge_limit_mw", "discharge_limit_mw", "maximum_energy_mwh"):
        before[field]["battery"] = 0
    config["profiles"] = {"before": before, "after": after}
    config["phases"] = [{"from_utc": "2027-01-01T00:00Z", "profiles_by_month": ["before"] * 12},
                        {"from_utc": "2027-01-02T00:00Z", "profiles_by_month": ["after"] * 12}]
    config["interpolate_dated_storage"] = interpolate
    case = tmp_path / "dated-storage.json"
    case.write_text(json.dumps(config))
    output = tmp_path / "scenario"
    summary = run_chronological_scenario(case, output, "2027-01-01T00:00Z", "2027-01-03T00:00Z", compact=True)
    assert summary["dated_storage_limits"] is True
    with ZipFile(output / "scenario_windows.zip") as archive:
        with archive.open("windows/1.npz") as member, np.load(BytesIO(member.read())) as arrays:
            maximum = after["discharge_limit_mw"]["battery"]
            limits = np.zeros(96) if not interpolate else np.repeat(np.arange(24) * (maximum / 24), 4)
            np.testing.assert_allclose(arrays["discharge_limit_mw"][:96, 0], limits)
            assert np.all(arrays["discharge_limit_mw"][96:, 0] == maximum)
            maximum_energy = after["maximum_energy_mwh"]["battery"]
            upper = np.zeros(96) if not interpolate else np.arange(1, 97) * maximum_energy / 96
            np.testing.assert_allclose(arrays["maximum_energy_mwh"][:96, 0], upper)
            assert np.all(arrays["energy"][:96, 0] <= upper + 1e-8)


def test_storage_minimum_is_reachable_before_it_enters_dispatch_lookahead():
    timeline = pd.date_range("2030-01-01T00:00Z", periods=4, freq="15min")
    store = pd.DataFrame({"charge_efficiency": [1.0]}, index=["reservoir"])
    profiles = {"test": [[np.zeros(4)] for _ in range(10)]}
    profiles["test"][5][0] = np.full(4, 4.0)
    profiles["test"][8][0] = np.array([0, 0, 0, 5])
    profiles["test"][9][0] = np.full(4, 10.0)
    reserve = _storage_minimum_envelope(profiles, np.full(4, "test"),
                                        {4: np.arange(4)}, timeline, store)
    assert reserve[:, 0].tolist() == [2.0, 3.0, 4.0, 5.0]


def test_scenario_replay_uses_the_declared_full_storage_envelope(tmp_path):
    profile_start, start, stop = "2030-01-01T00:00Z", "2030-01-01T00:45Z", "2030-01-01T01:00Z"
    config = {
        "name": "storage envelope", "basis": "Replay ends before a hard storage minimum",
        "market": {"available_at_utc": profile_start, "areas": ["A"], "offers": {"gas": "A"}, "corridors": {}},
        "technology": {"gas": "Gas"},
        "storage": {"reservoir": {"area": "A", "kind": "reservoir", "charge_mw": 0, "discharge_mw": 10,
                                   "energy_mwh": 20, "initial_mwh": 3, "charge_efficiency": 1,
                                   "discharge_efficiency": 1, "retained_value_eur_per_mwh": 0}},
        "profiles": {"year": {"demand_mw": {"A": 0}, "available_mw": {"gas": 0}, "offer_eur_per_mwh": {"gas": 0},
                             "lower_mw": {}, "upper_mw": {}, "inflow_mw": {"reservoir": 4},
                             "charge_limit_mw": {"reservoir": 0}, "discharge_limit_mw": {"reservoir": 10},
                             "minimum_energy_mwh": {"reservoir": [0, 5] + [0] * 22},
                             "maximum_energy_mwh": {"reservoir": 20}}},
        "phases": [{"from_utc": profile_start, "profiles_by_month": ["year"] * 12}],
        "storage_minimum_envelope_utc": {"start": profile_start, "end_exclusive": "2030-01-01T02:00Z"},
    }
    inputs = tmp_path / "scenario.json"
    inputs.write_text(json.dumps(config), encoding="utf-8")
    archive = tmp_path / "scenario"
    result = run_chronological_scenario(inputs, archive, start, stop, compact=True)
    assert result["storage_minimum_envelope_utc"]["end_exclusive"] == "2030-01-01T02:00:00+00:00"
    with ZipFile(archive / "scenario_windows.zip") as windows:
        with np.load(BytesIO(windows.read("windows/1.npz")), allow_pickle=False) as data:
            np.testing.assert_array_equal(data["minimum_energy_mwh"][:, 0], [4])

    config["storage_minimum_envelope_utc"]["end_exclusive"] = start
    inputs.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="The storage minimum envelope must cover"):
        run_chronological_scenario(inputs, tmp_path / "invalid", start, stop, compact=True)


def test_penalized_reservoir_target_preserves_physical_balance_and_exports_deficit(tmp_path):
    start, stop = "2030-01-01T00:00Z", "2030-01-01T01:00Z"
    config = {
        "name": "reservoir target", "basis": "One-hour scarcity case",
        "market": {"available_at_utc": start, "areas": ["A"], "offers": {"gas": "A"}, "corridors": {}},
        "technology": {"gas": "Gas"},
        "storage": {"reservoir": {"area": "A", "kind": "reservoir", "charge_mw": 0, "discharge_mw": 10,
                                   "energy_mwh": 20, "initial_mwh": 10, "charge_efficiency": 1,
                                   "discharge_efficiency": 1, "retained_value_eur_per_mwh": 0}},
        "profiles": {"year": {"demand_mw": {"A": 10}, "available_mw": {"gas": 0},
                             "offer_eur_per_mwh": {"gas": 100}, "lower_mw": {}, "upper_mw": {},
                             "inflow_mw": {"reservoir": 0}, "charge_limit_mw": {"reservoir": 0},
                             "discharge_limit_mw": {"reservoir": 10}, "minimum_energy_mwh": {"reservoir": 10},
                             "maximum_energy_mwh": {"reservoir": 20}}},
        "phases": [{"from_utc": start, "profiles_by_month": ["year"] * 12}],
        "aggregate_identical_hours": True,
    }
    inputs = tmp_path / "scenario.json"
    inputs.write_text(json.dumps(config), encoding="utf-8")
    hard = run_chronological_scenario(inputs, tmp_path / "hard", start, stop, compact=True)
    assert hard["market_unserved_mwh"] == pytest.approx(10)

    config["reservoir_minimum_penalty_eur_per_mwh"] = {"reservoir": 3600}
    inputs.write_text(json.dumps(config), encoding="utf-8")
    archive, export = tmp_path / "soft", tmp_path / "export"
    soft = run_chronological_scenario(inputs, archive, start, stop, compact=True)
    assert soft["market_unserved_mwh"] == 0
    assert soft["market_artificial_balance_intervals"] == 0
    assert soft["equivalent_hourly_lp_windows"] == 1
    assert soft["reservoir_minimum_targets"]["reservoir"]["total_checkpoint_deficit_mwh"] == pytest.approx(10)
    audit = audit_scenario_archive(archive, inputs, tmp_path / "legacy-reservoir-audit.json")
    assert audit["reservoir_target_checks"]["reservoir"] == {
        "checkpoints": 1, "penalty_eur_per_mwh": 3600, "total_checkpoint_deficit_mwh": pytest.approx(10),
        "maximum_checkpoint_deficit_mwh": pytest.approx(10), "checkpoint_penalty_eur": pytest.approx(36000),
    }
    export_scenario_archive(archive, inputs, export, start, stop)
    storage = pd.read_csv(export / "storage.csv.gz")
    np.testing.assert_allclose(storage.end_energy_mwh, [7.5, 5, 2.5, 0])
    np.testing.assert_allclose(storage.reservoir_minimum_deficit_mwh, [0, 0, 0, 10])

    config["profiles"]["year"]["minimum_energy_mwh"]["reservoir"] = 4
    config["reservoir_minimum_target_mwh_by_profile"] = {"year": {"reservoir": [0, 0, 0, 8] + [0] * 92}}
    inputs.write_text(json.dumps(config), encoding="utf-8")
    archive = tmp_path / "separate"
    separate = run_chronological_scenario(inputs, archive, start, stop, compact=True)
    assert separate["market_unserved_mwh"] == pytest.approx(4)
    assert separate["end_storage_mwh"]["reservoir"] == pytest.approx(4)
    assert separate["reservoir_minimum_targets"]["reservoir"]["total_checkpoint_deficit_mwh"] == pytest.approx(4)
    assert separate["equivalent_hourly_lp_windows"] == 1
    with ZipFile(archive / "scenario_windows.zip") as windows:
        with np.load(BytesIO(windows.read("windows/1.npz")), allow_pickle=False) as data:
            np.testing.assert_allclose(data["minimum_energy_mwh"][:, 0], [4, 4, 4, 4])
            np.testing.assert_allclose(data["reservoir_minimum_target_mwh"][:, 0], [0, 0, 0, 8])

    config["reservoir_minimum_target_mwh_by_profile"]["year"]["reservoir"] = [0] * 95 + [8]
    config["reservoir_minimum_target_year_by_profile"] = {"year": 2030}
    inputs.write_text(json.dumps(config), encoding="utf-8")
    archive = tmp_path / "calendar-target"
    annual = run_chronological_scenario(
        inputs, archive, "2030-12-31T23:00Z", "2031-01-02T00:00Z", compact=True,
    )
    assert annual["reservoir_minimum_target_year_by_profile"] == {"year": 2030}
    audit = audit_scenario_archive(archive, inputs, tmp_path / "calendar-reservoir-audit.json")
    assert audit["reservoir_target_checks"]["reservoir"]["checkpoints"] == 1
    with ZipFile(archive / "scenario_windows.zip") as windows:
        with np.load(BytesIO(windows.read("windows/1.npz")), allow_pickle=False) as data:
            np.testing.assert_array_equal(data["minimum_energy_mwh"][:, 0], np.full(100, 4))
            target = np.zeros(100)
            target[3] = 8
            np.testing.assert_array_equal(data["reservoir_minimum_target_mwh"][:, 0], target)
        with np.load(BytesIO(windows.read("windows/2.npz")), allow_pickle=False) as data:
            np.testing.assert_array_equal(data["reservoir_minimum_target_mwh"][:, 0], np.zeros(4))

    config["profiles"]["next"] = config["profiles"]["year"]
    config["phases"].append({"from_utc": "2031-01-01T00:00Z", "profiles_by_month": ["next"] * 12})
    config["reservoir_minimum_target_mwh_by_profile"]["next"] = {"reservoir": [0] * 95 + [8]}
    config["reservoir_minimum_target_year_by_profile"]["next"] = 2031
    config["reservoir_minimum_penalty_eur_per_mwh_by_profile"] = {"next": {"reservoir": 15}}
    inputs.write_text(json.dumps(config), encoding="utf-8")
    archive = tmp_path / "calendar-target-penalties"
    result = run_chronological_scenario(
        inputs, archive, "2030-12-31T23:00Z", "2031-01-02T00:00Z", compact=True,
    )
    assert result["equivalent_hourly_lp_windows"] == 2
    with ZipFile(archive / "scenario_windows.zip") as windows:
        with np.load(BytesIO(windows.read("windows/1.npz")), allow_pickle=False) as data:
            target[99] = 8
            np.testing.assert_array_equal(data["reservoir_minimum_target_mwh"][:, 0], target)
            penalty = np.zeros(100)
            penalty[[3, 99]] = [3600, 15]
            np.testing.assert_array_equal(data["reservoir_minimum_penalty_eur_per_mwh"][:, 0], penalty)

    audit = audit_scenario_archive(archive, inputs, tmp_path / "profile-penalty-audit.json")
    checked = audit["reservoir_target_checks"]["reservoir"]
    assert checked["checkpoints"] == 2
    assert checked["total_checkpoint_deficit_mwh"] == pytest.approx(4)
    assert checked["checkpoint_penalty_eur"] == pytest.approx(4 * 15)

    source = archive / "scenario_windows.zip"
    replacement = tmp_path / "changed-target.zip"
    with ZipFile(source) as original, ZipFile(replacement, "w") as changed:
        for member in original.namelist():
            contents = original.read(member)
            if member == "windows/2.npz":
                with np.load(BytesIO(contents), allow_pickle=False) as data:
                    arrays = dict(data)
                arrays["reservoir_minimum_target_mwh"][-1, 0] += 1
                arrays["reservoir_minimum_deficit_mwh"][-1, 0] += 1
                buffer = BytesIO()
                np.savez(buffer, **arrays)
                contents = buffer.getvalue()
            changed.writestr(member, contents)
    replacement.replace(source)
    output = tmp_path / "incorrect-checkpoint-audit.json"
    with pytest.raises(ValueError, match="reservoir_minimum_target_mwh for reservoir at 2031-01-01T23:45"):
        audit_scenario_archive(archive, inputs, output)
    assert not output.exists()

    config["reservoir_minimum_target_year_by_profile"] = {"missing": 2030}
    inputs.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="Reservoir target years require an explicit target profile"):
        run_chronological_scenario(inputs, tmp_path / "invalid", start, stop, compact=True)


def test_scenario_selects_the_terminal_water_value_from_the_last_lookahead_profile(tmp_path):
    start, boundary, stop = "2030-01-01T00:00Z", "2030-01-02T00:00Z", "2030-01-03T00:00Z"
    profile = {"demand_mw": {"A": 1}, "available_mw": {"gas": 1}, "offer_eur_per_mwh": {"gas": 40},
               "lower_mw": {}, "upper_mw": {}, "inflow_mw": {"reservoir": 0}}
    config = {
        "name": "dated water value", "basis": "Two identical demand days with different terminal objectives",
        "market": {"available_at_utc": start, "areas": ["A"], "offers": {"gas": "A"}, "corridors": {}},
        "technology": {"gas": "Gas"},
        "storage": {"reservoir": {"area": "A", "kind": "reservoir", "charge_mw": 0, "discharge_mw": 1,
                                   "energy_mwh": 24, "initial_mwh": 12, "charge_efficiency": 1,
                                   "discharge_efficiency": 1, "retained_value_eur_per_mwh": 80}},
        "profiles": {"before": {**profile, "offer_eur_per_mwh": {"gas": 65}}, "after": profile},
        "phases": [{"from_utc": start, "profiles_by_month": ["before"] * 12},
                   {"from_utc": boundary, "profiles_by_month": ["after"] * 12}],
        "reservoir_terminal_value_eur_per_mwh_by_profile": {"after": {"reservoir": 0}},
        "aggregate_identical_hours": True,
    }
    inputs = tmp_path / "scenario.json"
    inputs.write_text(json.dumps(config), encoding="utf-8")
    outputs = tmp_path / "run"
    result = run_chronological_scenario(inputs, outputs, start, stop, lookahead_hours=24)
    state = pd.read_csv(outputs / "storage.csv.gz").end_energy_mwh
    assert state.iloc[95] == pytest.approx(12)
    assert state.iloc[-1] == pytest.approx(0)
    assert result["equivalent_hourly_lp_windows"] == 2
    assert result["reservoir_terminal_value_eur_per_mwh_by_profile"] == {"after": {"reservoir": 0}}
    crossing = tmp_path / "crossing"
    run_chronological_scenario(inputs, crossing, start, stop, lookahead_hours=48)
    assert pd.read_csv(crossing / "storage.csv.gz").end_energy_mwh.iloc[95] == pytest.approx(0)


@pytest.mark.parametrize("days,empty_after", [(365, [False, False, True]), (366, [False, True, True])])
def test_daily_terminal_water_values_follow_the_calendar_and_cache(tmp_path, days, empty_after):
    start, stop = "2040-02-28T00:00Z", "2040-03-02T00:00Z"
    profile = {"demand_mw": {"A": 1}, "available_mw": {"gas": 1}, "offer_eur_per_mwh": {"gas": 40},
               "lower_mw": {}, "upper_mw": {}, "inflow_mw": {"reservoir": 0}}
    values = [80] * days
    values[59] = 0
    config = {
        "name": "seasonal water value", "basis": "One profile with calendar-dated terminal objectives",
        "market": {"available_at_utc": start, "areas": ["A"], "offers": {"gas": "A"}, "corridors": {}},
        "technology": {"gas": "Gas"}, "profiles": {"year": profile},
        "storage": {"reservoir": {"area": "A", "kind": "reservoir", "charge_mw": 0, "discharge_mw": 1,
                                   "energy_mwh": 24, "initial_mwh": 12, "charge_efficiency": 1,
                                   "discharge_efficiency": 1, "retained_value_eur_per_mwh": 80}},
        "phases": [{"from_utc": start, "profiles_by_month": ["year"] * 12}],
        "reservoir_terminal_value_eur_per_mwh_by_profile": {"year": {"reservoir": values}},
    }
    inputs = tmp_path / "scenario.json"
    inputs.write_text(json.dumps(config), encoding="utf-8")
    archive = tmp_path / "run"
    result = run_chronological_scenario(inputs, archive, start, stop, lookahead_hours=24, compact=True)
    export_scenario_archive(archive, inputs, tmp_path / "csv", start, stop)
    state = pd.read_csv(tmp_path / "csv" / "storage.csv.gz").end_energy_mwh
    np.testing.assert_allclose(state.iloc[95::96], [0 if empty else 12 for empty in empty_after])
    assert result["exact_repeated_windows"] == (1 if days == 365 else 0)
    report = audit_scenario_archive(archive, inputs, tmp_path / "audit.json")
    assert report["terminal_water_value_windows_checked"] == 3


def test_identical_hour_lp_reconstructs_quarter_hour_generation_and_cost(monkeypatch):
    offers = pd.DataFrame({"area": ["A"], "price": [0.0]}, index=["gas"])
    optimizer = ChronologicalMarket(Market(["A"], offers, pd.DataFrame(columns=["origin", "destination"])), _stores({}))
    empty = np.zeros((8, 0))
    arrays = [np.repeat([[5.0], [8.0]], 4, axis=0), np.full((8, 1), 10.0), np.full((8, 1), 40.0), empty, empty, empty]
    direct = optimizer.solve(*arrays, np.zeros(0))
    compressed = _solve_identical_hours(optimizer, arrays, np.zeros(0), None)
    np.testing.assert_array_equal(compressed["generation"], direct["generation"])
    np.testing.assert_array_equal(compressed["price"], direct["price"])
    arrays[0][1] = 4
    assert _solve_identical_hours(optimizer, arrays, np.zeros(0), None) is None

    def failed_hourly(*args, **kwargs):
        raise ValueError("Chronological dispatch failed")

    arrays[0][1] = arrays[0][0]
    monkeypatch.setattr(optimizer, "solve", failed_hourly)
    assert _solve_identical_hours(optimizer, arrays, np.zeros(0), None) is None


def test_identical_hour_lp_certifies_whole_hour_activation_and_defers_partial_budget():
    offers = pd.DataFrame({"area": ["A", "A"], "price": [0.0, 0.0]}, index=["response", "gas"])
    corridors = pd.DataFrame(columns=["origin", "destination"])
    optimizer = ChronologicalMarket(Market(["A"], offers, corridors), _stores({}))
    demand = np.repeat([[9.9999], [0.0001]], 4, axis=0)
    available = np.full((8, 2), 10.0)
    prices = np.tile([10., 100.], (8, 1))
    empty = np.empty((8, 0))
    arrays = demand, available, prices, empty, empty, empty
    budget = DailyActivationLimit(0, 8, 0, 4)
    result = _solve_identical_hours(optimizer, arrays, np.empty(0), None, daily_activation_limits=[budget],
                                    certify_demand_response_with_lp=True)
    assert result["demand_response_lp_certified"]
    assert result["integer_objective_gap_eur"] == pytest.approx(0.009)
    assert budget.active_quarters(result["generation"]) == budget.quarters
    np.testing.assert_array_equal(result["generation"][4:, 1], np.full(4, 0.0001))

    partial_budget = DailyActivationLimit(0, 8, 0, 3)
    assert _solve_identical_hours(optimizer, arrays, np.empty(0), None, daily_activation_limits=[partial_budget],
                                  certify_demand_response_with_lp=True) is None


def test_conditioned_region_apportions_load_using_unmodified_native_demand(tmp_path):
    from euroenergy.tyndp_scenario import _condition_on_published_outputs

    dashboard = tmp_path / "official-hourly.npz"
    np.savez(dashboard, **{"ITN1:fixed_load": [10, 0], "IT:electrolyzer_load": [20, 20],
                          "ITN1:nuclear_output": [3, 5]})
    native = {"ITN1": np.array([4.0, 7.0]), "ITCS": np.array([6.0, 3.0])}
    available = {"ITN1:Nuclear:-": 4.0}
    conditioned, evidence = _condition_on_published_outputs(dashboard, native, available, {"ITN1:Nuclear:-": "Nuclear"})

    np.testing.assert_array_equal(native["ITN1"], [4, 7])
    np.testing.assert_array_equal(conditioned["ITN1"], [22, 21])
    np.testing.assert_array_equal(conditioned["ITCS"], [18, 9])
    np.testing.assert_array_equal(available["ITN1:Nuclear:-"], [4, 4])
    assert evidence["added_load_mwh"] == 50


def test_complete_prosumer_inputs_weight_only_the_prosumer_exchange(tmp_path):
    from euroenergy.tyndp_scenario import _condition_on_published_outputs

    dashboard = tmp_path / "official-hourly.npz"
    np.savez(dashboard, **{"IT:prosumer_exchange": [20, -10], "IT:electrolyzer_load": [10, 10]})
    native = {"ITN1": np.array([4.0, 7.0]), "ITCS": np.array([6.0, 3.0])}
    prosumer = {"ITN1": np.array([8.0, 2.0]), "ITCS": np.array([2.0, 8.0])}
    conditioned, evidence = _condition_on_published_outputs(dashboard, native, {}, {}, prosumer_load=prosumer)

    np.testing.assert_array_equal(conditioned["ITN1"], [24, 12])
    np.testing.assert_array_equal(conditioned["ITCS"], [16, -2])
    assert evidence["regional_prosumer_apportionment"] == ["IT:prosumer_exchange"]

    fallback, evidence = _condition_on_published_outputs(
        dashboard, native, {}, {}, prosumer_load={"ITN1": prosumer["ITN1"]},
    )
    np.testing.assert_array_equal(fallback["ITN1"], [16, 7])
    np.testing.assert_array_equal(fallback["ITCS"], [24, 3])
    assert not evidence["regional_prosumer_apportionment"]


def test_electrolyzer_connection_capacity_apportions_national_load(tmp_path):
    from euroenergy.tyndp_scenario import _condition_on_published_outputs

    dashboard = tmp_path / "official-hourly.npz"
    np.savez(dashboard, **{"IT:electrolyzer_load": [10, 5]})
    native = {"ITN1": np.array([8.0, 3.0]), "ITCS": np.array([2.0, 7.0])}
    capacity = {"ITN1": 2.0, "ITCS": 8.0}

    conditioned, evidence = _condition_on_published_outputs(dashboard, native, {}, {}, electrolyzer_capacity=capacity)
    np.testing.assert_array_equal(conditioned["ITN1"], [10, 4])
    np.testing.assert_array_equal(conditioned["ITCS"], [10, 11])
    np.testing.assert_array_equal(conditioned["ITN1"] + conditioned["ITCS"], [20, 15])
    assert evidence["regional_electrolyzer_apportionment"] == ["IT:electrolyzer_load"]

    fallback, evidence = _condition_on_published_outputs(
        dashboard, native, {}, {}, electrolyzer_capacity={"ITN1": 2.0, "ITCS": 7.0},
    )
    np.testing.assert_array_equal(fallback["ITN1"], [16, 4.5])
    np.testing.assert_array_equal(fallback["ITCS"], [4, 10.5])
    assert not evidence["regional_electrolyzer_apportionment"]


def test_tyndp_supply_separates_cofiring_units_and_their_fossil_carbon_cost():
    from euroenergy.tyndp_supply import _plant_tables

    fuel = "Hard coal"
    partial = (fuel, "old 2", 200, 2, 1, 50, "number of must run units", *([None] * 31), 10, None, 8)
    full = (None, "new", 300, 1, 1, 100, "number of must run units", *([None] * 34))
    book = {name: SimpleNamespace(iter_rows=lambda **kwargs: ()) for name in ("Wind", "Solar", "Hydro", "Battery")}
    book["Thermal"] = SimpleNamespace(iter_rows=lambda **kwargs: (partial, full))
    prices = {fuel: 4, "CO2 price": 100}
    common = {(fuel, plant): (0.4, 3.3) for plant in ("old 2", "new")}
    factors = dict.fromkeys(common, 94.0)

    thermal, _, _ = _plant_tables(book, "NL00", (prices, common, factors))

    assert [offer[2] for offer in thermal] == ["old 2", "old 2 biofuel", "new"]
    assert [offer[3] for offer in thermal] == [100, 100, 300]
    assert thermal[0][4:] == pytest.approx((36, 84.6, 3.3, 123.9, 0, 10))
    assert thermal[1][4:] == pytest.approx((54, 42.3, 3.3, 99.6, 0.5, 10))
    assert thermal[2][4:] == pytest.approx((36, 0, 3.3, 39.3, 1, 0))


def test_signed_market_demand_supplies_a_fixed_net_injection():
    offers = pd.DataFrame({"area": ["B"], "price": [40.0]}, index=["gas"])
    corridors = pd.DataFrame({"origin": ["A"], "destination": ["B"]}, index=["A--B"])
    optimizer = ChronologicalMarket(Market(["A", "B"], offers, corridors), _stores({}))
    empty = np.zeros((1, 0))
    result = optimizer.solve(np.array([[-5.0, 8.0]]), np.array([[10.0]]), np.array([[40.0]]),
                             np.array([[0.0]]), np.array([[10.0]]), empty, np.zeros(0))

    np.testing.assert_array_equal(result["generation"], [[3.0]])
    np.testing.assert_array_equal(result["exchange"], [[5.0]])
    np.testing.assert_array_equal(result["unserved"], [[0.0, 0.0]])
    np.testing.assert_array_equal(result["unmodelled_generation_mw"], [[0.0, 0.0]])


def test_weekly_reservoir_levels_apply_at_each_source_week_opening():
    from euroenergy.tyndp_scenario import _expand_hydro

    levels = pd.DataFrame({"native_period": "week", "period": np.arange(1, 54),
                           "minimum": np.linspace(0.2, 0.8, 53)})
    hourly = _expand_hydro(levels, "minimum", total=False, between_weeks=0.0)

    assert len(hourly) == 8760
    np.testing.assert_array_equal(hourly[::168], levels.minimum)
    assert np.count_nonzero(hourly) == 53


def test_storage_roundoff_correction_preserves_the_incoming_state():
    from euroenergy.scenario_run import _reconcile_storage_roundoff

    start = np.array([3_000_000.0, 3_000_000.0])
    lower = np.array([[3_000_500.0000002, 3_000_501.0]])
    maximum = np.full((1, 2), 5_000_000.0)
    inflow = np.full((1, 2), 2000.0)
    corrected = _reconcile_storage_roundoff(lower, maximum, inflow, np.zeros_like(inflow), start, np.ones(2))

    assert 0 < corrected < 1e-5
    assert lower[0, 0] <= 3_000_500
    assert lower[0, 1] == 3_000_501
    np.testing.assert_array_equal(start, [3_000_000, 3_000_000])


def test_scenario_reconciles_a_small_storage_carry_discrepancy(tmp_path):
    start, stop = "2030-01-01T00:00Z", "2030-01-01T01:00Z"
    config = {
        "name": "carry tolerance", "basis": "Stored energy marginally below the next reservoir minimum",
        "market": {"available_at_utc": start, "areas": ["A"], "offers": {"gas": "A"}, "corridors": {}},
        "technology": {"gas": "Gas"},
        "storage": {"reservoir": {"area": "A", "kind": "reservoir", "charge_mw": 0, "discharge_mw": 1,
                                   "energy_mwh": 20, "initial_mwh": 10, "charge_efficiency": 1,
                                   "discharge_efficiency": 1, "retained_value_eur_per_mwh": 0}},
        "profiles": {"year": {"demand_mw": {"A": 1}, "available_mw": {"gas": 1},
                             "offer_eur_per_mwh": {"gas": 40}, "lower_mw": {}, "upper_mw": {},
                             "inflow_mw": {"reservoir": 0}, "charge_limit_mw": {"reservoir": 0},
                             "discharge_limit_mw": {"reservoir": 1}, "minimum_energy_mwh": {"reservoir": 10.00002},
                             "maximum_energy_mwh": {"reservoir": 20}}},
        "phases": [{"from_utc": start, "profiles_by_month": ["year"] * 12}],
    }
    inputs = tmp_path / "scenario.json"
    inputs.write_text(json.dumps(config), encoding="utf-8")
    output = tmp_path / "run"
    result = run_chronological_scenario(inputs, output, start, stop, compact=True)
    assert result["market_unserved_mwh"] == 0
    assert result["market_artificial_balance_intervals"] == 0
    assert result["max_storage_bound_roundoff_mwh"] == pytest.approx(0.00002)
    with ZipFile(output / "scenario_windows.zip") as archive, np.load(BytesIO(archive.read("windows/1.npz"))) as window:
        assert window["initial_mwh"].tolist() == [10.0]
        np.testing.assert_allclose(window["energy"][:, 0], np.full(4, 10.0))


def test_scenario_conserves_storage_state_and_cached_windows_match(tmp_path):
    path = Path(__file__).parents[1] / "data" / "illustrative-scenario.json"
    start, stop = "2027-01-01T00:00Z", "2027-01-06T00:00Z"
    cached, uncached, compact, decoded = (tmp_path / name for name in ("cached", "uncached", "compact", "decoded"))
    summary = run_chronological_scenario(path, cached, start, stop)
    run_chronological_scenario(path, uncached, start, stop, use_cache=False)
    archive = run_chronological_scenario(path, compact, start, stop, compact=True)
    export_scenario_archive(compact, path, decoded, start, stop)
    assert summary["intervals"] == 480
    assert summary["exact_repeated_windows"] > 0
    assert archive["solved_windows"] == summary["solved_windows"]
    assert archive["end_storage_mwh"] == summary["end_storage_mwh"]
    for name in ("prices", "generation", "exchanges", "storage"):
        filename = f"{name}.csv.gz"
        expected = gzip.decompress((cached / filename).read_bytes())
        assert gzip.decompress((uncached / filename).read_bytes()) == expected
        assert gzip.decompress((decoded / filename).read_bytes()) == expected

    slice_dir = tmp_path / "compact-slice"
    export_scenario_archive(compact, path, slice_dir, "2027-01-02T23:45Z", "2027-01-03T00:15Z")
    assert pd.read_csv(slice_dir / "prices.csv.gz").utc_start.unique().tolist() == [
        "2027-01-02T23:45:00Z", "2027-01-03T00:00:00Z",
    ]
    battery = pd.read_csv(cached / "storage.csv.gz").query("store == 'battery'").reset_index(drop=True)
    prior = battery.end_energy_mwh.shift(1, fill_value=0)
    assert battery.end_energy_mwh.to_numpy() == pytest.approx(
        prior + 0.25 * (battery.charge_mw * 0.93 - battery.discharge_mw / 0.93), abs=1e-6,
    )
    reservoir = pd.read_csv(cached / "storage.csv.gz").query("store == 'hydro'").reset_index(drop=True)
    prior = reservoir.end_energy_mwh.shift(1, fill_value=0)
    assert reservoir.end_energy_mwh.to_numpy() == pytest.approx(
        prior + 0.25 * (3 - reservoir.discharge_mw / 0.9) - reservoir.spill_mwh, abs=1e-6,
    )

    config = json.loads(path.read_text(encoding="utf-8"))
    config["storage"] = {}
    for profile in config["profiles"].values():
        profile["inflow_mw"] = {}
    no_storage = tmp_path / "without-storage.json"
    no_storage.write_text(json.dumps(config), encoding="utf-8")
    result = run_chronological_scenario(no_storage, tmp_path / "empty-store-output", start, "2027-01-01T00:15Z")
    assert result["storage_units"] == 0
    assert pd.read_csv(tmp_path / "empty-store-output" / "storage.csv.gz").empty


def test_scenario_grid_window_preserves_single_interval_results_and_requires_complete_exports(tmp_path, monkeypatch):
    source = Path(__file__).parents[1] / "data" / "illustrative-scenario.json"
    config = json.loads(source.read_text(encoding="utf-8"))
    coast, inland = config["market"]["areas"]
    buses = pd.DataFrame({
        "country": [coast, inland], "area": [coast, inland], "voltage": 220,
        "x": [0.0, 1.0], "y": 0.0, "is_ac": True,
    }, index=pd.Index([1, 2], name="bus_id"))
    branches = pd.DataFrame({
        "bus0": [1], "bus1": [2], "kind": ["lines"], "rating_mw": [20.0], "susceptance_mw": [1000.0],
    }, index=pd.Index(["crossing"], name="branch"))
    monkeypatch.setattr("euroenergy.scenario_grid.load_grid", lambda _: Grid(buses, branches, {}))

    start, stop = "2027-01-01T00:00Z", "2027-01-01T00:30Z"
    scenario, single, multi = (tmp_path / name for name in ("scenario", "single", "multi"))
    run_chronological_scenario(source, scenario, start, stop)
    point = run_scenario_grid_check(scenario, source, tmp_path, start, single)
    report = run_scenario_grid_check(scenario, source, tmp_path, start, multi, end_exclusive=stop)
    assert report["intervals"] == 2
    table = pd.read_csv(multi / "grid_intervals.csv")
    assert table.utc_start.tolist() == ["2027-01-01T00:00:00Z", "2027-01-01T00:15:00Z"]
    branches = pd.read_csv(multi / "grid_branches.csv.gz")
    pd.testing.assert_frame_equal(
        branches.loc[branches.utc_start.eq(table.utc_start.iat[0])].drop(columns="utc_start"),
        pd.read_csv(single / "grid_branches.csv"),
    )
    assert table.nodal_unserved_mw.iat[0] == pytest.approx(point["nodal_unserved_mw"])
    assert report["nodal_unserved_mwh"] == pytest.approx(table.nodal_unserved_mw.sum() / 4)
    assert report["overloaded_branch_intervals_after_redispatch"] == 0

    manifest = (multi / "summary.json").read_bytes()
    broken = scenario / "generation.csv.gz"
    rows = pd.read_csv(broken)
    rows.loc[rows.utc_start.eq(table.utc_start.iat[0])].to_csv(broken, index=False)
    with pytest.raises(ValueError, match="missing the grid interval"):
        run_scenario_grid_check(scenario, source, tmp_path, start, multi, end_exclusive=stop)
    assert (multi / "summary.json").read_bytes() == manifest


def test_benchmark_uses_only_available_price_revisions(tmp_path):
    pytest.importorskip("sklearn")
    intervals = pd.date_range("2026-01-01", periods=18 * 96, freq="15min", tz="UTC")
    gates = intervals.floor("d") - pd.Timedelta(hours=12)
    prices = np.arange(len(intervals)) / 96 + 30
    observations = pd.DataFrame({
        "utc_start": intervals, "area": "A", "available_at_utc": gates + pd.Timedelta(hours=1),
        ACTUAL: prices,
    })
    revised = observations.assign(available_at_utc=pd.Timestamp("2026-01-31T12:00Z"), **{ACTUAL: prices + 100})
    observations = pd.concat([observations, revised], ignore_index=True)
    observations = pd.concat([observations, observations.assign(area="B", **{ACTUAL: observations[ACTUAL] + 4})])
    forecast = pd.DataFrame({
        "utc_start": intervals[7 * 96:], "area": "A", "auction_close_utc": gates[7 * 96:],
        "as_of_utc": gates[7 * 96:] - pd.Timedelta(hours=1), STRUCTURAL: prices[7 * 96:],
        "demand_mw": np.full(11 * 96, 100),
    })
    forecast = pd.concat([forecast, forecast.assign(area="B", **{STRUCTURAL: forecast[STRUCTURAL] + 6})])
    actual_file, forecast_file = tmp_path / "actual.csv", tmp_path / "forecast.csv"
    observations.to_csv(actual_file, index=False)
    forecast.to_csv(forecast_file, index=False)
    vendor = forecast.loc[forecast.area.eq("A")].iloc[8 * 96:8 * 96 + 1][["utc_start", "area", "as_of_utc", STRUCTURAL]]
    vendor = vendor.rename(columns={"as_of_utc": "available_at_utc"})
    later = vendor.assign(available_at_utc=vendor.available_at_utc + pd.Timedelta(minutes=1), **{STRUCTURAL: 999})
    vendor_file, border_file = tmp_path / "commercial.csv", tmp_path / "borders.csv"
    pd.concat([vendor, later]).to_csv(vendor_file, index=False)
    border_file.write_text("origin,destination\nA,B\n", encoding="utf-8")
    feature_file = tmp_path / "features.csv"
    feature = forecast[["utc_start", "area", "as_of_utc"]].rename(columns={"as_of_utc": "available_at_utc"})
    feature = feature.assign(feature="wind_forecast_mw", value=100, source_ref="test-source", revision_id="v1",
                             published_at_utc=feature.available_at_utc, native_minutes=60)
    delayed = feature.assign(value=999, revision_id="v2",
                             available_at_utc=feature.available_at_utc + pd.Timedelta(minutes=1))
    pd.concat([feature, delayed]).to_csv(feature_file, index=False)
    report = run_forecast_benchmark(
        forecast_file, actual_file, tmp_path / "output", "2026-01-16T00:00Z", "2026-01-19T00:00Z",
        commercial=vendor_file, borders=border_file, feature_archive=feature_file,
        training_start="2026-01-10T00:00Z", required_area="A", min_lead_minutes=60,
        selection_start="2026-01-13T00:00Z",
    )
    metrics = report["areas"]["A"]["metrics"]
    assert report["areas"]["A"]["training_intervals"] == 6 * 96
    selection = report["pre_holdout_model_selection"]
    assert selection["training_intervals"] == selection["matched_intervals"] == 3 * 96
    assert selection["training_labels_available_as_of_utc"] == "2026-01-12T11:00:00+00:00"
    assert selection["validation_labels_available_as_of_utc"] == "2026-01-15T11:00:00+00:00"
    assert selection["mae_eur_per_mwh"][STRUCTURAL] == pytest.approx(0)
    assert report["declared_acceptance_candidate"] == STRUCTURAL
    assert metrics[STRUCTURAL]["mae_eur_per_mwh"] == pytest.approx(100)
    assert metrics["previous_day"]["mae_eur_per_mwh"] == pytest.approx(101)
    assert metrics["previous_week"]["mae_eur_per_mwh"] == pytest.approx(107)
    assert not report["areas"]["A"]["accepted"]
    assert report["areas"]["A"]["commercial_comparison"]["commercial"]["mae_eur_per_mwh"] == pytest.approx(100)
    assert report["border_spreads"][0]["matched_intervals"] == 288
    assert report["border_spreads"][0]["mae_eur_per_mwh"][STRUCTURAL] == pytest.approx(2)
    assert report["additional_forecast_features"] == ["wind_forecast_mw"]
    comparison = pd.read_csv(tmp_path / "output" / "forecast_comparison.csv")
    assert comparison.wind_forecast_mw.eq(100).all()

    evaluation_file = tmp_path / "evaluation.csv"
    evaluations = observations.drop_duplicates(["area", "utc_start"])[["area", "utc_start", ACTUAL]].copy()
    evaluations[ACTUAL] += 200
    evaluations.to_csv(evaluation_file, index=False)
    separate = run_forecast_benchmark(
        forecast_file, actual_file, tmp_path / "separate", "2026-01-16T00:00Z", "2026-01-19T00:00Z",
        feature_archive=feature_file, training_start="2026-01-10T00:00Z", required_area="A",
        selection_start="2026-01-13T00:00Z", evaluation_path=evaluation_file,
    )
    assert separate["pre_holdout_model_selection"] == selection
    separate_metrics = separate["areas"]["A"]["metrics"]
    assert separate_metrics[STRUCTURAL]["mae_eur_per_mwh"] == pytest.approx(200)
    assert separate_metrics["previous_day"]["mae_eur_per_mwh"] == pytest.approx(201)
    separate_forecasts = pd.read_csv(tmp_path / "separate" / "forecast_comparison.csv")
    pd.testing.assert_series_equal(separate_forecasts["hybrid"], comparison["hybrid"])

    args = (forecast_file, actual_file, tmp_path / "rejected", "2026-01-16T00:00Z", "2026-01-19T00:00Z")
    with pytest.raises(ValueError, match="No DE-LU price forecasts"):
        run_forecast_benchmark(*args, required_area="DE-LU")
    with pytest.raises(ValueError, match="at least 61 minutes"):
        run_forecast_benchmark(*args, min_lead_minutes=61)
    with pytest.raises(ValueError, match="cannot use a declared candidate"):
        run_forecast_benchmark(*args, required_area="A", selection_start="2026-01-13T00:00Z", candidate="ridge")
    early = observations.assign(available_at_utc=observations.available_at_utc - pd.Timedelta(hours=2))
    early.to_csv(actual_file, index=False)
    with pytest.raises(ValueError, match="predate auction closure"):
        run_forecast_benchmark(*args)
    observations.to_csv(actual_file, index=False)
    missing_validation = forecast.area.eq("A") & forecast.utc_start.eq(pd.Timestamp("2026-01-13T00:00Z"))
    forecast.loc[~missing_validation].to_csv(forecast_file, index=False)
    with pytest.raises(ValueError, match="needs 288 earlier forecast intervals, found 287"):
        run_forecast_benchmark(*args, required_area="A", selection_start="2026-01-13T00:00Z")

    sealed = tmp_path / "sealed-evaluation.csv"
    first_holdout = pd.Timestamp("2026-01-16T00:00Z")
    missing_forecast = forecast.area.eq("A") & forecast.utc_start.eq(first_holdout)
    forecast.loc[~missing_forecast].to_csv(forecast_file, index=False)
    with pytest.raises(ValueError, match="holdout needs all 288 forecast intervals.*found 287"):
        run_forecast_benchmark(*args, required_area="A", selection_start="2026-01-13T00:00Z",
                               evaluation_path=sealed)

    forecast.to_csv(forecast_file, index=False)
    late_weekly_lag = observations.area.eq("A") & observations.utc_start.eq(first_holdout - pd.Timedelta(days=7))
    available = "available_at_utc"
    delayed = observations.copy()
    delayed.loc[late_weekly_lag & observations[available].lt(first_holdout), available] = (
        pd.Timestamp("2026-01-15T11:01Z")
    )
    delayed.to_csv(actual_file, index=False)
    with pytest.raises(ValueError, match="holdout needs all 288 forecast intervals.*found 287"):
        run_forecast_benchmark(*args, required_area="A", selection_start="2026-01-13T00:00Z",
                               evaluation_path=sealed)


@pytest.mark.parametrize(("start", "end", "quarters"), [
    ("2026-03-29", "2026-03-30", 92),
    ("2026-10-25", "2026-10-26", 100),
])
def test_daily_price_spread_uses_complete_local_delivery_days(start, end, quarters):
    timeline = pd.date_range(start, end, tz="Europe/Berlin", freq="15min", inclusive="left").tz_convert("UTC")
    rows = pd.DataFrame({"utc_start": timeline, ACTUAL: range(quarters), STRUCTURAL: 50})
    result = _score(rows, STRUCTURAL, 200, "Europe/Berlin")
    assert result["daily_spread_days"] == 1
    assert result["daily_spread_mae_eur_per_mwh"] == quarters - 1
    partial = _score(rows.iloc[:-1], STRUCTURAL, 200, "Europe/Berlin")
    assert partial["daily_spread_days"] == 0
    assert partial["daily_spread_mae_eur_per_mwh"] is None
