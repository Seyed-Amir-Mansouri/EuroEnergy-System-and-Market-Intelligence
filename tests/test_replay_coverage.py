import json
from zipfile import ZipFile

import pandas as pd
import pytest

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.replay_coverage import _price_support, replay_coverage


TIMES = pd.date_range("2026-03-23T00:00Z", periods=4, freq="15min")


def _prices(zone="NO1", area="NO1", relation="same_area", minutes=15):
    return pd.DataFrame({
        "utc_start": TIMES, "observed_zone": zone, "model_market_area": area,
        "geography_match": relation, "native_minutes": minutes,
        "observed_price_eur_per_mwh": [0, -1, 2, 1], "simulated_price_eur_per_mwh": 1.0,
        "diagnostic_interval": [False, False, True, False],
    })


@pytest.mark.parametrize("zone,area,relation,minutes,status", [
    ("NO1", "NO1", "same_area", 15, "supported"),
    ("NO1", "NO", "aggregated_area_proxy", 15, "approximated"),
    ("CH", "CH", "same_area", 60, "approximated"),
    ("IE(SEM)", "IE", "partial_area_proxy", 15, "approximated"),
])
def test_zone_comparison_requires_matching_geography_and_cadence(zone, area, relation, minutes, status):
    mapping = {zone: (area, "modelled", True)}
    data = _prices(zone, area, relation, minutes)
    record = _price_support(zone, mapping, data, TIMES)
    assert record["status"] == status
    assert record["matched_excluding_diagnostics"] == 3
    with pytest.raises(ValueError):
        _price_support(zone, mapping, pd.concat([data, data.iloc[:1]]), TIMES)
    with pytest.raises(ValueError):
        _price_support(zone, mapping, data.iloc[1:], TIMES)
    with pytest.raises(ValueError):
        _price_support(zone, mapping, data.assign(model_market_area="GB"), TIMES)


def test_quarter_hour_timestamps_alone_do_not_prove_native_prices():
    mapping = {"NO1": ("NO1", "modelled", True)}
    flat = _prices().assign(observed_price_eur_per_mwh=35)
    result = _price_support("NO1", mapping, flat, TIMES)
    assert result["status"] == "approximated"
    assert result["reasons"] == ["no_within_hour_variation"]
    empty = _prices().assign(observed_price_eur_per_mwh=float("nan"))
    assert _price_support("NO1", mapping, empty, TIMES)["status"] == "unsupported"


def test_cross_checks_catalog_without_loading_price_values(tmp_path, monkeypatch):
    monkeypatch.setattr("euroenergy.replay_coverage.COUNTRIES", ["DE", "LU", "UA"])
    monkeypatch.setattr("euroenergy.replay_coverage.OUTSIDE_GRID", ["CY"])
    summary = {
        "study": "historical_reconstruction", "start": TIMES[0].isoformat(),
        "end_exclusive": "2026-03-23T01:00Z", "replay_intervals": 4, "market_areas": ["DE-LU"],
        "network_buses": 3, "observed_price_zones": 1, "matched_price_intervals": 3,
        "market_input_manifest_sha256": "a" * 64, "excluded_price_units": {"UA-IPS": "UAH / MWh"},
    }
    (tmp_path / "summary.json").write_text(json.dumps(summary))
    coverage = pd.DataFrame({
        "country": ["DE", "LU", "UA", "CY"], "model_market_area": ["DE-LU", "DE-LU", "UA", None],
        "market_status": ["modelled", "modelled", "grid_only", "outside_source_grid"],
        "price_series": ["DE-LU", "DE-LU", None, None], "grid_buses": [1, 1, 1, 0],
        "load_total_intervals": 4, "load_observed_intervals": [4, 4, 0, 0], "load_interpolated_intervals": 0,
        "demand_and_generation_source": "example", "native_load_minutes": 15,
    })
    coverage.to_csv(tmp_path / "coverage.csv", index=False)
    _prices("DE-LU", "DE-LU").to_csv(tmp_path / "price_comparison.csv", index=False)
    catalog = pd.DataFrame({
        "DateTime(UTC)": "2026-03-23 00:00:00", "ResolutionCode": "PT60M", "AreaTypeCode": "BZN",
        "AreaCode": [BIDDING_ZONE_EIC[z] for z in ("DE-LU", "CY", "UA-IPS")],
        "Currency": ["EUR", "EUR", "UAH"], "ContractType": "Day-ahead",
    })
    archive = tmp_path / "catalog.zip"
    with ZipFile(archive, "w") as data:
        data.writestr("catalog.csv", catalog.to_csv(sep="\t", index=False))
    result = replay_coverage(tmp_path, tmp_path / "report.json", price_catalog=archive)
    assert result["catalog_zone_counts"] == {"approximated": 1, "unsupported": 2}
    assert result["price_zones"]["DE-LU"]["reasons"] == ["catalog_resolution_differs"]
    assert result["price_zones"]["UA-IPS"]["excluded_price_unit"] == "UAH / MWh"
    assert result["price_zones"]["CY"]["status"] == "unsupported"
    assert result["country_and_territory_count"] == 4
    with pytest.raises(FileExistsError):
        replay_coverage(tmp_path, tmp_path / "report.json")
    coverage.iloc[1:].to_csv(tmp_path / "coverage.csv", index=False)
    with pytest.raises(ValueError, match="reconcile"):
        replay_coverage(tmp_path, tmp_path / "other.json")
