from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from euroenergy import planning_windows as dated
from euroenergy.planning_identity import FINGERPRINT, REGISTRY, bind_replay, read_identity
from euroenergy.planning_window_audit import TABLES, UNCHANGED, check_repeat, labels
from euroenergy.routing_inventory import verified
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import read_registry
from euroenergy.zonal_replay import _infer_terminals
from scripts.run_independent_replay import run


def test_replay_repeat_checks_raw_json_and_exempts_only_runtime(tmp_path):
    first, second = tmp_path/"first", tmp_path/"second"
    for i, folder in enumerate([first, second]):
        folder.mkdir()
        for name in [*UNCHANGED, *(k+".csv" for k in TABLES), "coverage.json", "summary.json",
                     "price_scorecard.json", "border_spread_scorecard.json"]:
            (folder/name).write_text("{}")
        (folder/"replay_seconds.txt").write_text(str(i+1))
    assert check_repeat(first, second) == 16
    with pytest.raises(ValueError, match="complete"):
        check_repeat(first, first)
    (second/"summary.json").write_text("{ }")
    with pytest.raises(ValueError, match="summary.json"):
        check_repeat(first, second)
    (second/"unexpected.csv").write_text("extra")
    with pytest.raises(ValueError, match="complete"):
        check_repeat(first, second)


def test_inferred_network_evidence_has_deterministic_order():
    candidates = pd.Series({"a": "DK1", "z": None, "c": None, "b": None}, dtype="string")
    connections = pd.DataFrame({"bus0": ["a", "z", "a"], "bus1": ["z", "b", "c"], "kind": ["lines"]*3})
    for frame in (connections, connections.iloc[::-1]):
        assigned, inferred = _infer_terminals(frame, candidates.copy())
        assert assigned.eq("DK1").all()
        assert list(inferred) == ["b", "c", "z"]


def test_published_windows_preserve_the_portfolio_and_dated_assignments():
    index = verified(dated.INDEX, dated.INDEX_SHA)
    assert index["planning_identity_sha256"] == FINGERPRINT and not index["forecast_eligible"]
    assert index["planning_phases"] == ["2026", "2028", "2030", "2035", "2040", "2050"]
    records = index["windows"]
    assert set(records) == {"may", "july", "november", "august", "october",
                            "june", "september", "winter_trade", "summer_trade"}
    for stem, check in dated.AUDITS.values():
        proof = verified(Path("docs/benchmarks")/(stem+"-2026.json"), check)
        for name, window in proof["windows"].items():
            data = records[name]
            assert window["dated_metadata_complete"] and data["assignment_audit_sha256"] == check
            assert data["plan_sha256"] == proof["plan_sha256"]
            assert pd.Timestamp(data["calibration_start"]) == pd.Timestamp(window["calibration_start"])
            assert pd.Timestamp(data["end_exclusive"]) == pd.Timestamp(window["end_exclusive"])
            assert pd.Timestamp(data["start"]) == pd.Timestamp(window["start"])
            assert sum(v["network_buses"] for v in data["countries"].values()) == data["network_buses"] == 1161
            for key, item in data["countries"].items():
                assert item["registry_sha256"] == window["registry_sha256"][key]
                assert item["buses_per_zone"] == window["assignments"][key]["buses_per_zone"]
                assert item["crosswalk_sha256"] == window["assignments"][key]["crosswalk_sha256"]
    assert len({c["registry_sha256"] for d in records.values() for c in d["countries"].values()}) == 36


