import hashlib
from zipfile import ZipFile

import pandas as pd
import pytest

from euroenergy.development_evidence import FEATURES, check_features, check_snapshots, development_clock
from euroenergy.planning_evidence import _storage, legacy_digest, resource_gaps, storage_links
from euroenergy.source_contract import source, summarize


def weather():
    return source(
        "gfs_temperature_c", "NOAA-GFS-00Z-1p00", "development", ["DE-LU"], "a" * 64, "NOAA",
        native_minutes=180, run_utc="2026-03-28T00:00Z", availability_basis="http_last_modified",
        cutoff_utc="2026-03-28T10:00Z", available_at_utc="2026-03-28T03:00Z",
        delivery_start_utc="2026-03-28T23:00Z", delivery_end_exclusive_utc="2026-03-29T22:00Z",
    )


def test_local_cutoffs_follow_berlin_summer_time_and_stop_before_holdout():
    clock = development_clock()
    assert len(clock) == 9788 and clock.utc_start.is_unique
    assert clock.utc_start.max() == pd.Timestamp("2026-04-12T21:45Z")
    days = clock.groupby("as_of_utc").size()
    assert len(days) == 102 and days[pd.Timestamp("2026-03-28T10:00Z")] == 92
    assert days[pd.Timestamp("2026-03-29T09:00Z")] == 96


def test_forecast_proxy_is_never_an_original_price_publication():
    row = weather()
    assert summarize([row])["forecast_eligible_records"] == 0
    with pytest.raises(ValueError, match="Duplicate"):
        summarize([row, row])
    for change in ({"areas": ["DE"]}, {"available_at_utc": "2026-03-28T10:01Z"}, {"unit": "K"},
                   {"forecast_eligible": True}, {"revision_history_verified": True},
                   {"original_publication_utc": row["available_at_utc"]}, {"source_sha256": "bad"},
                   {"delivery_end_exclusive_utc": "2026-04-12T22:15Z"}, {"usage": "forecast"},
                   {"native_minutes": 15}, {"schema": "unknown"}, {"basis": "observed"}):
        with pytest.raises(ValueError):
            summarize([{**row, **change}])


def test_native_prices_retain_the_vintage_and_have_no_delivery_timestamp():
    price = source("fuel_price", "ERAA 2024", "planning", ["European scenario"], "b" * 64, "ERAA",
                   native_minutes=None, edition="ERAA 2024", target_year=2026, native_unit="2023 €/GJ",
                   currency_base_year=2023, availability_basis="scenario_edition", available_at_utc=None)
    assert summarize([price])["records"] == 1
    for change in ({"currency_base_year": 2024}, {"native_unit": "2023 €/ton"},
                   {"delivery_start_utc": "2026-01-01T00:00Z"}, {"native_minutes": 15}):
        with pytest.raises(ValueError):
            summarize([{**price, **change}])


def test_feature_values_and_delivery_keys_are_checked():
    frame = pd.DataFrame([{
        "utc_start": pd.Timestamp("2026-01-03T00:00Z"), "published_at_utc": pd.Timestamp("2026-01-02T03:00Z"),
        "available_at_utc": pd.Timestamp("2026-01-02T03:00Z"), **dict.fromkeys(FEATURES, 1.0),
    }])
    stored = frame.melt(id_vars=list(frame.columns[:3]), var_name="feature")
    check_features(stored.copy(), frame)
    with pytest.raises(ValueError, match="Missing"):
        check_features(stored.iloc[:-1], frame)
    with pytest.raises(ValueError, match="changed"):
        check_features(stored.assign(value=0.1), frame)


def test_outage_as_of_checks_version_and_publication():
    snapshots = pd.DataFrame([{
        "as_of_utc": pd.Timestamp("2026-03-07T10:00Z"), "published_at_utc": pd.Timestamp("2026-03-07T09:59Z"),
        "instance_code": "a", "segment_start_utc": pd.Timestamp("2026-03-08T00:00Z"), "version": 2,
    }])
    check_snapshots(snapshots.copy(), snapshots)
    with pytest.raises(ValueError, match="late"):
        check_snapshots(snapshots.copy(), snapshots.assign(published_at_utc=pd.Timestamp("2026-03-07T10:01Z")))
    with pytest.raises(ValueError, match="version"):
        check_snapshots(snapshots.assign(version=1), snapshots)


