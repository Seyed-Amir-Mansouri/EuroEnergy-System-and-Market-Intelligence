"""Convert generation-unit master data and outage notices to auction capacity limits."""

import hashlib
import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from euroenergy.day_ahead import AVAILABLE, DELIVERY, PROVENANCE, UNIT_CAP, _utc
from euroenergy.entsoe_import import SOURCE_UPDATE, _archive_csv, _export_utc
from euroenergy.entsoe_outages import outage_unit_caps, reconstruct_outages
from euroenergy.entsoe_schedule import EIC
from euroenergy.forecast_benchmark import AS_OF
from euroenergy.replay import _quarter_hour
from euroenergy.sources import _sha256


FIELDS = {
    "GenerationUnitCode": "offer",
    "GenerationUnitStatus": "status",
    "GenerationUnitType": "production_type",
    "GenerationUnitInstalledCapacity[MW]": "installed_mw",
    "ValidityPeriodStart(UTC)": "valid_from_utc",
    "ValidityPeriodEnd(UTC)": "valid_to_utc",
    "UpdateTime(UTC)": SOURCE_UPDATE,
}


def _read_register(path, raw, area, snapshot):
    source = pd.read_csv(BytesIO(_archive_csv(path, raw)), sep="\t", encoding="utf-8-sig", dtype="string",
                         usecols=["AreaCode", "AreaTypeCode", *FIELDS])
    rows = source.loc[source.AreaCode.eq(EIC[area]) & source.AreaTypeCode.isin(("BZN", "BZN/CTA"))
                      & source.GenerationUnitCode.notna(), list(FIELDS)].rename(columns=FIELDS)
    if rows.empty:
        raise ValueError(f"No generation units in {path.name} match bidding zone {area}")
    for column in ("valid_from_utc", SOURCE_UPDATE):
        rows[column] = _export_utc(rows[column], f"{path.name} {column}")
    present_end = rows.valid_to_utc.notna()
    ends = _export_utc(rows.loc[present_end, "valid_to_utc"], f"{path.name} valid_to_utc")
    rows["valid_to_utc"] = ends.reindex(rows.index)
    rows["installed_mw"] = pd.to_numeric(rows.installed_mw).astype(float)
    if (not rows.status.isin(("Commissioned", "Decommissioned", "Cancelled")).all()
            or rows.production_type.isna().any() or rows.valid_to_utc.le(rows.valid_from_utc).any()
            or not np.isfinite(rows.installed_mw).all() or rows.installed_mw.lt(0).any()):
        raise ValueError(f"Invalid generation-unit master data in {path.name}")
    if snapshot is not None and rows[SOURCE_UPDATE].gt(snapshot).any():
        raise ValueError("A register row was updated after the declared snapshot time")
    rows[AVAILABLE] = rows[SOURCE_UPDATE] if snapshot is None else snapshot
    return rows.drop_duplicates()


def _select_register(rows, auctions, cutoff):
    known = rows.loc[rows[AVAILABLE].le(cutoff) & rows.valid_from_utc.le(auctions[DELIVERY].max())
                     & (rows.valid_to_utc.isna() | rows.valid_to_utc.gt(auctions[DELIVERY].min()))]
    selected = auctions.merge(known, how="cross")
    selected = selected.loc[selected.valid_from_utc.le(selected[DELIVERY])
                            & (selected.valid_to_utc.isna() | selected.valid_to_utc.gt(selected[DELIVERY]))]
    keys = [DELIVERY, "offer"]
    latest = selected.groupby(keys)[SOURCE_UPDATE].transform("max")
    selected = selected.loc[selected[SOURCE_UPDATE].eq(latest)]
    if selected.duplicated(keys).any():
        raise ValueError("Conflicting generation-unit records at the latest eligible register update")
    if selected.empty:
        raise ValueError("No generation-unit capacity records are valid on delivery and available at the cutoff")
    return selected


