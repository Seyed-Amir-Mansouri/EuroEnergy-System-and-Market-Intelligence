import gzip
import json
from zipfile import ZipFile

import pandas as pd
import pytest

from euroenergy.flow_based import FlowBasedDomain
from euroenergy.jao_import import import_jao_final


@pytest.mark.parametrize("compressed", [False, True])
def test_jao_api_export_requires_complete_pages_and_keeps_response_clock_as_metadata(tmp_path, compressed):
    row = {"id": 17, "dateTimeUtc": "2026-03-18T23:00:00Z", "presolved": True,
           "ram": 50, "ptdf_DE": 0.2, "ptdf_FR": -0.1, "ptdf_CH": 0.3}
    payload = {"data": [row], "lastModifiedOn": "2026-03-18T08:50:45.99Z", "rejected": False,
               "skip": 0, "totalRowsWithFilter": 2}
    source = tmp_path / ("final.json.gz" if compressed else "final.json")
    output = tmp_path / "domain"

    def write_source():
        raw = json.dumps(payload).encode()
        source.write_bytes(gzip.compress(raw) if compressed else raw)

    write_source()
    with pytest.raises(ValueError, match="complete result set"):
        import_jao_final(source, output, hourly_capacity=True)
    assert not output.exists()

    payload["totalRowsWithFilter"] = 1
    write_source()
    result = import_jao_final(source, output, hourly_capacity=True)
    frame = pd.read_csv(output / "flow_based.csv")
    assert result["snapshot_utc"] is None
    assert result["api_response_last_modified"] == payload["lastModifiedOn"]
    assert result["exported_periods"] == 4
    assert result["periods"][0]["transparency_only_hubs"] == ["CH"]
    assert set(frame) == {"utc_start", "constraint", "ram_mw", "area", "ptdf"}
    assert frame.groupby("area").ptdf.first().to_dict() == {"DE": 0.2, "FR": -0.1}


@pytest.mark.parametrize(("changed", "available"), [
    ("2026-03-18T08:50:45.99Z", "2026-03-18T09:03:00Z"),
    ("2026-03-18T09:15:00Z", "2026-03-18T09:15:00Z"),
])
def test_jao_monitoring_uses_the_later_publication_clock(tmp_path, changed, available):
    domain = tmp_path / "final.json"
    payload = {
        "data": [{"id": 17, "dateTimeUtc": "2026-03-18T23:00:00Z", "presolved": True,
                  "ram": 50, "ptdf_DE": 0.2, "ptdf_FR": -0.1}],
        "lastModifiedOn": changed, "rejected": False, "skip": 0, "totalRowsWithFilter": 1,
    }
    domain.write_text(json.dumps(payload), encoding="utf-8")
    monitoring = tmp_path / "monitoring.json"
    status = {"businessDayUtc": "2026-03-18T23:00:00Z", "page": "Final Computation",
              "status": "Received", "lastModifiedOn": "2026-03-18T10:03:00+01:00"}
    unrelated = dict(status, page="Pre-Final Computation (Early Publication)", lastModifiedOn="2026-03-18T08:00:00+01:00")
    monitoring.write_text(json.dumps({"data": [unrelated, status], "rejected": False}), encoding="utf-8")
    output = tmp_path / "domain"
    result = import_jao_final(domain, output, hourly_capacity=True, publication_monitoring=monitoring)
    receipts = result["publication_monitoring"]
    expected = pd.Timestamp(available)
    data = pd.read_csv(output / "flow_based.csv")
    assert result["snapshot_utc"] is None
    assert receipts["received_status_last_modified_utc"] == "2026-03-18T09:03:00+00:00"
    assert receipts["available_at_utc"] == expected.isoformat()
    assert pd.to_datetime(data.available_at_utc, utc=True).eq(expected).all()

    status["status"] = "Pending"
    monitoring.write_text(json.dumps({"data": [unrelated, status], "rejected": False}), encoding="utf-8")
    with pytest.raises(ValueError, match="one Received Final Computation"):
        import_jao_final(domain, tmp_path / "pending", publication_monitoring=monitoring)


