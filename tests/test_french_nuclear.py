from pathlib import Path
import json
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pytest

from euroenergy.entsoe_outages import ARCHIVE_ITEM, FEATURES, _read_month, reconstruct_outages
from euroenergy.entsoe_schedule import EIC
from euroenergy.french_nuclear import _cutoffs, unit_limits
from euroenergy.french_nuclear_audit import reconstruct
from euroenergy.french_nuclear_replay import OFFER, capacity
from euroenergy.nordic_archive import CLOCK
from euroenergy.source_contract import source, summarize


def _notice(month, version, *, unit="a", area="FR", area_type="BZN/CTA", status="Active"):
    start, stop = f"2026-{month:02d}-23 00:00", f"2026-{month:02d}-24 00:00"
    return {"AreaCode": EIC[area], "AreaTypeCode": area_type, "AssetType": "GENERATION", "InstanceCode": "one",
            "AssetCode": unit, "ProductionType": "Nuclear", "Version": version, "Status": status,
            "StartOutage(UTC)": start, "EndOutage(UTC)": stop, "StartTimeSeries(UTC)": start,
            "EndTimeSeries(UTC)": stop, "VersionPublicationTimestamp(UTC)": f"2026-03-{18+version:02d} 01:00",
            "OldVersion": "true" if version == 1 else "false", "Type": "Planned", "AvailableCapacity[MW]": 0.}


def _save(tmp_path, month, rows):
    path = tmp_path / "generation-outages" / f"2026_{month:02d}_{ARCHIVE_ITEM}.zip"
    path.parent.mkdir(exist_ok=True)
    with ZipFile(path, "w") as archive:
        archive.writestr(path.stem + ".csv", pd.DataFrame(rows).to_csv(sep="\t", index=False))
    return path


def test_revised_outage_moved_to_next_month_removed_only_after_its_publication(tmp_path):
    _save(tmp_path, 3, [_notice(3, 1)])
    _save(tmp_path, 4, [_notice(4, 2)])
    schedule = _cutoffs().iloc[:1]
    stale, _, _ = reconstruct_outages(tmp_path, schedule, "FR")
    assert stale[FEATURES[0]].iloc[0] == 1
    months = pd.DatetimeIndex(["2026-04-01T00:00Z", "2026-03-01T00:00Z"])
    revised, snapshots, sources = reconstruct_outages(tmp_path, schedule, "FR", revision_months=months)
    assert snapshots.empty and len(sources) == 2 and revised[FEATURES[0]].iloc[0] == 0
    earlier = schedule.assign(as_of_utc=pd.Timestamp("2026-03-20T00:59Z"))
    _, snapshots, _ = reconstruct_outages(tmp_path, earlier, "FR", revision_months=months)
    assert snapshots.version.tolist() == [1]
    for wrong in (["2026-04-01"], ["2026-04-01T01:00Z"], ["2026-04-02T00:00Z"]):
        with pytest.raises(ValueError, match="month starts"):
            reconstruct_outages(tmp_path, schedule, "FR", revision_months=wrong)


def test_combined_area_type_limited_to_exact_french_domain(tmp_path):
    path = _save(tmp_path, 3, [_notice(3, 1), _notice(3, 1, area="DE-LU")])
    assert len(_read_month(path, path.read_bytes(), "FR")) == 1
    assert _read_month(path, path.read_bytes(), "DE-LU").empty
    path = _save(tmp_path, 3, [_notice(3, 1), _notice(3, 2, area_type="BZN")])
    with pytest.raises(ValueError, match="Mixed"):
        _read_month(path, path.read_bytes(), "FR")


def test_unit_quarter_limits_take_minimum_without_counting_a_unit_twice(tmp_path):
    first = _notice(3, 1)
    first["AvailableCapacity[MW]"] = 75
    second = {**first, "InstanceCode": "two", "AvailableCapacity[MW]": 20,
              "StartTimeSeries(UTC)": "2026-03-23 00:14", "EndTimeSeries(UTC)": "2026-03-23 00:15"}
    path = _save(tmp_path, 3, [first, second])
    auctions = _cutoffs().iloc[:2]
    _, visible, _ = reconstruct_outages(tmp_path, auctions, "FR")
    installed = pd.Series({"a": 100., "b": 120.})
    panel, ceiling = unit_limits(auctions, visible, installed)
    assert panel["a"].tolist() == [20., 75.] and panel["b"].isna().all()
    assert ceiling.tolist() == [140., 195.]
    raw = _read_month(path, path.read_bytes(), "FR")
    alt, totals, _, duplicates = reconstruct(auctions, raw, installed)
    np.testing.assert_allclose(alt, panel.values, equal_nan=True)
    np.testing.assert_array_equal(totals, ceiling)
    assert duplicates == 1
    for bad in (pd.Series({"b": 120.}), pd.Series({"a": 72.})):
        with pytest.raises(ValueError, match="Unlinked"):
            unit_limits(auctions, visible, bad)


