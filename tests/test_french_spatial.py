import gzip
import json

import numpy as np
import pandas as pd
import pytest

from euroenergy.french_archive import SERIES, verify
from euroenergy.french_bus_candidates import _candidates
from euroenergy.french_geography import REGIONS, _features, _unique
from euroenergy.french_observations import BEGIN, CHANGE, CLOCK, END, LOAD, START, _clock, _values
from euroenergy.french_spatial import CASES, FUELS, QUARTERS, _calibration, allocate
from euroenergy.french_validation import _actual, _check_repeat
from euroenergy.source_contract import RTE_FIELDS, source, summarize


def test_compact_boundary_stream_and_containing_commune(tmp_path):
    path = tmp_path / "areas.geojson.gz"
    features = [{"key": "x" * (1 << 20)}, {"key": "b"}]
    text = json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":"))
    path.write_bytes(gzip.compress(text.encode()))
    assert list(_features(path)) == features
    path.write_bytes(gzip.compress(text[:-4].encode()))
    with pytest.raises(ValueError):
        list(_features(path))
    parents = {"parent": ("11", "75", "parent"), "child": ("11", "75", "parent"),
               "other": ("11", "75", "other")}
    assert _unique(["parent", "child"], parents) == "parent"
    assert _unique(["parent", "other"], parents) is None
    assert _unique(["child"], parents) is None


def test_archive_rejects_missing_documents_and_wrong_source(tmp_path):
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps({"schema_version": 1, "forecast_eligible": False, "records": {}}))
    with pytest.raises(ValueError, match="Incomplete"):
        verify(tmp_path)
    row = source("rte_consommation", SERIES, "historical_reconstruction", ["FR"], "b"*64, "Etalab",
                 insee_region="11", series_id="11/consommation", native_minutes=30,
                 availability_basis="retrospective_capture", available_at_utc="2026-12-15T00:00Z",
                 delivery_start_utc=BEGIN.isoformat(), delivery_end_exclusive_utc=START.isoformat())
    assert summarize([row])["records"] == 1
    for changes in ({"insee_region": "20"}, {"native_minutes": 15}, {"areas": ["DE"]}, {"usage": "forecast"},
                    {"available_at_utc": "2026-03-19T00:00Z"}, {"forecast_eligible": True},
                    {"field": "rte_ech_physiques", "series_id": "11/ech_physiques"},
                    {"delivery_start_utc": START.isoformat(), "delivery_end_exclusive_utc": END.isoformat()}):
        with pytest.raises(ValueError):
            summarize([{**row, **changes}])


def _mapping():
    municipal = pd.DataFrame({"region": ["11", "11"], "department": ["75", "75"],
                              "parent": ["a", "b"]}, index=["a", "b"], dtype="string")
    buses = pd.DataFrame({"region": "11", "voltage": 225., "communes_5m": ["a", "b"],
                          "communes_100m": ["a", "b"], "stable_municipality": ["a", "b"]},
                         index=["busA", "busB"])
    rows = pd.DataFrame({"site_id": "one", "region": "11", "delivery": "a", "installation": "b",
                         "codedepartement": "75", "departement": "D", "site_department": "D",
                         "voltage": 225, "installed_mw": 12.}, index=["plant1", "plant2"])
    return rows.astype({"region": "string", "codedepartement": "string"}), buses, municipal


def test_same_site_can_serve_two_units_but_bus_is_only_a_candidate():
    rows, buses, municipal = _mapping()
    screen = _candidates(rows, buses, municipal)
    assert screen.candidate_bus.eq("busA").all()
    assert screen.installation_5m.eq("busB").all()
    assert not screen.confirmed_injection_bus.any() and not screen.forecast_eligible.any()
    rows.loc["plant2", "site_id"] = "two"
    result = _candidates(rows, buses, municipal)
    assert result.status.eq("competing_sites").all() and result.candidate_bus.isna().all()


def test_exclude_conflicting_departments_resolutions_and_missing_voltages():
    rows, buses, municipal = _mapping()
    rows.loc["plant1", "site_department"] = "Other"
    rows.loc["plant2", "voltage"] = 63
    assert _candidates(rows, buses, municipal).status.tolist() == [
        "different_site_department", "voltage_not_represented"]
    rows, buses, municipal = _mapping()
    buses.loc["busB", "communes_100m"] = "a"
    assert _candidates(rows, buses, municipal).status.eq("resolution_disagreement").all()
    rows.loc["plant1", "region"] = "24"
    with pytest.raises(ValueError, match="municipality"):
        _candidates(rows, buses, municipal)


def _raw():
    idx = CLOCK.repeat(len(REGIONS))
    wall = idx.tz_convert("Europe/Paris")
    frame = pd.DataFrame({"code_insee_region": list(REGIONS)*len(CLOCK), "date_heure": idx.strftime("%Y-%m-%dT%H:%M:%S+00:00"),
                          "nature": "Données consolidées", "date": wall.strftime("%Y-%m-%d"),
                          "heure": wall.strftime("%H:%M"), "libelle_region": list(REGIONS)*len(CLOCK)})
    for name in RTE_FIELDS:
        frame[name] = 60 if name == LOAD else (10 if name not in ("pompage", "ech_physiques") else 0)
    frame["stockage_batterie"] = frame["destockage_batterie"] = 0
    duplicate = frame[idx.isin(CHANGE)].copy()
    duplicate["heure"] = duplicate.heure.str.replace("03:", "02:", regex=False)
    duplicate[LOAD] = 9999
    return pd.concat([duplicate, frame], ignore_index=True)