def test_jao_conversion_preserves_source_periods_hub_signs_and_snapshot(tmp_path):
    raw = "Id;DateTimeUtc;Presolved;Ram;Ptdf_DE;Ptdf_ALDE;Ptdf_optional\n" + (
        "01;2026/03/18 23:00:00;True;50;0.2;-0.1;\n"
        "02;2026/03/18 23:00:00;False;10;0.4;-0.2;\n"
        "03;2026/03/18 23:30:00;True;70;-0.2;0.1;\n"
    )
    archive_path = tmp_path / "core.zip"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr("finalComputation.csv", raw)
    capture = pd.Timestamp("2026-03-18T09:00Z")
    result = import_jao_final(archive_path, tmp_path / "domain", captured_at_utc=capture.isoformat())
    path = tmp_path / "domain" / "flow_based.csv"
    periods = pd.DatetimeIndex(["2026-03-18T23:00Z", "2026-03-18T23:30Z"])
    domain = FlowBasedDomain.from_vintages(path.read_bytes(), periods, ["DE", "ALDE"], capture)

    assert result["source_periods"] == 2
    assert result["presolved_constraints"] == 2
    assert result["periods"][0]["empty_hub_columns"] == ["optional"]
    assert domain.at(periods[0]).ptdf.loc["01"].to_dict() == {"ALDE": -0.1, "DE": 0.2}
    assert domain.at(periods[1]).ram_mw.to_dict() == {"03": 70}
    with pytest.raises(ValueError, match="missing 2 replay periods"):
        FlowBasedDomain.from_vintages(path.read_bytes(), periods, ["DE", "ALDE"], capture - pd.Timedelta(seconds=1))


def test_jao_rejects_partly_reported_hub(tmp_path):
    raw = tmp_path / "final.csv"
    raw.write_text(
        "Id;DateTimeUtc;Presolved;Ram;Ptdf_DE;Ptdf_ALDE\n"
        "1;2026/03/18 23:00:00;True;50;0.2;-0.1\n"
        "2;2026/03/18 23:00:00;True;100;0.3;\n", encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Incomplete PTDF"):
        import_jao_final(raw, tmp_path / "domain")
    assert not (tmp_path / "domain").exists()


def test_jao_swiss_ptdfs_are_reported_as_transparency_only(tmp_path):
    raw = tmp_path / "final.csv"
    raw.write_text(
        "Id;DateTimeUtc;Presolved;Ram;Ptdf_DE;Ptdf_ALBE;Ptdf_CH\n"
        "1;2026/03/18 23:00:00;True;50;0.2;-0.1;0.5\n"
        "2;2026/03/18 23:00:00;True;100;0.3;-0.2;\n", encoding="utf-8",
    )

    result = import_jao_final(raw, tmp_path / "domain")

    period = result["periods"][0]
    assert period["reported_hubs"] == ["DE", "ALBE", "CH"]
    assert period["clearing_hubs"] == ["DE", "ALBE"]
    assert period["transparency_only_hubs"] == ["CH"]
    assert period["empty_hub_columns"] == []
    normalized = pd.read_csv(tmp_path / "domain" / "flow_based.csv")
    assert set(normalized.area) == {"DE", "ALBE"}
    assert len(normalized) == 4


def test_jao_expands_a_documented_hour_with_unchanged_constraints_and_vintage(tmp_path):
    raw = tmp_path / "final.csv"
    headers = "Id;DateTimeUtc;Presolved;Ram;Ptdf_DE;Ptdf_FR\n"
    template = "1;2026/03/18 23:{}:00;True;50;0.2;-0.1\n"
    raw.write_text(headers + template.format("00"), encoding="utf-8")
    capture = pd.Timestamp("2026-03-18T08:59:53Z")
    periods = pd.date_range("2026-03-18T23:00Z", periods=4, freq="15min")
    result = import_jao_final(raw, tmp_path / "hour", captured_at_utc=capture.isoformat(), hourly_capacity=True)
    domain = FlowBasedDomain.from_vintages((tmp_path / "hour" / "flow_based.csv").read_bytes(),
                                          periods, ["DE", "FR"], capture)

    assert result["source_periods"] == 1
    assert result["source_minutes"] == 60
    assert result["exported_periods"] == 4
    for period in periods:
        assert domain.available_at[period] == capture
        assert domain.at(period).ram_mw.to_dict() == {"1": 50}
        assert domain.at(period).ptdf.loc["1"].to_dict() == {"DE": 0.2, "FR": -0.1}
    raw.write_text(headers + template.format("15"), encoding="utf-8")
    with pytest.raises(ValueError, match="timestamps on the UTC hour"):
        import_jao_final(raw, tmp_path / "invalid", hourly_capacity=True)
