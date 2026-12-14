import io
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from euroenergy.planning_audit import _aggregate, _check_limits, _incidence
from euroenergy.planning_identity import (
    REGISTRY, bind_archive, bind_replay, bind_scenario, label_replay, label_scenario, read_identity, validate_limits,
)
from euroenergy.planning_registry import infer, limit_digest
from euroenergy.scenario_run import BALANCE_FIELDS, EXPORTS, _export_periods
from euroenergy.zonal_inputs import read_registry


def test_compiled_identity_matches_historical_registries_and_rejects_relabeling(tmp_path):
    identity = read_identity(REGISTRY)
    splits = []
    for expected in identity["historical_reference"].values():
        spec, digest = read_registry(REGISTRY.parent / expected["file"])
        splits.append({"registry": spec, "registry_sha256": digest})
    zones = list(identity["bidding_zone_to_node"])
    endpoints = pd.DataFrame([k.split("--") for k in identity["reference_paths"]], columns=["origin", "destination"])
    start = pd.Timestamp("2026-03-16T00:00Z")
    end = pd.Timestamp("2026-03-30T00:00Z")
    result = bind_replay(identity, splits, start, end, zones, endpoints)
    assert len(result["bidding_zone_to_node"]) == 18
    assert len(set(result["bidding_zone_to_node"].values())) == 18
    assert identity["reference_paths"]["IT-Centre-North--IT-Sardinia"] == ["ITCN", "ITCO", "ITSA"]
    with pytest.raises(ValueError, match="endpoints"):
        bind_replay(identity, splits, start, end, zones, endpoints.iloc[:-1])
    with pytest.raises(ValueError, match="distinct"):
        bind_replay(identity, splits, start, end, zones + ["NO"], endpoints)
    with pytest.raises(ValueError, match="cover"):
        bind_replay(identity, splits, start, end + pd.Timedelta(minutes=15), zones, endpoints)
    bad = tmp_path / "registry.json"
    identity["bidding_zone_to_node"]["NO1"] = "NOS2"
    bad.write_text(json.dumps(identity))
    with pytest.raises(ValueError, match="Unrecognised"):
        read_identity(bad)
    bad.write_text('{"schema_version": 1, "schema_version": 2}')
    with pytest.raises(ValueError, match="Duplicate"):
        read_identity(bad)


def test_ambiguous_endpoint_graph_has_no_mapping():
    spec = {"country": "DK", "zones": ["DK1", "DK2"], "borders": [["DK1", "DK2"]], "fixed_external": []}
    pairs = {("DKE1", "DKW1")}
    with pytest.raises(ValueError, match="2 candidate"):
        infer(spec, ["DKE1", "DKW1"], pairs)
    spec["fixed_external"].append(["DK1", "GB"])
    with pytest.raises(ValueError, match="0 candidate"):
        infer(spec, ["DKE1", "DKW1"], pairs)
    pairs.add(("DKW1", "UK00"))
    assert infer(spec, ["DKW1", "DKE1"], pairs) == {"DK1": "DKW1", "DK2": "DKE1"}


def _example():
    link = "ITCA--ITS1"
    digest, active = limit_digest({("ITCA", "ITS1"): (-100., 80.)})
    phase = {"from_utc": "2026-01-01T00:00Z", "until_utc": "2028-01-01T00:00Z", "profile": "2026",
             "ordered_limit_sha256": digest, "active_corridors": active}
    identity = {"phases": [phase], "ordered_corridors": [link], "planning_nodes": {"ITCA": "", "ITS1": ""},
                "basis": "test", "historical_reference": {}, "bidding_zone_to_node": {"IT-Calabria": "ITCA"}}
    block = {"lower_mw": {link: -100}, "upper_mw": {link: 80}, "demand_mw": {"ITCA": 1, "ITS1": 2},
             "available_mw": {"ITCA:test": 3}}
    config = {"profiles": {"2026": block}, "market": {"areas": ["ITCA", "ITS1"],
              "corridors": {link: ["ITCA", "ITS1"]}, "offers": {"ITCA:test": "ITCA"}},
              "storage": {"ITS1:test": {"area": "ITS1"}},
              "phases": [{"from_utc": phase["from_utc"], "profiles_by_month": ["2026"]*12}]}
    return identity, config


def test_matched_envelope_alters_only_the_horizon_and_hashes_source(tmp_path):
    from euroenergy.planning_benchmark import opening_input
    from euroenergy.sources import _sha256

    original = tmp_path / "input.json"
    original.write_bytes(b'{"data":[1.25,2]}')
    bounds = {"start": "2026-03-01T00:00Z", "end_exclusive": "2026-03-02T00:00Z"}
    (tmp_path / "summary.json").write_text(json.dumps(bounds | {"scenario_sha256": _sha256(original)}))
    matched = tmp_path / "matched.json"
    assert opening_input(original, tmp_path, matched) == opening_input(original, tmp_path) == _sha256(matched)
    assert json.loads(matched.read_bytes()) == {"storage_minimum_envelope_utc": bounds, "data": [1.25, 2]}
    original.write_bytes(b"{}")
    with pytest.raises(ValueError, match="original scenario"):
        opening_input(original, tmp_path)