def test_validate_spring_wall_time_before_deduplicating_and_independently_rebuild(tmp_path):
    raw = _raw()
    valid, excluded = _clock(raw)
    assert len(valid) == 8064 and len(excluded) == 24 and valid[LOAD].max() == 60
    raw.to_csv(tmp_path / "regional.csv", sep=";", index=False)
    actual, gap = _actual(tmp_path)
    assert len(actual["load"]) == 4032 and abs(gap).max() == 0
    with pytest.raises(ValueError, match="duplicated"):
        _clock(pd.concat([raw, raw.iloc[[-1]]], ignore_index=True))
    with pytest.raises(ValueError, match="Incomplete"):
        _clock(raw.iloc[:-1])
    raw.loc[0, "heure"] = "01:00"
    with pytest.raises(ValueError, match="clock"):
        _clock(raw)
    with pytest.raises(ValueError, match="regional sign"):
        _values(valid.assign(pompage=3))


def test_prior_week_only_and_fallback_weights_preserved():
    panel = _values(_clock(_raw())[0])[[LOAD, *FUELS]]
    with pytest.raises(ValueError, match="preceding"):
        _calibration(panel)
    prior = panel.loc[panel.index.get_level_values(0) < START].copy()
    prior.loc[prior.index.get_level_values(1) == "11", LOAD] = 100
    buses = pd.DataFrame({"region": [*REGIONS, pd.NA], "voltage": 400., "control_weight": 1/13},
                         index=[*REGIONS, "outside"])
    assets = pd.DataFrame({"asset_eic": ["unit1", "unit2"], "category": "Nucléaire", "region": ["11", "24"],
                           "candidate_bus": ["11", pd.NA], "installed_mw": [5., 15.], "confirmed_injection_bus": False,
                           "voltage": 400., "forecast_eligible": False, "bus_evidence": ["geographic_candidate", "unresolved"]})
    demand = pd.Series(130., index=QUARTERS)
    gen = pd.DataFrame(0., index=QUARTERS, columns=[*FUELS, "battery"])
    gen.nucleaire = 65.
    market = demand, gen, gen*2
    groups = {}
    for name, (load, supply, reserve), _, worst, _ in allocate(buses, assets, market, prior):
        assert np.allclose(load[:, -1], 10) and np.allclose(supply[:, -1], 5)
        assert np.allclose(reserve[:, -1], 10) and worst < 1e-8
        groups[name] = load, supply
    assert tuple(groups) == CASES
    assert np.allclose(groups["register_nuclear"][1][:, :2], [15, 45])
    assert groups["prior_load"][0][0, 0] > groups["equal_sites"][0][0, 0]
    assets.loc[0, "region"] = "24"
    with pytest.raises(ValueError, match="nuclear"):
        list(allocate(buses, assets, market, prior))


def test_repeat_requires_two_folders_and_matching_evidence(tmp_path):
    with pytest.raises(ValueError, match="different result"):
        _check_repeat(tmp_path, tmp_path)
    for name in ("first", "second"):
        path = tmp_path / name
        path.mkdir()
        (path / "geography.json").write_text(name)
    with pytest.raises(ValueError, match="Different French output"):
        _check_repeat(tmp_path / "first", tmp_path / "second")


def test_combined_inventory_retains_both_snapshots_without_promoting_bus_evidence():
    from euroenergy.assignment_evidence import _french_candidates

    rows = pd.DataFrame({"march_status": "inferred_between_snapshots", "asset_id": "unit",
                         "cohort": ["first", "last"], "site_id": "s", "bidding_zone_eic": "z",
                         "planning_area": "FR00", "capacity_mw": 230.})
    links = pd.DataFrame({"asset_eic": ["unit"], "candidate_bus": "b", "zone": "FR",
                          "bus_evidence": "geographic_candidate", "confirmed_injection_bus": False,
                          "forecast_eligible": False, "site_id": "s", "bidding_zone_eic": "z",
                          "installed_mw": 230., "planning_assumption": "FR00", "voltage": 225})
    buses = pd.DataFrame({"country": "FR", "dc": "f", "voltage": 225}, index=["b"])
    result = _french_candidates(rows, links, buses)
    assert result.candidate_bus.eq("b").all() and len(result.drop_duplicates("asset_id")) == 1
    with pytest.raises(ValueError, match="scope"):
        _french_candidates(rows.iloc[:1], links, buses)
    with pytest.raises(ValueError, match="voltage"):
        _french_candidates(rows, links, buses.assign(voltage=400))
    with pytest.raises(ValueError, match="capacity"):
        _french_candidates(rows, links.assign(installed_mw=460), buses)
    with pytest.raises(ValueError, match="scope"):
        _french_candidates(rows, links.assign(confirmed_injection_bus=True), buses)