def run_unit_availability(archive_root, register, output, first, end, as_of, *, area, registry_snapshot_utc=None,
                          verified_registry_update_times=False, revision_months=()):
    """Write capacity limits based on exact generation-unit identifiers and eligible records."""
    first, end = map(_quarter_hour, (first, end))
    cutoff = _utc(pd.Series([as_of], dtype="string"), "Forecast cutoff").iat[0]
    if not cutoff < first < end or area not in EIC:
        raise ValueError("Supply a supported bidding zone and a cutoff before a nonempty delivery window")
    if verified_registry_update_times == (registry_snapshot_utc is not None):
        raise ValueError("Provide either verified register update times or a documented register snapshot")
    snapshot = None
    if registry_snapshot_utc is not None:
        snapshot = _utc(pd.Series([registry_snapshot_utc], dtype="string"), "Register snapshot").iat[0]
    if snapshot is not None and snapshot > cutoff:
        raise ValueError("The register snapshot was unavailable at the forecast cutoff")

    archive_root, register, output = map(Path, (archive_root, register, output))
    raw = register.read_bytes()
    register_hash = hashlib.sha256(raw).hexdigest()
    auctions = pd.DataFrame({DELIVERY: pd.date_range(first, end, freq="15min", inclusive="left"), AS_OF: cutoff})
    units = _select_register(_read_register(register, raw, area, snapshot), auctions, cutoff)
    _, snapshots, outage_inputs = reconstruct_outages(archive_root, auctions, area, revision_months=revision_months)
    notice_caps = outage_unit_caps(auctions, snapshots).rename(columns={
        "asset_code": "offer", "available_capacity_mw": "reported_outage_cap_mw",
    })
    matched = units.merge(notice_caps, on=[AS_OF, DELIVERY, "offer"], how="outer", indicator=True,
                          validate="one_to_one")
    unmatched = matched.loc[matched._merge.eq("right_only"), [AS_OF, DELIVERY, "offer", "reported_outage_cap_mw"]]
    known = matched.loc[matched._merge.ne("right_only")].copy()
    operating_capacity = known.installed_mw.where(known.status.eq("Commissioned"), 0.0)
    known[UNIT_CAP] = np.minimum(operating_capacity, known.reported_outage_cap_mw.fillna(np.inf))

    revision = hashlib.sha256(json.dumps([register_hash, *[item["sha256"] for item in outage_inputs], area,
                                          first.isoformat(), end.isoformat(), cutoff.isoformat()]).encode()).hexdigest()
    known = known.rename(columns={AVAILABLE: "register_available_at_utc"}).assign(
        area=area, available_at_utc=cutoff, published_at_utc=cutoff, revision_id=revision,
        native_minutes=15, source_ref="ENTSO-E generation unit register and outage notice reconstruction",
    )
    columns = [DELIVERY, AVAILABLE, "offer", "area", UNIT_CAP, *PROVENANCE, "installed_mw", "status",
               "production_type", "reported_outage_cap_mw", SOURCE_UPDATE, "register_available_at_utc",
               "valid_from_utc", "valid_to_utc"]
    result = {
        "area": area, "as_of_utc": cutoff.isoformat(), "start_utc": first.isoformat(), "end_utc": end.isoformat(),
        "register": {"path": str(register), "sha256": register_hash,
                     "availability_evidence": "verified row updates" if snapshot is None else snapshot.isoformat()},
        "outage_inputs": outage_inputs, "registered_units": int(known.offer.nunique()),
        "unit_intervals": len(known), "matched_outage_unit_intervals": int(known.reported_outage_cap_mw.notna().sum()),
        "unmatched_outage_unit_intervals": len(unmatched), "unmatched_outage_units": int(unmatched.offer.nunique()),
        "known_capacity_loss_mwh": float((operating_capacity - known[UNIT_CAP]).sum() * 0.25),
    }
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        temp = Path(temp)
        frames = {"unit_availability.csv": known[columns].sort_values([DELIVERY, "offer"]),
                  "unmatched_unit_notices.csv": unmatched.sort_values([DELIVERY, "offer"]),
                  "selected_outage_notices.csv": snapshots}
        for name, frame in frames.items():
            frame.to_csv(temp / name, index=False)
        result["output_sha256"] = {name: _sha256(temp / name) for name in frames}
        name = "unit_availability.json"
        (temp / name).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        for item in (*frames, name):
            (temp / item).replace(output / item)
    return result
