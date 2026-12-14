"""Normalize ENTSO-E File Library price and day-ahead load exports."""

import hashlib
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import bidding_zone_eic, check_zone_delivery_window
from euroenergy.day_ahead import AVAILABILITY_BASIS, AVAILABLE, DELIVERY, PROVENANCE, _utc
from euroenergy.forecast_benchmark import ACTUAL
from euroenergy.sources import _sha256


DATA_ITEMS = {
    "prices": ("EnergyPrices_12.1.D_r3.1", "Price[Currency/MWh]", ACTUAL),
    "load": ("DayAheadTotalLoadForecast_6.1.B_r3", "TotalLoad[MW]", "demand_mw"),
    "load-history": ("DayAheadTotalLoadForecast_6.1.B_ValueHistory_r3", "TotalLoad[MW]", "demand_mw"),
}
SOURCE_UPDATE = "source_updated_at_utc"
SOURCE_EVOLUTION = "source_evolution_at_utc"
RESOLUTION = {"PT15M": 15, "PT30M": 30, "PT60M": 60}


def _export_utc(values, label):
    values = values.str.strip()
    iso = values.str.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?(Z|\+00:00)?").fillna(False)
    day_first = values.str.fullmatch(r"\d{1,2}/\d{1,2}/\d{4} \d{2}:\d{2}(:\d{2})?").fillna(False)
    if not (iso | day_first).all():
        raise ValueError(f"{label} requires an ISO or day/month/year UTC timestamp")
    parsed = pd.to_datetime(values.loc[iso], format="ISO8601", utc=True)
    slash_values = values.loc[day_first]
    slash_values = slash_values.where(slash_values.str.count(":").eq(2), slash_values + ":00")
    slash_dates = pd.to_datetime(slash_values, format="%d/%m/%Y %H:%M:%S", utc=True)
    return pd.concat([parsed, slash_dates]).reindex(values.index)


def _archive_csv(path, raw):
    if path.suffix.lower() != ".zip":
        return raw
    expected = f"{path.stem}.csv"
    try:
        with ZipFile(BytesIO(raw)) as archive:
            if archive.namelist() != [expected]:
                raise ValueError(f"{path.name} must contain exactly {expected}")
            return archive.read(expected)
    except BadZipFile as error:
        raise ValueError(f"Invalid ENTSO-E ZIP file {path.name}") from error


def _normalize_file(path, raw, kind, area_code, *, delivery_end=None, price_sequence=None,
                    allow_coarser_prices=False):
    item, native_value, value = DATA_ITEMS[kind]
    required = ["DateTime(UTC)", "UpdateTime(UTC)", "AreaCode", "AreaTypeCode", "ResolutionCode", native_value]
    price_metadata = {"InstanceCode": "source_instance_code", "Sequence": "source_sequence"}
    if kind == "prices":
        required += ["ContractType", "Currency"]
    if kind == "load-history":
        required.append("EvolutionDateTime(UTC)")
    optional = price_metadata if kind == "prices" else {}
    source = pd.read_csv(
        BytesIO(_archive_csv(path, raw)), sep="\t", encoding="utf-8-sig", dtype="string",
        usecols=lambda column: column in required or column in optional,
    )
    missing = set(required) - set(source)
    if missing:
        raise ValueError(f"{path.name} requires {item} columns: {', '.join(sorted(missing))}")
    is_bidding_zone = source.AreaTypeCode.str.contains(r"(?:^|/)BZN(?:/|$)", na=False)
    rows = source.loc[source.AreaCode.eq(area_code) & is_bidding_zone]
    if kind == "prices":
        rows = rows.loc[rows.ContractType.eq("Day-ahead")]
        if price_sequence is not None:
            if "Sequence" not in rows:
                raise ValueError(f"{path.name} has no auction Sequence column")
            sequence = rows.Sequence.str.strip().fillna("")
            rows = rows.loc[sequence.eq("" if price_sequence == "unnumbered" else str(price_sequence))]
        if not rows.Currency.eq("EUR").fillna(False).all():
            raise ValueError(f"{path.name} contains day-ahead prices outside EUR")
    rows = rows.rename(columns={native_value: value, **optional})
    rows[DELIVERY] = _export_utc(rows["DateTime(UTC)"], f"{path.name} DateTime(UTC)")
    if delivery_end is not None:
        rows = rows.loc[rows[DELIVERY].lt(delivery_end)].copy()
    extra_times = []
    if kind == "load-history":
        evolution = rows["EvolutionDateTime(UTC)"].str.strip()
        rows = rows.loc[evolution.fillna("").ne("")].copy()
        rows[SOURCE_EVOLUTION] = _export_utc(evolution.loc[rows.index], f"{path.name} EvolutionDateTime(UTC)")
        extra_times.append(SOURCE_EVOLUTION)
    rows[SOURCE_UPDATE] = _export_utc(rows["UpdateTime(UTC)"], f"{path.name} UpdateTime(UTC)")
    minutes = rows.ResolutionCode.map(RESOLUTION)
    if minutes.isna().any():
        raise ValueError(f"{path.name} requires PT15M, PT30M or PT60M resolution")
    if kind == "prices" and not allow_coarser_prices and not minutes.eq(15).all():
        raise ValueError(f"{path.name} requires native PT15M day-ahead prices")
    delivery = rows[DELIVERY].dt
    if (delivery.minute.mod(minutes).ne(0) | delivery.second.ne(0)).any():
        raise ValueError(f"{path.name} contains a delivery time off its native interval boundary")
    rows[value] = pd.to_numeric(rows[value], errors="coerce").astype(float)
    if not np.isfinite(rows[value]).all() or (kind != "prices" and rows[value].lt(0).any()):
        raise ValueError(f"{path.name} contains an invalid {native_value} value")
    counts = minutes.astype(int) // 15
    rows["native_minutes"] = minutes.astype(int)
    rows["source_ref"] = f"ENTSO-E/{item}/{path.name}"
    rows = rows.loc[rows.index.repeat(counts)].copy()
    rows[DELIVERY] += pd.to_timedelta(15 * rows.groupby(level=0).cumcount(), unit="min")
    return rows[[DELIVERY, SOURCE_UPDATE, *extra_times, "native_minutes", "source_ref", value,
                 *[column for column in optional.values() if column in rows]]]


