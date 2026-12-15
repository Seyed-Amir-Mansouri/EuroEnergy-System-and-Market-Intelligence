"""Reconstruct active ENTSO-E generation outage notices at forecast cutoffs."""

import hashlib
from io import BytesIO

import numpy as np
import pandas as pd

from euroenergy.day_ahead import DELIVERY
from euroenergy.entsoe_import import _archive_csv
from euroenergy.entsoe_schedule import EIC
from euroenergy.forecast_benchmark import AS_OF


ARCHIVE_ITEM = "UnavailabilityOfProductionAndGenerationUnits_15.1.A_B_C_D_r3.1"
NOTICE = ["instance_code", "version"]
FIELDS = {
    "InstanceCode": "instance_code",
    "Version": "version",
    "AssetCode": "asset_code",
    "ProductionType": "production_type",
    "Type": "outage_type",
    "Status": "status",
    "StartOutage(UTC)": "outage_start_utc",
    "EndOutage(UTC)": "outage_end_utc",
    "StartTimeSeries(UTC)": "segment_start_utc",
    "EndTimeSeries(UTC)": "segment_end_utc",
    "VersionPublicationTimestamp(UTC)": "published_at_utc",
    "AvailableCapacity[MW]": "available_capacity_mw",
}
FEATURES = ("generation_units_with_outage_notice", "generation_units_reported_at_zero_capacity")
QUARTER = pd.Timedelta(minutes=15)


def _read_month(path, raw, area, *, include_flags=False):
    selector = ("AreaCode", "AreaTypeCode", "AssetType")
    fields = [*FIELDS, "OldVersion"] if include_flags else list(FIELDS)
    source = pd.read_csv(BytesIO(_archive_csv(path, raw)), sep="\t", encoding="utf-8-sig", dtype="string",
                         usecols=[*selector, *fields])
    area_types = ("BZN", "BZN/CTA") if area in ("FR", "CH") else ("BZN",)
    selected = source.AreaCode.eq(EIC[area]) & source.AreaTypeCode.isin(area_types) & source.AssetType.eq("GENERATION")
    if source.loc[selected, "AreaTypeCode"].nunique() > 1:
        raise ValueError(f"Mixed generation outage area types for {area} in {path.name}")
    rows = source.loc[selected, fields]
    if include_flags:
        rows = rows.assign(area_type=source.loc[selected, "AreaTypeCode"])
    return _normalize_month(rows, path)


def _normalize_month(rows, path):
    rows = rows.rename(columns=FIELDS)
    for column in (name for name in FIELDS.values() if name.endswith("_utc")):
        rows[column] = pd.to_datetime(rows[column], format="ISO8601", utc=True)
    rows["version"] = pd.to_numeric(rows.version)
    rows["available_capacity_mw"] = pd.to_numeric(rows.available_capacity_mw).astype(float)
    if (rows.isna().any().any() or rows.version.lt(1).any() or rows.version.mod(1).ne(0).any()
            or not rows.status.isin(("Active", "Cancelled", "Withdrawn")).all()
            or not np.isfinite(rows.available_capacity_mw).all() or rows.available_capacity_mw.lt(0).any()
            or rows.segment_start_utc.ge(rows.segment_end_utc).any()
            or rows.outage_start_utc.ge(rows.outage_end_utc).any()):
        raise ValueError(f"Invalid generation outage notice data in {path.name}")
    return rows.assign(source_file=path.name)


def _notice_snapshots(auctions, segments):
    metadata = [*NOTICE, "asset_code", "production_type", "outage_type", "status", "published_at_utc",
                "outage_start_utc", "outage_end_utc"]
    notices = segments[metadata].drop_duplicates()
    if notices.duplicated(NOTICE).any():
        raise ValueError("An outage notice version has conflicting publication times, status or asset metadata")
    notices = notices.sort_values("version")
    active_segments = segments.loc[segments.status.eq("Active")]
    snapshots = []
    for cutoff, delivery in auctions.groupby(AS_OF, sort=True)[DELIVERY]:
        first, end = delivery.min(), delivery.max() + QUARTER
        latest = notices.loc[notices.published_at_utc.le(cutoff)].drop_duplicates("instance_code", keep="last")
        selected = latest.loc[latest.status.eq("Active") & latest.outage_start_utc.lt(end)
                              & latest.outage_end_utc.gt(first), NOTICE]
        visible = active_segments.loc[active_segments.segment_start_utc.lt(end)
                                      & active_segments.segment_end_utc.gt(first)].merge(selected, on=NOTICE)
        if (visible.segment_start_utc.lt(visible.outage_start_utc)
                | visible.segment_end_utc.gt(visible.outage_end_utc)).any():
            raise ValueError(f"An eligible outage profile falls outside its declared outage window at {cutoff}")
        snapshots.append(visible.assign(**{AS_OF: cutoff}, delivery_from_utc=first, delivery_to_utc=end))
    return pd.concat(snapshots, ignore_index=True)


def outage_unit_caps(auctions, snapshots):
    """Return the lowest active notice limit for each unit and delivery interval."""
    within_day = snapshots[[AS_OF, "asset_code", "segment_start_utc", "segment_end_utc", "available_capacity_mw"]]
    periods = auctions.merge(within_day, on=AS_OF, how="inner")
    overlapping = periods.loc[periods.segment_start_utc.lt(periods[DELIVERY] + QUARTER)
                              & periods.segment_end_utc.gt(periods[DELIVERY])]
    return overlapping.groupby([AS_OF, DELIVERY, "asset_code"], as_index=False).available_capacity_mw.min()


def _outage_features(auctions, snapshots):
    unit_caps = outage_unit_caps(auctions, snapshots)
    unit_caps["zero"] = unit_caps.available_capacity_mw.eq(0)
    counts = unit_caps.groupby([AS_OF, DELIVERY]).agg(**{
        FEATURES[0]: ("asset_code", "size"),
        FEATURES[1]: ("zero", "sum"),
    })
    return auctions.join(counts, on=[AS_OF, DELIVERY]).fillna({name: 0 for name in FEATURES}).astype(
        {name: int for name in FEATURES},
    )


def reconstruct_outages(archive_root, auctions, area, *, revision_months=()):
    """Include supplied neighbouring archives when versions move across delivery months."""
    first_month = auctions[DELIVERY].min().floor("d").replace(day=1)
    months = pd.date_range(first_month, auctions[DELIVERY].max(), freq="MS")
    if len(revision_months):
        extra = pd.DatetimeIndex(revision_months)
        if (extra.hasnans or str(extra.tz) != "UTC" or not extra.is_month_start.all()
                or not extra.equals(extra.normalize())):
            raise ValueError("Revision archives require explicit UTC month starts")
        months = months.union(extra.unique()).sort_values()
    tables, inputs = [], []
    for month in months:
        path = archive_root / "generation-outages" / f"{month:%Y_%m}_{ARCHIVE_ITEM}.zip"
        raw = path.read_bytes()
        tables.append(_read_month(path, raw, area))
        inputs.append({"path": str(path), "sha256": hashlib.sha256(raw).hexdigest()})
    segments = pd.concat(tables, ignore_index=True).drop_duplicates(list(FIELDS.values()))
    if segments.empty:
        raise ValueError(f"No archived generation outage notices for {area}")
    snapshots = _notice_snapshots(auctions, segments)
    return _outage_features(auctions, snapshots), snapshots, inputs
