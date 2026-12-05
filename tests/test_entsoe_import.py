import csv
from zipfile import ZipFile

import pandas as pd
import pytest

from euroenergy.day_ahead import _snapshot
from euroenergy.entsoe_import import SOURCE_EVOLUTION, SOURCE_UPDATE, _normalize_file, import_entsoe_exports


ZONE = "10Y1001A1001A82H"
COMMON = ["DateTime(UTC)", "ResolutionCode", "AreaCode", "AreaTypeCode", "UpdateTime(UTC)"]
PRICE = [*COMMON, "ContractType", "Currency", "Price[Currency/MWh]", "InstanceCode", "Sequence"]


def _tsv(path, columns, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t")
        writer.writerow(columns)
        writer.writerows(rows)
    return path


def test_price_import_preserves_earlier_revisions_and_rejects_conflicting_copies(tmp_path):
    first = ("2026-04-13 00:00:00", "PT15M", ZONE, "BZN", "2026-04-12 11:00",
             "Day-ahead", "EUR", -10, "test-1", 1)
    new = ("2026-04-13 00:00:00", "PT15M", ZONE, "BZN", "2026-04-12 12:00",
           "Day-ahead", "EUR", 15, "test-2", 1)
    intraday = (*first[:5], "Intraday", "CHF", -99, "test-3", 1)
    control_area = (*first[:3], "CTA", *first[4:])
    input_one = _tsv(tmp_path / "first.csv", PRICE, [first, intraday, control_area])
    input_two = _tsv(tmp_path / "later.csv", PRICE, [first, new])
    output = tmp_path / "actual.csv"
    result = import_entsoe_exports([input_one, input_two], output, kind="prices", area="DE-LU",
                                  verified_update_times=True)
    prices = pd.read_csv(output)
    assert result["intervals"] == 1
    assert result["revision_rows"] == 2
    assert len(result["inputs"][0]["sha256"]) == 64
    assert prices.observed_price_eur_per_mwh.tolist() == [-10, 15]
    assert prices.source_instance_code.tolist() == ["test-1", "test-2"]
    assert prices.available_at_utc.tolist() == ["2026-04-12 11:00:00+00:00", "2026-04-12 12:00:00+00:00"]

    conflict = _tsv(tmp_path / "conflict.csv", PRICE, [(*first[:7], 20, *first[8:])])
    previous = output.read_bytes()
    with pytest.raises(ValueError, match="Conflicting"):
        import_entsoe_exports([input_one, conflict], output, kind="prices", area="DE-LU", verified_update_times=True)
    assert output.read_bytes() == previous


def test_price_import_can_select_an_auction_sequence_before_revision_matching(tmp_path):
    result_time = ("2026-03-19 00:00", "PT15M", ZONE, "BZN", "2026-03-18 12:45", "Day-ahead", "EUR")
    source = _tsv(tmp_path / "sequences.csv", PRICE, [(*result_time, 20, "sdac", 1), (*result_time, 40, "other", 2)])
    output = tmp_path / "selected.csv"
    report = import_entsoe_exports([source], output, kind="prices", area="DE-LU", verified_update_times=True,
                                   price_sequence=1)
    assert report["price_sequence"] == 1
    assert pd.read_csv(output).observed_price_eur_per_mwh.tolist() == [20]


def test_imported_load_revisions_follow_auction_cutoff(tmp_path):
    raw = _tsv(tmp_path / "load.csv", [*COMMON, "TotalLoad[MW]"], [
        ("13/04/2026 00:00:00", "PT60M", ZONE, "BZN", "12/04/2026 08:31", 1_000),
        ("13/04/2026 00:00:00", "PT60M", ZONE, "BZN", "12/04/2026 09:31", 1_100),
    ])
    output = tmp_path / "demand.csv"
    result = import_entsoe_exports([raw], output, kind="load", area="DE-LU", verified_update_times=True)
    timeline = pd.date_range("2026-04-13T00:00Z", periods=4, freq="15min")
    selected = _snapshot(output.read_bytes(), "demand.csv", "area", ["DE-LU"], ["demand_mw"], timeline,
                         pd.Timestamp("2026-04-12T09:00Z"))
    assert result["revision_rows"] == 8
    assert selected.demand_mw.tolist() == [1_000] * 4
    assert selected.native_minutes.tolist() == [60] * 4


def test_load_history_zip_keeps_evolution_separate_from_export_update(tmp_path):
    raw = _tsv(tmp_path / "2026_04_DayAheadTotalLoadForecast_6.1.B_ValueHistory_r3.csv",
               [*COMMON, "TotalLoad[MW]", "EvolutionDateTime(UTC)", "Label"], [
                   ("2026-04-12 21:45", "PT15M", ZONE, "BZN", "2026-11-23 09:00",
                    1_000, "2026-04-11 08:31", "Initial"),
                   ("2026-04-12 21:45", "PT15M", ZONE, "BZN", "2026-11-23 09:00",
                    1_100, "", "Gate Closure"),
                   ("2026-04-12 22:00", "PT15M", ZONE, "BZN", "2026-11-23 09:00",
                    1_200, "2026-04-12 08:31", "Initial"),
               ])
    archive_path = raw.with_suffix(".zip")
    with ZipFile(archive_path, "w") as archive:
        archive.write(raw, arcname=raw.name)

    history = _normalize_file(archive_path, archive_path.read_bytes(), "load-history", ZONE,
                              delivery_end=pd.Timestamp("2026-04-12T22:00Z"))

    assert history.demand_mw.tolist() == [1_000]
    assert history[SOURCE_EVOLUTION].iat[0] == pd.Timestamp("2026-04-11T08:31Z")
    assert history[SOURCE_UPDATE].iat[0] == pd.Timestamp("2026-11-23T09:00Z")


def test_snapshot_evidence_does_not_backdate_availability(tmp_path):
    raw = _tsv(tmp_path / "load.csv", [*COMMON, "TotalLoad[MW]"], [
        ("2026-04-13 00:00:00", "PT15M", ZONE, "BZN", "2026-04-12 08:31", 1_000),
    ])
    output = tmp_path / "demand.csv"
    with pytest.raises(ValueError, match="Choose either"):
        import_entsoe_exports([raw], output, kind="load", area="DE-LU")
    with pytest.raises(ValueError, match="later than"):
        import_entsoe_exports([raw], output, kind="load", area="DE-LU", snapshot_utc="2026-04-12T08:00Z")
    import_entsoe_exports([raw], output, kind="load", area="DE-LU", snapshot_utc="2026-04-12T10:00Z")
    rows = pd.read_csv(output)
    assert rows.source_updated_at_utc.iat[0] == "2026-04-12 08:31:00+00:00"
    assert rows.available_at_utc.iat[0] == "2026-04-12 10:00:00+00:00"
    with pytest.raises(ValueError, match="lacks 1 pre-cutoff"):
        _snapshot(output.read_bytes(), "demand.csv", "area", ["DE-LU"], ["demand_mw"],
                  pd.DatetimeIndex(["2026-04-13T00:00Z"]), pd.Timestamp("2026-04-12T09:00Z"))


def test_import_rejects_hourly_prices_for_quarter_hour_benchmark(tmp_path):
    input_path = _tsv(tmp_path / "prices.csv", PRICE, [
        ("2026-04-13 00:00:00", "PT60M", ZONE, "BZN", "2026-04-12 11:00", "Day-ahead", "EUR", 20, "test-1", 1),
    ])
    with pytest.raises(ValueError, match="native PT15M"):
        import_entsoe_exports([input_path], tmp_path / "actual.csv", kind="prices", area="DE-LU",
                              verified_update_times=True)