def test_offer_ceiling_cannot_raise_original_or_change_other_fuels():
    original = pd.DataFrame({OFFER: 15., "FR/Solar": 25.}, index=CLOCK)
    limits = pd.Series([30., 10.] * 336, index=CLOCK)
    changed = capacity(original, limits)
    assert changed[OFFER].tolist() == [15., 10.] * 336
    assert changed["FR/Solar"].equals(original["FR/Solar"]) and original[OFFER].eq(15.).all()
    for wrong in (limits.shift(1), limits * -1., limits.iloc[:-1]):
        with pytest.raises(ValueError):
            capacity(original, wrong)


def test_cross_month_inventory_excludes_unavailable_versions_and_forecast_use():
    row = source("outage_available_capacity", ARCHIVE_ITEM, "historical_reconstruction", ["FR"], "a"*64, "local",
                 eic=[EIC["FR"]], area_type="BZN/CTA", production_type="Nuclear", asset_type="GENERATION",
                 delivery_start_utc="2026-03-23T00:00Z", delivery_end_exclusive_utc="2026-03-23T02:00Z",
                 segment_start_utc="2026-03-23T00:00Z", segment_end_utc="2026-03-23T03:00Z",
                 version_published_utc="2026-03-21T23:59Z", availability_basis="version_publication", native_minutes=None,
                 cutoff_utc="2026-03-22T00:00Z", available_at_utc=None, asset_code="a", instance_code="event",
                 revision=2, available_capacity_mw=50., revision_archive_sha256="b"*64, assignment_sha256="c"*64)
    assert summarize([row])["forecast_eligible_records"] == 0
    for invalid in ({"version_published_utc": "2026-03-22T00:01Z"}, {"usage": "development"},
                    {"asset_type": "PRODUCTION"}, {"area_type": "CTA"}, {"revision_archive_sha256": ""},
                    {"assignment_sha256": "bad"}, {"revision": 1.5}, {"revision": True},
                    {"forecast_eligible": True}, {"cutoff_utc": "2026-03-22T01:00Z"}, {"available_capacity_mw": -1}):
        with pytest.raises(ValueError):
            summarize([{**row, **invalid}])


def test_frozen_french_nuclear_benchmark_preserves_price_regression_and_missing_versions():
    proof = json.loads(Path("docs/benchmarks/march-2026-french-nuclear.json").read_bytes())
    assert proof["forecast_eligible"] is False and proof["identical_files_and_scores"] is True
    inputs = proof["inputs"]
    assert len(inputs["sources"]) == 6 and inputs["original_history_verified"] is False
    assert inputs["versions"]["additional_versions"] == 104
    assert inputs["versions"]["instances_without_all_version_numbers"] == 8
    assert inputs["changed_quarters"] == 672
    assert inputs["cases"]["cross_month"]["unit_quarters_with_notice"] == 11086
    assert all(r["unit_quarters_checked"] == 57*672 for r in proof["verified_unit_arrays"].values())
    assert proof["historical_notice_inventory"]["records"] == sum(day["reconciled"] for day in inputs["daily"])
    cases = proof["cases"]
    for row in cases.values():
        assert row["price_eur_per_mwh"]["count"] == 38*672
        assert row["spread_eur_per_mwh"]["count"] == 17*672
        assert row["free_exchanges"]["count"] == 27*672
        assert row["max_balance_difference_mw"] < 1e-5
    assert cases["march_only"]["quarters_reported_above_offer"] == 537
    assert cases["cross_month"]["quarters_reported_above_offer"] == 0
    assert cases["final_retrospective"]["quarters_reported_above_offer"] == 1
    assert cases["cross_month"]["price_eur_per_mwh"]["mae"] > cases["reference"]["price_eur_per_mwh"]["mae"]
    assert cases["cross_month"]["france_nuclear"]["mae"] < cases["reference"]["france_nuclear"]["mae"]


def test_french_nuclear_inventory_preserves_prior_evidence():
    base = Path("docs/benchmarks")
    previous = json.loads((base / "source-inventory-france-2026.json").read_bytes())
    report = json.loads((base / "source-inventory-france-nuclear-2026.json").read_bytes())
    replay = json.loads((base / "march-2026-french-nuclear.json").read_bytes())
    batch = report["extension"]
    assert previous["records"] == report["unchanged_records"] == 7607
    assert previous["records_sha256"] == batch["preceding_records_sha256"]
    assert report["records"] == report["unchanged_records"] + batch["notices"]["records"] == 7748
    assert batch["notices"] == replay["historical_notice_inventory"]
    assert batch["assignment_sha256"] == replay["inputs"]["assignment_sha256"]
    assert batch["source_digest"] == replay["inputs"]["source_digest"]
    for field in ("entsoe", "gfs_receipts_sha256", "planning_files_sha256", "forecast_eligible_records"):
        assert report[field] == previous[field]