def test_storage_missing_values_are_distinct_from_zero():
    stores = pd.DataFrame([{"node": "AT00", "technology": "Battery", "energy_mwh": 10, "charge_mw": float("nan")}])
    assert _storage(stores, 2026) == ["energy_mwh", "charge_mw"]
    assert pd.isna(stores.charge_mw.iloc[0])
    with pytest.raises(ValueError, match="charge_mw"):
        _storage(stores, 2028)
    with pytest.raises(ValueError, match="duplicate"):
        _storage(pd.concat([stores, stores]), 2026)


def test_unpaired_stocks_are_not_inferred_battery_power():
    stores = pd.DataFrame([
        ("AB00", "Battery", 20, None), ("BC00", "Pondage", 15, None),
        ("CD00", "Open loop pumping", 60, 0), ("DE00", "Battery", 30, 2),
    ], columns=["node", "technology", "energy_mwh", "charge_mw"])
    generation = pd.DataFrame([
        ("AB00", "Battery residential", 5, "Market"), ("AB00", "Battery utility scale", 3, "Market"),
        ("CD00", "Open loop pumping", 0, "Market"), ("DE00", "Battery", 7, "Non-Market"),
    ], columns=["node", "technology", "capacity_mw", "market_status"])
    results, inferred = storage_links(stores, generation)
    assert results["inferred_battery_charge_mw"] == 8 and inferred == ["AB00:Battery"]
    assert results["unpaired_storage_mwh"] == 105 and results["eligible_storage_rows"] == 1
    missing = results["unpaired_storage"]
    assert missing["BC00:Pondage"]["reason"] == "no_generation_key"
    assert missing["CD00:Open loop pumping"]["charge_mw"] == 0
    assert missing["DE00:Battery"]["reason"] == "no_positive_market_mw"


def test_only_the_expected_weather_selector_is_excluded(tmp_path):
    p = tmp_path / "scenario.json"
    selector = b'"weather_scenarios":{"2030":"WS003","2035":"WS032","2040":"WS065","2050":"WS091"},'
    p.write_bytes(b'{' + selector + b'"load":20}')
    reference = hashlib.sha256(b'{"load":20}').hexdigest()
    assert legacy_digest(p) == reference
    p.write_bytes(p.read_bytes().replace(b'"load":20', b'"load":21'))
    assert legacy_digest(p) != reference
    p.write_bytes(p.read_bytes().replace(b"WS003", b"WS004"))
    with pytest.raises(ValueError, match="selector"):
        legacy_digest(p)


def test_check_missing_profiles_against_actual_members(tmp_path):
    with ZipFile(tmp_path / "PECD.zip", "w") as archive:
        archive.writestr("PECD/2050/Solar PV Utility BE00.csv", "")
    with ZipFile(tmp_path / "Hydro-Inflow.zip", "w") as archive:
        archive.writestr("Hydro-Inflow/Hydro Inflows/2050/NOS1_Hydro_Inflows_HRI_2050.csv", "")
    case = {"year": 2050, "unmatched_weather_capacity_mw": {"NOS1:Solar_PV_Utility": 10},
            "stores_without_inflow": ["NOS1:HOL"]}
    profiles = ["BE00:Solar_PV_Utility"]
    gaps = resource_gaps(tmp_path, case, profiles)
    assert gaps["NOS1:HOL"]["reason"] == "no_matching_inflow_file"
    assert gaps["NOS1:Solar_PV_Utility"]["unmatched_mw"] == 10
    with pytest.raises(ValueError, match="normalized profiles"):
        resource_gaps(tmp_path, case, [])
    with pytest.raises(ValueError, match="hydro profile"):
        resource_gaps(tmp_path, {**case, "stores_without_inflow": ["NOS1:HRI"]}, profiles)
