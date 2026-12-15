"""Reconstruct the native national observations and check their use on the replay clock."""

from collections import Counter
import json

import numpy as np
import pandas as pd

from euroenergy.british_settlement import demand_series, generation_versions
from euroenergy.entsoe_evidence import STEP, _values_digest
from euroenergy.history import _series_frame
from euroenergy.national_contract import EXCLUDED_DERIVED, identity
from euroenergy.national_periods import clock
from euroenergy.source_contract import digest, source
from euroenergy.sources import _sha256


def missing(native, absent):
    """Distinguish a missing native timestamp from a present row with an empty value."""
    if not native.index.equals(absent.index) or (absent & native.notna()).any():
        raise ValueError("Invalid absent timestamp mask")
    gaps = []
    step = native.index[1]-native.index[0]
    for t in native.index[native.isna()]:
        reason = "absent_timestamp" if absent.at[t] else "null_value"
        if gaps and gaps[-1]["end_exclusive"] == t.isoformat() and gaps[-1]["reason"] == reason:
            gaps[-1]["end_exclusive"] = (t+step).isoformat()
        else:
            gaps.append({"start": t.isoformat(), "end_exclusive": (t+step).isoformat(), "reason": reason})
    return gaps


def observation(window, manifest, file, name, values, absent, **extra):
    metadata = identity(window, file["source_id"], name)
    field = metadata.pop("field")
    full, minutes = clock(window), file["native_minutes"]
    if (file["status"] != "available" or file["geography"] != metadata["areas"][0]
            or file["parameters"] != metadata["parameters"] or file["url"] != metadata["provider"]
            or file["unit"] != metadata["native_unit"] or minutes not in (15, 30, 60)
            or not values.index.equals(full[::minutes//15]) or not np.isfinite(values.dropna()).all()
            or field == "country_storage_withdrawal" and values.gt(0.).any()
            or field == "country_load" and values.lt(0.).any()
            or field == "country_generation" and name != "PS" and values.lt(0.).any()):
        raise ValueError(f"Unexpected country, native clock, unit or value in {file['source_id']} {name}")
    gaps = missing(values, absent)
    observed = int(values.count())
    counts = {"absent_timestamp": int(absent.sum()), "null_value": int(values.isna().sum()-absent.sum())}
    return source(
        field, metadata.pop("dataset"), metadata.pop("usage"), metadata.pop("areas"), file["sha256"], file["reuse"],
        **metadata, national_period=window, series_id=name, source_id=file["source_id"],
        receipt_sha256=manifest, notice_sha256=file.get("notice_sha256"),
        availability_basis="local_file_only", available_at_utc=None, local_file_time_utc=file["local_file_time_utc"],
        delivery_start_utc=full[0].isoformat(), delivery_end_exclusive_utc=(full[-1]+STEP).isoformat(),
        native_minutes=minutes, native_intervals=observed, covered_quarters=observed*(minutes//15),
        missing=gaps, missing_native=counts, coverage="empty" if not observed else "partial" if gaps else "complete",
        normalized_values_sha256=_values_digest(values.dropna()*metadata["multiplier"]), **extra,
    )


def energy_charts(window, manifest, file, raw):
    endpoint = file["source_id"].split("/")[0]
    full, minutes = clock(window), file["native_minutes"]
    index = pd.to_datetime(raw["unix_seconds"], unit="s", utc=True)
    if endpoint == "price":
        columns = {"price": raw["price"]}
    else:
        series = raw["countries" if endpoint == "cbet" else "production_types"]
        columns = {s["name"]: s["data"] for s in series}
        if len(columns) != len(series):
            raise ValueError("Repeated Energy-Charts measurement")
    if list(columns) != file["series"] or minutes not in (15, 30, 60):
        raise ValueError("Different native panel")
    labels = sorted(set(columns) & EXCLUDED_DERIVED) if endpoint == "public_power" else []
    values = {k: v for k, v in columns.items() if k not in labels}
    times = full[::minutes//15]
    absent = pd.Series(~times.isin(index), index=times)
    if [t.isoformat() for t in times[absent]] != file["missing_native_starts"]:
        raise ValueError("Missing native starts do not match the archive")
    native = pd.DataFrame(values, index=index, dtype=float).reindex(times)
    # Independent repetition tests the operational parser against the exact UTC grid.
    quarters, cadence = _series_frame(raw, values, full)
    if (cadence != minutes or not np.array_equal(quarters.to_numpy(),
            np.repeat(native.to_numpy(), minutes//15, axis=0), equal_nan=True)):
        raise ValueError("Imported series extrapolated beyond a source interval")
    rows = []
    for name in native:
        row = observation(window, manifest, file, name, native[name], absent)
        if file["series_with_null_values"].get(name, 0) != row["missing_native"]["null_value"]:
            raise ValueError("Missing native values do not match the archive")
        rows.append(row)
    return rows, quarters, labels


def britain(window, manifest, file, raw):
    native = clock(window)[::2]
    absent = pd.Series(False, index=native)
    if file["source_id"] == "gb/demand.json":
        values = demand_series(raw["result"]["records"]).reindex(native)
        absent = values.isna()
        if [t.isoformat() for t in native[absent]] != file.get("missing_native_starts", []):
            raise ValueError("Different NESO demand coverage")
        rows = [observation(window, manifest, file, "ND", values, absent)]
        block = values.to_frame("Load")
    else:
        records = generation_versions(raw)
        focused = records.loc[records.startTime.isin(native)].sort_values("publishTime")
        rows, series = [], {}
        for label, fuel in focused.groupby("fuelType", sort=True):
            versions = fuel.drop_duplicates(["startTime"], keep="last").set_index("startTime").reindex(native)
            if versions.generation.isna().any():
                raise ValueError(f"Missing Elexon delivery for {label}")
            series[label] = versions.generation
            rows.append(observation(
                window, manifest, file, label, versions.generation, absent,
                selection="latest_archived_issue", additional_versions=len(fuel)-len(versions),
                selected_publications_sha256=digest([v.isoformat() for v in versions.publishTime]),
                publication_min_utc=versions.publishTime.min().isoformat(),
                publication_max_utc=versions.publishTime.max().isoformat(),
            ))
        block = pd.DataFrame(series)
    return rows, block.reindex(clock(window).floor("30min")).set_axis(clock(window)), []


def read(folder, window, audit):
    rows, values, excluded = [], {}, Counter()
    for file in audit["sources"]:
        name = file["source_id"]
        if file["status"] != "available" or name.startswith("grid/"):
            continue
        path = folder / name
        raw = json.loads(path.read_bytes())
        if _sha256(path) != file["sha256"]:
            raise ValueError(f"Changed archive during review of {name}")
        loader = britain if name.startswith("gb/") else energy_charts
        batch, frame, labels = loader(window, audit["manifest_sha256"], file, raw)
        rows.extend(batch)
        values[name] = frame
        excluded.update(labels)
    return rows, values, dict(excluded)
