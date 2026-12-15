"""Reproduce the DE-LU development weather and outage inputs without opening price data."""

import json
from pathlib import Path, PureWindowsPath

import pandas as pd

from euroenergy.day_ahead import DELIVERY
from euroenergy.entsoe_outages import ARCHIVE_ITEM, reconstruct_outages
from euroenergy.entsoe_schedule import EIC
from euroenergy.forecast_benchmark import AS_OF
from euroenergy.gfs_archive import BERLIN, POINTS, _weather_day
from euroenergy.source_contract import digest, source
from euroenergy.sources import _sha256


DAYS = pd.date_range("2026-01-01", "2026-04-13", tz=BERLIN)
FEATURES = ["gfs_temperature_c", "gfs_wind_speed_cubed", "gfs_shortwave_w_per_m2"]
NOAA = "NOAA GFS archive. Local evidence only. Redistribution rights not assessed."
ENTSOE = "ENTSO-E Transparency Platform file library terms. Check reuse rights by product."


def development_clock():
    batches = []
    for day, stop in zip(DAYS, DAYS[1:]):
        cutoff = (day.tz_localize(None) - pd.Timedelta(hours=13)).tz_localize(BERLIN).tz_convert("UTC")
        delivery = pd.date_range(day, stop, freq="15min", inclusive="left").tz_convert("UTC")
        batches.append(pd.DataFrame({AS_OF: cutoff, DELIVERY: delivery}))
    return pd.concat(batches, ignore_index=True)


def check_features(stored, rebuilt):
    if (stored.duplicated([DELIVERY, "feature"]).any() or set(stored.feature) != set(FEATURES)
            or len(stored) != len(rebuilt) * len(FEATURES)):
        raise ValueError("Missing or repeated weather feature")
    expected = rebuilt.melt(id_vars=[key for key in rebuilt if key not in FEATURES],
                            value_vars=FEATURES, var_name="feature")
    keys = [DELIVERY, "feature"]
    for column in (DELIVERY, "published_at_utc", "available_at_utc"):
        stored[column] = pd.to_datetime(stored[column], format="ISO8601", utc=True)
    try:
        pd.testing.assert_frame_equal(
            expected.set_index(keys).sort_index(), stored.set_index(keys).sort_index(),
            check_dtype=False, check_like=True, rtol=0, atol=1e-10,
        )
    except AssertionError as error:
        raise ValueError("GFS features or legacy availability labels changed") from error


def weather(raw, archive, clock):
    import rasterio

    stored = pd.read_csv(archive / "features.csv")
    frames, records, objects = [], [], {}
    for cutoff, delivery in clock.groupby(AS_OF, sort=True)[DELIVERY]:
        receipts = []
        frame = _weather_day(delivery.min(), raw, rasterio, offline=True, receipts=receipts)
        if not pd.DatetimeIndex(frame[DELIVERY]).equals(pd.DatetimeIndex(delivery)):
            raise ValueError("Unexpected GFS delivery window")
        frames.append(frame)
        run = cutoff.normalize()
        key = digest(receipts)
        objects[key] = receipts
        for field in FEATURES:
            records.append(source(
                field, "NOAA-GFS-00Z-1p00", "development", ["DE-LU"], key, NOAA,
                native_minutes=180, sample_points_lon_lat=POINTS, run_utc=run.isoformat(),
                cutoff_utc=cutoff.isoformat(), availability_basis="http_last_modified",
                available_at_utc=frame.available_at_utc.max().isoformat(),
                delivery_start_utc=delivery.min().isoformat(),
                delivery_end_exclusive_utc=(delivery.max() + pd.Timedelta(minutes=15)).isoformat(),
                revision=frame.revision_id.iloc[0], covered_quarters=len(delivery),
            ))
    check_features(stored, pd.concat(frames, ignore_index=True))
    count = sum(map(len, objects.values()))
    return records, objects, {"runs": len(objects), "lead_objects": count, "verified_grib_slices": 4 * count,
                              "features": len(stored), "archive_sha256": _sha256(archive / "features.csv"),
                              "availability": "Last-Modified proxy. Original publication unknown."}


def check_snapshots(stored, snapshots):
    keys = [AS_OF, "instance_code", "segment_start_utc"]
    if snapshots.duplicated(keys).any() or snapshots.published_at_utc.gt(snapshots[AS_OF]).any():
        raise ValueError("Duplicate or late generation notice")
    for column in (key for key in stored if key.endswith("_utc")):
        stored[column] = pd.to_datetime(stored[column], format="ISO8601", utc=True)
    try:
        pd.testing.assert_frame_equal(
            stored.set_index(keys).sort_index(), snapshots.set_index(keys).sort_index(),
            check_dtype=False, check_like=True, rtol=0, atol=1e-10,
        )
    except AssertionError as error:
        raise ValueError("Outage version, segment or capacity disagrees with the archive") from error


def outages(raw, archive, clock):
    expected = json.loads((archive / "development_metrics.json").read_bytes())["generation_outages"]
    _, snapshots, inputs = reconstruct_outages(raw, clock, "DE-LU")
    files = {Path(item["path"]).name: item["sha256"] for item in inputs}
    if files != {PureWindowsPath(item["path"]).name: item["sha256"] for item in expected["inputs"]}:
        raise ValueError("Changed outage source files")
    path = archive / "generation_outage_snapshots.csv"
    check_snapshots(pd.read_csv(path, dtype={"instance_code": "string"}), snapshots)
    records = []
    for row in snapshots.sort_values([AS_OF, "instance_code", "segment_start_utc"]).itertuples(index=False):
        start = max(row.delivery_from_utc, row.segment_start_utc)
        stop = min(row.delivery_to_utc, row.segment_end_utc)
        records.append(source(
            "outage_available_capacity", ARCHIVE_ITEM, "development", ["DE-LU"], files[row.source_file], ENTSOE,
            native_minutes=None, cutoff_utc=row.as_of_utc.isoformat(), availability_basis="version_publication",
            version_published_utc=row.published_at_utc.isoformat(), available_at_utc=None,
            instance_code=row.instance_code, asset_code=row.asset_code, eic=[EIC["DE-LU"]], revision=int(row.version),
            delivery_start_utc=start.isoformat(), delivery_end_exclusive_utc=stop.isoformat(),
            segment_start_utc=row.segment_start_utc.isoformat(), segment_end_utc=row.segment_end_utc.isoformat(),
            available_capacity_mw=float(row.available_capacity_mw),
        ))
    limits = snapshots.groupby(["instance_code", "version"]).size()
    return records, {"archive_sha256": _sha256(path), "monthly_archives": len(files), "segments": len(records),
                     "units": int(snapshots.asset_code.nunique()), "distinct_visible_versions": len(limits),
                     "instances_with_multiple_visible_versions": int((limits.groupby(level=0).size() > 1).sum()),
                     "cutoffs_with_active_segments": int(snapshots[AS_OF].nunique())}
