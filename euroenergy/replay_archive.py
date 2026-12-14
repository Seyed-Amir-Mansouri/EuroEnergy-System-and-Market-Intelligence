"""Inventory and verify the actual input bytes before a historical reconstruction."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import re

import numpy as np
import pandas as pd

from euroenergy.sources import _sha256, _valid_grid_file, market_folder, replay_downloads


DATASETS = {
    "public_power": ("country_demand_and_generation", "MW"),
    "price": ("bidding_zone_day_ahead_price", "EUR/MWh"),
    "cbet": ("reported_net_commercial_import", "GW"),
    "grid": ("network_snapshot", None),
    "gb/demand": ("national_demand", "MW"),
    "gb/generation": ("generation_by_fuel", "MW"),
}


def _energy_charts(payload, kind, expected):
    ticks = payload.get("unix_seconds") or []
    if not ticks:
        return {"native_minutes": None, "missing_timestamp_quarters": len(expected), "observed_points": 0}
    times = pd.to_datetime(ticks, unit="s", utc=True)
    if len(times) < 2 or not times.is_monotonic_increasing or times.has_duplicates or times.hasnans:
        raise ValueError("Invalid or repeated Energy-Charts timestamp")
    gaps = times.to_series().diff().dropna().dt.total_seconds()
    seconds = gaps.mode().min()
    if seconds not in (60, 300, 900, 1800, 3600) or gaps.mod(seconds).ne(0).any():
        raise ValueError("Unexpected or inconsistent Energy-Charts cadence")
    times_in_window = (times >= expected[0]) & (times < expected[-1] + pd.Timedelta(minutes=15))
    times = times[times_in_window]
    step = pd.Timedelta(seconds=seconds)
    if not times.equals(times.floor(step)):
        raise ValueError("Off-grid Energy-Charts timestamps")
    required = pd.date_range(expected[0], expected[-1] + pd.Timedelta(minutes=15), freq=step, inclusive="left")
    if kind == "price":
        series = [{"name": "price", "data": payload.get("price")}]
    else:
        series = payload["countries" if kind == "cbet" else "production_types"]
    names = [entry["name"] for entry in series]
    if not series or len(names) != len(set(names)):
        raise ValueError("Missing or repeated Energy-Charts measurement names")
    null_counts = {}
    for entry in series:
        values = np.asarray(entry["data"], dtype=float)
        if values.shape != (len(ticks),) or np.isinf(values).any():
            raise ValueError("Misaligned or infinite Energy-Charts values")
        missing = int(np.isnan(values[times_in_window]).sum())
        if missing:
            null_counts[entry["name"]] = missing
    missing_slots = required.difference(times)
    return {
        "native_minutes": int(seconds/60), "observed_points": len(times),
        "missing_timestamp_quarters": float(len(missing_slots)*seconds/900),
        "missing_native_starts": [s.isoformat() for s in missing_slots],
        "series_with_null_values": null_counts, "series": names,
    }


def _british(payload, kind, expected):
    if kind == "gb/demand":
        rows = pd.DataFrame(payload["result"]["records"])
        local = pd.to_datetime(rows.SETTLEMENT_DATE).dt.tz_localize("Europe/London")
        stamps = local.dt.tz_convert("UTC") + pd.to_timedelta((rows.SETTLEMENT_PERIOD-1)*30, unit="min")
        if (stamps.duplicated().any() or not np.isfinite(rows.ND).all()
                or not stamps.dt.tz_convert("Europe/London").dt.date.equals(local.dt.date)):
            raise ValueError("Invalid national demand settlement periods")
        revisions = 0
        metadata = {}
    else:
        rows = pd.DataFrame(payload)
        stamps = pd.to_datetime(rows.startTime, format="ISO8601", utc=True)
        published = pd.to_datetime(rows.publishTime, format="ISO8601", utc=True)
        if (rows.duplicated(["fuelType", "startTime", "publishTime"]).any() or published.isna().any()
                or not np.isfinite(rows.generation).all()):
            raise ValueError("Conflicting Elexon publication vintages or invalid generation")
        revisions = int(rows.duplicated(["fuelType", "startTime"]).sum())
        metadata = {"publication_min_utc": published.min().isoformat(), "publication_max_utc": published.max().isoformat(),
                    "selection": "Latest archived publication per settlement interval and fuel"}
    if stamps.isna().any() or not stamps.eq(stamps.dt.floor("30min")).all():
        raise ValueError("Expected half-hourly GB delivery timestamps")
    missing = expected[::2].difference(pd.DatetimeIndex(stamps))
    return {"native_minutes": 30, "missing_timestamp_quarters": len(missing)*2,
            "missing_native_starts": [s.isoformat() for s in missing],
            "additional_version_rows": revisions, **metadata}


def _check_file(item, record, key, expected):
    path = item.path
    kind = key.split("/")[0]
    if kind == "gb":
        kind = key.removesuffix(".json")
    label, unit = DATASETS[kind]
    base = {"source_id": key, "dataset": label, "url": item.url, "parameters": item.parameters,
            "unit": unit, "status": record["status"], "geography": "Europe" if kind == "grid" else
            ("GB" if kind.startswith("gb/") else path.stem)}
    if record["url"] != item.url or record.get("parameters") != item.parameters:
        raise ValueError(f"{key} request does not match the source, geography or interval")
    if record["status"] == "unavailable":
        if path.exists() or kind == "grid":
            raise ValueError(f"Unexpected file or missing network input for {key}")
        detail = record.get("detail", "")
        code = re.search(r"(?:^|too many )(\d{3})\b", detail)
        base["issue"] = ("HTTP " + code[1] if code else "timeout" if "timed out" in detail.lower()
                         else "request failed, see local receipt")
        return base
    if (record["status"] != "available" or not path.is_file() or _sha256(path) != record["sha256"]
            or not _valid_grid_file(item, path)):
        raise ValueError(f"Changed, missing or unverified archive file {key}")
    local = pd.Timestamp(record["local_file_time_utc"])
    if local.tzinfo is None or local.utcoffset() != pd.Timedelta(0):
        raise ValueError(f"Undated local file for {key}")
    base.update(sha256=record["sha256"], local_file_time_utc=local.isoformat())
    if kind == "grid":
        return dict(base, reuse="ODbL-1.0", vintage="PyPSA-Eur OSM v0.6", publisher_md5=item.md5)
    payload = json.loads(path.read_bytes())
    if kind.startswith("gb/"):
        return dict(base, reuse="review_provider_terms", **_british(payload, kind, expected))
    if kind == "price":
        unit = "".join(str(payload.get("unit", "")).split()).replace("€", "EUR")
        base.update(unit=unit or None, accepted_currency=unit == "EUR/MWh")
    elif "unit" in payload and payload["unit"] != unit:
        raise ValueError(f"Unexpected {key} measurement unit")
    notice = payload.get("license_info") or ""
    if "private and internal use only" in notice.lower():
        reuse = "private_and_internal_only"
    elif "CC BY 4.0" in notice:
        reuse = "CC-BY-4.0"
    else:
        reuse = "review_provider_terms"
    return dict(base, reuse=reuse, notice_sha256=hashlib.sha256(notice.encode()).hexdigest() if notice else None,
                **_energy_charts(payload, kind, expected))


def verify_replay_sources(root, start, end, *, separate_prices=False):
    """Match archive files to their expected requests rather than trusting receipt paths."""
    archive = market_folder(root, start, end)
    manifest = archive / "sources.json"
    contents = manifest.read_bytes()
    items = replay_downloads(root, start, end)
    if separate_prices:
        items = [item for item in items if item.path.parent.name != "price"]
    requests = {f"{i.path.parent.name}/{i.path.name}": i for i in items}
    records = {}
    for entry in json.loads(contents):
        parts = entry["path"].replace("\\", "/").split("/")
        key = "/".join(parts[-2:])
        if key in records or key not in requests or (not key.startswith("grid/") and parts[-3:-2] != [archive.name]):
            raise ValueError(f"Duplicate or unexpected replay source {key}")
        records[key] = entry
    if set(records) != set(requests):
        raise ValueError("Missing replay source receipts")
    for group in ("price", "public_power", "cbet", "gb"):
        for path in (archive / group).glob("*.json"):
            if f"{group}/{path.name}" not in records:
                raise ValueError(f"Unexpected untracked input in {group}")
    expected = pd.date_range(start, end, freq="15min", inclusive="left")
    files = [_check_file(item, records[k], k, expected) for k, item in sorted(requests.items())]
    prices = [row for row in files if row["dataset"] == DATASETS["price"][0] and row["status"] == "available"]
    return {
        "schema_version": 1, "start_utc": expected[0].isoformat(), "end_exclusive_utc": pd.Timestamp(end).isoformat(),
        "manifest_sha256": hashlib.sha256(contents).hexdigest(),
        "use": "Historical reconstruction only. Local file times do not establish original availability.",
        "publication_and_revisions": "Unverified except where a source publication field is separately recorded.",
        "status_counts": dict(Counter(row["status"] for row in files)),
        "price_reuse_counts": dict(Counter(row["reuse"] for row in prices)), "sources": files,
    }