def test_archive_binding_checks_the_original_time_span_and_rejects_relabelled_summaries():
    identity, config = _example()
    summary = {"start": "2026-03-01T00:00Z", "end_exclusive": "2026-03-02T00:00Z"}
    legacy = bind_archive(identity, config, summary)
    summary["planning_assignment"] = legacy
    assert bind_archive(identity, config, summary) == legacy
    with pytest.raises(ValueError, match="horizon"):
        bind_archive(identity, config, summary | {"end_exclusive": "2028-01-01T00:15Z"})
    summary["planning_assignment"] = legacy | {"bidding_zone_to_node": {"IT-Calabria": "ITS1"}}
    with pytest.raises(ValueError, match="registry differs"):
        bind_archive(identity, config, summary)


def test_phase_direction_and_asset_guards():
    identity, config = _example()
    start = pd.Timestamp("2026-01-01T00:00Z")
    stop = pd.Timestamp("2028-01-01T00:00Z")
    bind_scenario(identity, config, start, stop)
    with pytest.raises(ValueError, match="horizon"):
        bind_scenario(identity, config, start, stop + pd.Timedelta(minutes=15))
    config["market"]["offers"]["ITCA:test"] = "ITS1"
    with pytest.raises(ValueError, match="offer or storage"):
        bind_scenario(identity, config, start, stop)
    identity, config = _example()
    config["market"]["corridors"]["ITCA--ITS1"].reverse()
    with pytest.raises(ValueError, match="direction"):
        validate_limits(identity, config)
    identity, config = _example()
    config["profiles"]["2026"]["lower_mw"]["ITCA--ITS1"] = -80
    with pytest.raises(ValueError, match="Directional"):
        validate_limits(identity, config)
    identity, config = _example()
    config["phases"][0]["profiles_by_month"][0] = "2028"
    with pytest.raises(ValueError, match="schedule"):
        validate_limits(identity, config)


def test_registry_export_switches_phase_without_collapsing_nodes():
    identity = read_identity(REGISTRY)
    periods = pd.date_range("2029-12-31T23:45Z", periods=2, freq="15min")
    streams = {k: io.StringIO() for k in EXPORTS}
    fake = SimpleNamespace(areas=pd.Index(["ITCA", "ITVI", "NOS1"]), electricity=np.ones(3, dtype=bool),
                           offers=pd.DataFrame({"area": ["NOS1"], "technology": ["hydro"]}, index=["NOS1:HRI"]),
                           corridors=pd.DataFrame({"origin": ["ITCA"], "destination": ["ITVI"]}, index=["x"]))
    stores = pd.DataFrame({"area": ["NOS1"]}, index=["NOS1:battery"])
    d = {k: np.zeros((2, 3)) for k in ("price", "unserved", *BALANCE_FIELDS)}
    d.update({k: np.zeros((2, 1)) for k in ("generation", "exchange", "charge", "discharge", "energy", "spill")})
    _export_periods(streams, periods, d, fake, stores, d["price"], d["generation"], d["exchange"], d["exchange"],
                    identity=identity)
    tables = {k: pd.read_csv(io.StringIO(s.getvalue())) for k, s in streams.items()}
    for table in tables.values():
        assert table.planning_year.unique().tolist() == [2028, 2030]
    assert tables["prices"].area.tolist() == ["ITCA", "ITVI", "NOS1"] * 2
    assert tables["prices"].historical_zone_reference.isna().sum() == 2
    assert tables["storage"].historical_zone_reference.eq("NO1").all()
    assert tables["exchanges"].origin_historical_zone_reference.eq("IT-Calabria").all()
    assert tables["exchanges"].destination_historical_zone_eic.isna().all()
    history = pd.DataFrame({"area": ["IT-South", "IT-Calabria", "NO1", "NO"]})
    label_replay(history, "area", identity)
    assert history.reference_planning_node.dropna().tolist() == ["ITS1", "ITCA", "NOS1"]
    with pytest.raises(ValueError, match="outside"):
        label_scenario({}, periods + pd.DateOffset(years=22), identity)


def test_power_attribution_preserves_storage_direction_and_fails_bad_transfer():
    areas = pd.Index(["a", "b"])
    a = _incidence(areas, ["a"])
    b = _incidence(areas, ["b"])
    data = {"charge": np.array([[2.]]), "discharge": np.array([[0.]]), "demand": np.array([[1., 3.]]),
            "exchange": np.array([[5.]]), "generation": np.array([[6.]]), "unserved": np.zeros((1, 2)),
            **{name: np.zeros((1, 2)) for name in BALANCE_FIELDS}}
    error, amounts = _aggregate(data, b, a, b-a)
    assert error == 0.
    assert amounts["net_imports_mwh"].tolist() == [[-5, 5]]
    data["exchange"] *= -1
    with pytest.raises(ValueError, match="energy balance"):
        _aggregate(data, b, a, b-a)
    data.update(lower=np.array([[-5.]]), upper=np.array([[8.]]))
    limits = {"2026": [data["lower"].copy(), data["upper"].copy()]}
    _check_limits(data, "2026", limits, {}, 0, 1, slice(None))
    data["upper"] += 1
    with pytest.raises(ValueError, match="directional limits"):
        _check_limits(data, "2026", limits, {}, 0, 1, slice(None))
