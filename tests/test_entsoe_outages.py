from zipfile import ZipFile

import pandas as pd

from euroenergy.day_ahead import DELIVERY
from euroenergy.entsoe_outages import ARCHIVE_ITEM, FEATURES, reconstruct_outages
from euroenergy.entsoe_units import run_unit_availability
from euroenergy.forecast_benchmark import AS_OF


def test_outage_features_apply_only_the_latest_notice_available_at_each_cutoff(tmp_path):
    area = "10Y1001A1001A82H"
    columns = ["AreaCode", "AreaTypeCode", "AssetType", "InstanceCode", "Version", "AssetCode", "ProductionType",
               "Type", "Status", "StartOutage(UTC)", "EndOutage(UTC)", "StartTimeSeries(UTC)", "EndTimeSeries(UTC)",
               "VersionPublicationTimestamp(UTC)", "AvailableCapacity[MW]"]
    notices = [
        ("a", 1, "unit-a", "Active", "2026-03-18 00:00", "2026-03-20 00:00", "2026-03-17 09:00", 0),
        ("a", 2, "unit-a", "Cancelled", "2026-03-18 00:00", "2026-03-20 00:00", "2026-03-17 10:30", 0),
        ("b", 1, "unit-b", "Active", "2026-03-18 00:00", "2026-03-20 00:00", "2026-03-17 09:00", 10),
        ("b", 2, "unit-b", "Active", "2026-03-19 00:15", "2026-03-19 00:30", "2026-03-18 10:00", 5),
        ("c", 1, "unit-b", "Active", "2026-03-18 00:10", "2026-03-18 00:15", "2026-03-17 09:00", 0),
        ("d", 1, "unit-d", "Active", "2026-03-18 00:00", "2026-03-20 00:00", "2026-03-18 16:00", 0),
    ]
    rows = [(area, "BZN", "GENERATION", notice, version, unit, "Fossil Gas", "Planned", status,
             start, end, start, end, published, capacity)
            for notice, version, unit, status, start, end, published, capacity in notices]
    folder = tmp_path / "generation-outages"
    folder.mkdir()
    name = f"2026_03_{ARCHIVE_ITEM}"
    with ZipFile(folder / f"{name}.zip", "w") as archive:
        archive.writestr(f"{name}.csv", pd.DataFrame(rows, columns=columns).to_csv(sep="\t", index=False))
    auctions = pd.DataFrame({
        DELIVERY: pd.date_range("2026-03-18T00:00Z", periods=2, freq="15min").append(
            pd.date_range("2026-03-19T00:00Z", periods=3, freq="15min"),
        ),
        AS_OF: pd.to_datetime(["2026-03-17T10:00Z"] * 2 + ["2026-03-18T10:00Z"] * 3, utc=True),
    })

    features, snapshots, sources = reconstruct_outages(tmp_path, auctions, "DE-LU")

    assert features[list(FEATURES)].values.tolist() == [[2, 2], [2, 1], [0, 0], [1, 0], [0, 0]]
    assert snapshots.loc[snapshots[AS_OF].eq(auctions[AS_OF].iat[-1]), "version"].tolist() == [2]
    assert snapshots.published_at_utc.le(snapshots[AS_OF]).all()
    assert len(sources) == 1 and len(sources[0]["sha256"]) == 64

    register = tmp_path / "ProductionAndGenerationUnits_r3.1.csv"
    pd.DataFrame([
        [area, "BZN", "unit-b", "Commissioned", "Fossil Gas", 30, "01/01/2026 00:00", "", "16/03/2026 09:00"],
        [area, "BZN", "unit-b", "Commissioned", "Fossil Gas", 100, "01/01/2026 00:00", "", "17/03/2026 10:30"],
    ], columns=["AreaCode", "AreaTypeCode", "GenerationUnitCode", "GenerationUnitStatus", "GenerationUnitType",
                "GenerationUnitInstalledCapacity[MW]", "ValidityPeriodStart(UTC)", "ValidityPeriodEnd(UTC)",
                "UpdateTime(UTC)"]).to_csv(register, sep="\t", index=False)
    output = tmp_path / "caps"
    result = run_unit_availability(tmp_path, register, output, "2026-03-18T00:00Z", "2026-03-18T00:30Z",
                                   "2026-03-17T10:00Z", area="DE-LU", verified_registry_update_times=True)
    caps = pd.read_csv(output / "unit_availability.csv")
    assert caps.installed_mw.tolist() == [30, 30]
    assert caps.unit_capacity_mw.tolist() == [0, 10]
    assert result["known_capacity_loss_mwh"] == 12.5
    assert result["unmatched_outage_unit_intervals"] == 2
    assert pd.read_csv(output / "unmatched_unit_notices.csv").offer.tolist() == ["unit-a", "unit-a"]

    # A revision already published at the cutoff moves the original limit to April.
    moved = [(area, "BZN", "GENERATION", "b", 3, "unit-b", "Fossil Gas", "Planned", "Active",
              "2026-04-04 00:00", "2026-04-05 00:00", "2026-04-04 00:00", "2026-04-05 00:00",
              "2026-03-17 09:59", 10)]
    april = f"2026_04_{ARCHIVE_ITEM}"
    with ZipFile(folder / f"{april}.zip", "w") as archive:
        archive.writestr(f"{april}.csv", pd.DataFrame(moved, columns=columns).to_csv(sep="\t", index=False))
    revised = run_unit_availability(
        tmp_path, register, tmp_path / "revised", "2026-03-18T00:00Z", "2026-03-18T00:30Z",
        "2026-03-17T10:00Z", area="DE-LU", verified_registry_update_times=True,
        revision_months=[pd.Timestamp("2026-04-01T00:00Z")],
    )
    updated = pd.read_csv(tmp_path / "revised/unit_availability.csv")
    assert updated.unit_capacity_mw.tolist() == [0, 30]
    assert len(revised["outage_inputs"]) == 2 and revised["known_capacity_loss_mwh"] == 7.5
    assert updated.revision_id.iloc[0] != caps.revision_id.iloc[0]