def import_entsoe_exports(paths, output, *, kind, area, area_code=None, verified_update_times=False,
                        snapshot_utc=None, price_sequence=None, allow_coarser_prices=False):
    """Keep row updates and use only explicitly supported evidence of availability."""
    if kind not in {"prices", "load"}:
        raise ValueError("The verified importer accepts prices or load exports")
    if price_sequence is not None and (
        kind != "prices" or (price_sequence != "unnumbered" and not isinstance(price_sequence, int))
        or (isinstance(price_sequence, int) and price_sequence < 1)
    ):
        raise ValueError("For prices, select a positive auction sequence or the unnumbered series")
    if allow_coarser_prices and kind != "prices":
        raise ValueError("A coarser price resolution applies only to price exports")
    if verified_update_times == (snapshot_utc is not None):
        raise ValueError("Choose either verified update times or one documented snapshot timestamp")
    area_code = bidding_zone_eic(area, area_code)
    snapshot = None
    if snapshot_utc is not None:
        snapshot = _utc(pd.Series([snapshot_utc], dtype="string"), "Snapshot time").iat[0]
    sources = sorted({Path(path).resolve() for path in paths})
    output = Path(output).resolve()
    if not sources or output in sources:
        raise ValueError("Supply original files and a separate output path")
    inputs, tables = [], []
    for path in sources:
        raw = path.read_bytes()
        table = _normalize_file(path, raw, kind, area_code, price_sequence=price_sequence,
                                allow_coarser_prices=allow_coarser_prices)
        inputs.append({"path": str(path), "sha256": hashlib.sha256(raw).hexdigest(),
                       "matched_quarters_with_revisions": len(table)})
        if not table.empty:
            tables.append(table)
    if not tables:
        raise ValueError(f"No {kind} rows match bidding zone {area} ({area_code})")
    rows = pd.concat(tables, ignore_index=True)
    first = rows[DELIVERY].min()
    stop = rows[DELIVERY].max() + pd.Timedelta(minutes=15)
    check_zone_delivery_window(area_code, first, stop)
    if "source_sequence" in rows and rows.source_sequence.str.strip().fillna("").nunique() > 1:
        raise ValueError("Select an explicit auction sequence when the export contains multiple sequences")
    if snapshot is not None and rows[SOURCE_UPDATE].gt(snapshot).any():
        raise ValueError("A source update is later than the declared snapshot time")
    if snapshot is not None:
        latest = rows.groupby(DELIVERY)[SOURCE_UPDATE].transform("max")
        rows = rows.loc[rows[SOURCE_UPDATE].eq(latest)].copy()
    basis = "verified_update_times" if snapshot is None else "documented_snapshot"
    rows["published_at_utc"] = rows[SOURCE_UPDATE] if snapshot is None else pd.NaT
    rows[AVAILABLE] = rows[SOURCE_UPDATE] if snapshot is None else snapshot
    rows[AVAILABILITY_BASIS] = basis
    rows["revision_id"] = rows[SOURCE_UPDATE].map(pd.Timestamp.isoformat)
    rows["area"] = area
    _, _, value = DATA_ITEMS[kind]
    keys = [DELIVERY, AVAILABLE]
    rows = rows.drop_duplicates([*keys, SOURCE_UPDATE, "native_minutes", value])
    if rows.duplicated(keys).any():
        raise ValueError("Conflicting ENTSO-E values, source updates or resolutions share an available interval")
    price_metadata = [column for column in ("source_instance_code", "source_sequence") if column in rows]
    columns = ["area", DELIVERY, AVAILABLE, value, *PROVENANCE, SOURCE_UPDATE, AVAILABILITY_BASIS, *price_metadata]
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        temporary = Path(temp) / output.name
        rows.sort_values(keys).to_csv(temporary, columns=columns, index=False)
        checksum = _sha256(temporary)
        temporary.replace(output)
    return {
        "kind": kind, "area": area, "area_code": area_code,
        "price_sequence": price_sequence,
        "native_resolutions_minutes": sorted(rows.native_minutes.unique().tolist()),
        "availability_basis": basis,
        "snapshot_utc": snapshot_utc,
        "output": str(output), "output_sha256": checksum, "intervals": int(rows[DELIVERY].nunique()),
        "revision_rows": len(rows), "delivery_start_utc": first.isoformat(),
        "delivery_end_utc": stop.isoformat(), "inputs": inputs,
    }