@pytest.fixture
def example(tmp_path, monkeypatch):
    # Synthetic evidence for the binding contract. No market archive is required for these checks.
    identity = read_identity(REGISTRY)
    routes = pd.DataFrame([k.split("--") for k in identity["reference_paths"]], columns=["origin", "destination"])
    first, end = pd.Timestamp("2026-07-13T00:00Z"), pd.Timestamp("2026-07-27T00:00Z")
    times = pd.date_range(first, end, freq="15min", inclusive="left")
    prices = pd.DataFrame(1., index=times, columns=[str(i) for i in range(38)])
    capacities = pd.DataFrame(2., index=times, columns=[("x", str(i)) for i in range(16)])
    panel = SimpleNamespace(prices=prices, capacities=capacities, plan_sha256="b"*64, inventory_sha256="c"*64,
                            window="summer_trade", start=times[672], documents={
                                "prices": dict.fromkeys(prices), "italian-capacity": {"-to-".join(k): {} for k in capacities}})
    corrections = {"assignments": [{"bus_id": "bus", "area": "FI"}]}
    record = dated.panel_evidence(panel, first, end)
    record.update(countries={}, italian_limits_sha256=digest({"source": "test A31"}),
                  country_corrections_sha256=dated.correction_digest(corrections))
    splits = []
    for c, ref in identity["historical_reference"].items():
        spec, _ = read_registry(REGISTRY.parent/ref["file"])
        spec.update(valid_from_utc=first.isoformat(), valid_to_utc=end.isoformat(), study_window=panel.window)
        assignments = {f"bus-{z}": z for z in spec["zones"]}
        grid = {"buses_per_zone": dict.fromkeys(spec["zones"], 1), "crosswalk_sha256": "d"*64}
        splits.append(dict(registry=spec, registry_sha256=digest(spec), grid=grid, assignment_by_bus=assignments,
                           limits={"source": "test A31"}))
        record["countries"][c] = dated.partition(spec, digest(spec), grid, assignments)
    file = tmp_path/"windows.json"
    file.write_text(json.dumps(dict(windows={panel.window: record}, planning_identity_sha256=FINGERPRINT,
                                    forecast_eligible=False)))
    monkeypatch.setattr(dated, "INDEX", file)
    monkeypatch.setattr(dated, "INDEX_SHA", _sha256(file))
    return dict(identity=identity, splits=splits, start=first, end=end, areas=sorted(dated.market_areas()),
                corridors=routes, panel=panel, corrections=corrections)


def test_dated_join_requires_own_vintage_bus_identity_and_document_evidence(example):
    result = bind_replay(**example)
    assert result["replay_window"] == "summer_trade"
    assert result["bidding_zone_to_node"]["NO5"] == "NOS3"
    assert result["historical_reference"]["NO"]["valid_from_utc"] == example["start"].isoformat()
    with pytest.raises(ValueError):
        bind_replay(**(example | {"panel": None}))
    with pytest.raises(ValueError, match="full reference"):
        bind_replay(**(example | {"areas": sorted(set(example["areas"])-{"BA", "MD"})}))
    with pytest.raises(ValueError, match="correction"):
        bind_replay(**(example | {"corrections": None}))
    for change in ("country", "period", "registry", "bus", "capacity", "archive", "receipt", "clock"):
        values = deepcopy(example)
        no = next(r for r in values["splits"] if r["registry"]["country"] == "NO")
        if change == "country":
            values["corrections"]["assignments"][0]["area"] = "NO4"
        elif change == "period":
            values["panel"].window = "july"
        elif change == "registry":
            no["registry"]["market_time_unit_minutes"] = 60
        elif change == "bus":
            no["assignment_by_bus"].update({"bus-NO1": "NO2", "bus-NO2": "NO1"})
        elif change == "capacity":
            next(r for r in values["splits"] if r["registry"]["country"] == "IT")["limits"] = {}
        elif change == "archive":
            values["panel"].inventory_sha256 = "e"*64
        elif change == "receipt":
            values["panel"].documents["prices"]["0"] = {"sha256": "a"*64}
        else:
            values["panel"].prices = values["panel"].prices.iloc[:-1]
        with pytest.raises(ValueError):
            bind_replay(**values)


def test_planning_export_rejects_number_changes_or_labels_on_unmapped_areas(tmp_path):
    times = ["2026-07-20 00:00:00+00:00"]
    raw, linked = tmp_path/"raw", tmp_path/"linked"
    header = "offer,area,utc_start,generation_mw"
    row = f"hydro,NO5,{times[0]},10.00"
    row2 = f"gas,AT,{times[0]},20.0"
    raw.write_text(f"{header}\n{row}\n{row2}\n")
    body = f"{header},reference_planning_node,bidding_zone_eic\n{row},NOS3,10Y1001A1001A48H\n{row2},,\n"
    linked.write_text(body)
    assert labels(raw, linked, "generation_dispatch", {"NO5": "NOS3"}, times)["labelled_endpoints"] == 1
    for changed in (body.replace("10.00,", "10.0,"), body.replace("NOS3", "NOM1"), body.replace(",,", ",AT00,")):
        linked.write_text(changed)
        with pytest.raises(ValueError):
            labels(raw, linked, "generation_dispatch", {"NO5": "NOS3"}, times)


def test_runner_rejects_planning_assignment_for_partial_or_preexisting_runs(tmp_path):
    for case, score_only in (("national-eur", False), ("sweden-italy", False), ("joint", True)):
        with pytest.raises(ValueError, match="new joint"):
            run(tmp_path, tmp_path, "july", case, planning_registry=REGISTRY, score_only=score_only)
