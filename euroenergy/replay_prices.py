"""Source-checked historical prices for scoring after the European market has cleared."""

import argparse
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.entsoe_import import RESOLUTION, _archive_csv
from euroenergy.italian_market import PRICE
from euroenergy.sources import PRICE_ZONES, _sha256


MONTH_SHA = "52a073fc8220a2ce0c544b5b79534b51419624d3e54d9266219a13aeca3d4b07"
DANISH_SHA = "175dce0da27f1e61275640d266f3677be499be542ca748f988be35920b901d14"
ENERGINET = "https://api.energidataservice.dk/dataset/DayAheadPrices"
DK_REQUEST = {"start": "2026-03-16T01:00", "end": "2026-03-30T02:00",
              "filter": '{"PriceArea":["DK1","DK2"]}', "limit": 3000}
START, END = pd.Timestamp("2026-03-16T00:00Z"), pd.Timestamp("2026-03-30T00:00Z")
TIMES = pd.date_range(START, END, freq="15min", inclusive="left")
VALUE = "Price[Currency/MWh]"
RIGHTS = "ENTSO-E 12.1.D. Review provider terms before redistribution."


def _select_zone(data, zone, times):
    code = BIDDING_ZONE_EIC[zone]
    check_zone_delivery_window(code, times[0], times[-1] + pd.Timedelta(minutes=15))
    sequence = "1" if zone in {"DE-LU", "AT"} else ""
    rows = data.loc[data.AreaCode.eq(code) & data.Sequence.fillna("").str.strip().eq(sequence)].copy()
    if (rows.empty or not rows.AreaTypeCode.eq("BZN").all() or not rows.ContractType.eq("Day-ahead").all()
            or not rows.Currency.eq("EUR").all() or rows.ResolutionCode.nunique() != 1
            or rows.InstanceCode.str.strip().eq("").any() or rows.InstanceCode.isna().any()
            or rows[["utc_start", "source_updated_at_utc", "ResolutionCode", "Currency", "AreaTypeCode",
                     "ContractType", VALUE]].isna().any().any()):
        raise ValueError(f"{zone} source, sequence, resolution, unit or update evidence is incomplete")
    minutes = RESOLUTION.get(rows.ResolutionCode.iat[0])
    if minutes not in (15, 30, 60):
        raise ValueError(f"Unknown price resolution for {zone}")
    rows = rows.set_index("utc_start", verify_integrity=True).sort_index()
    values = pd.to_numeric(rows[VALUE], errors="coerce").astype(float)
    if not values.index.equals(times[::minutes//15]) or not np.isfinite(values).all():
        raise ValueError(f"{zone} requires a complete native delivery clock and finite prices")
    result = pd.Series(np.repeat(values.to_numpy(), minutes//15), index=times)
    updates = rows.source_updated_at_utc
    native = pd.DataFrame({
        "utc_start": rows.index, "utc_end": rows.index + pd.Timedelta(minutes=minutes), "area": zone,
        "bidding_zone_eic": code, "native_minutes": minutes, "unit": "EUR/MWh", "value": values.to_numpy(),
        "source_updated_at_utc": updates.to_numpy(), "source_instance_id": rows.InstanceCode.to_numpy(),
        "sequence": sequence or "unnumbered", "source_sha256": MONTH_SHA,
    })
    return result, native, {
        "eic": code, "native_minutes": minutes, "native_intervals": len(values),
        "sequence": sequence or "unnumbered", "source_instances": int(rows.InstanceCode.nunique()),
        "earliest_update_utc": updates.min().isoformat(), "latest_update_utc": updates.max().isoformat(),
        "updates_after_delivery_start": int((updates > values.index).sum()),
    }


def _danish(raw, timeline):
    payload = json.loads(raw)
    if (payload["dataset"] != "DayAheadPrices" or payload["total"] != len(payload["records"])
            or payload["total"] != len(timeline)*2 or json.loads(payload["filters"]) != {"PriceArea": ["DK1", "DK2"]}):
        raise ValueError("Incomplete Danish price source")
    records = pd.DataFrame(payload["records"])
    times = pd.to_datetime(records.TimeUTC, utc=True)
    if not times.dt.tz_convert("Europe/Copenhagen").dt.tz_localize(None).equals(pd.to_datetime(records.TimeDK)):
        raise ValueError("Danish price UTC and local time disagree")
    prices = records.assign(utc=times).pivot(index="utc", columns="PriceArea", values="DayAheadPriceEUR")
    if (not prices.index.equals(timeline) or set(prices) != {"DK1", "DK2"}
            or not np.isfinite(prices.to_numpy(dtype=float)).all()):
        raise ValueError("Expected complete Danish prices for both bidding zones")
    return prices


def _check_danish(folder):
    receipt = json.loads((folder / "source-receipt.json").read_bytes())
    raw = (folder / "DayAheadPrices.json").read_bytes()
    expected_url = requests.Request("GET", ENERGINET, params=DK_REQUEST).prepare().url
    timestamp = pd.Timestamp(receipt["retrieved_utc"])
    if (receipt["parameters"] != DK_REQUEST or receipt["url"] != ENERGINET or receipt["status"] != 200
            or receipt["effective_url"] != expected_url or receipt["bytes"] != len(raw)
            or receipt["sha256"] != DANISH_SHA or hashlib.sha256(raw).hexdigest() != DANISH_SHA
            or timestamp.tzinfo is None or timestamp.utcoffset() != pd.Timedelta(0)):
        raise ValueError("Unverified Energinet March price archive")
    return _danish(raw, TIMES), {"source": ENERGINET, "sha256": DANISH_SHA,
                                 "receipt_sha256": _sha256(folder / "source-receipt.json"),
                                 "retrieved_utc": receipt["retrieved_utc"], "native_minutes": 15}


def acquire_danish(root):
    """Keep the original response and receipt together. Never replace an archived vintage."""
    folder = Path(root) / "raw/energinet/march-2026-prices"
    if folder.exists():
        return _check_danish(folder)[1]
    response = requests.get(ENERGINET, params=DK_REQUEST, timeout=(10, 60), allow_redirects=False)
    if response.status_code != 200:
        raise ValueError(f"Energinet DayAheadPrices returned HTTP {response.status_code}")
    raw = response.content
    digest = hashlib.sha256(raw).hexdigest()
    if digest != DANISH_SHA:
        raise ValueError(f"New DayAheadPrices vintage {digest} needs review before use")
    _danish(raw, TIMES)
    receipt = {
        "url": ENERGINET, "parameters": DK_REQUEST, "effective_url": response.url, "status": response.status_code,
        "retrieved_utc": datetime.now(timezone.utc).isoformat(), "last_modified": response.headers.get("Last-Modified"),
        "sha256": digest, "bytes": len(raw),
    }
    folder.mkdir(parents=True, exist_ok=False)
    with (folder / "DayAheadPrices.json").open("xb") as file:
        file.write(raw)
    with (folder / "source-receipt.json").open("x", encoding="utf-8") as file:
        json.dump(receipt, file, indent=2)
    return _check_danish(folder)[1]


def _overlap(zone, published, other):
    if (not published.index.equals(other.index) or not np.isfinite(other.to_numpy()).all()
            or not np.isfinite(published.to_numpy()).all()):
        raise ValueError(f"Missing comparison observations for {zone}")
    difference = (published - other).abs()
    if difference.max() >= 0.005:
        raise ValueError(f"{zone} sources disagree by at least half a cent per MWh")
    return {"quarters": len(published), "max_abs_difference_eur_per_mwh": float(difference.max()),
            "quarters_differing_above_1e_6": int(difference.gt(1e-6).sum())}


def historical_panel(root, previous, coverage, timeline):
    if not timeline.equals(TIMES):
        raise ValueError("This price panel covers 16–29 March 2026 UTC including calibration")
    path = Path(root) / "raw/entsoe" / PRICE
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MONTH_SHA:
        raise ValueError("Unrecognised ENTSO-E March price vintage")
    records = pd.read_csv(BytesIO(_archive_csv(path, raw)), sep="\t", dtype="string")
    records["utc_start"] = pd.to_datetime(records["DateTime(UTC)"], utc=True)
    records = records.loc[records.utc_start.between(START, END, inclusive="left")
                          & records.AreaTypeCode.eq("BZN") & records.ContractType.eq("Day-ahead")].copy()
    records["source_updated_at_utc"] = pd.to_datetime(records["UpdateTime(UTC)"], utc=True)
    dk, receipt = _check_danish(Path(root) / "raw/energinet/march-2026-prices")
    evidence = {
        "schema_version": 1, "source_id": "ENTSO-E 12.1.D r3.1", "source_sha256": MONTH_SHA,
        "start_utc": START.isoformat(), "end_exclusive_utc": END.isoformat(), "unit": "EUR/MWh",
        "role": "retrospective_validation_only", "basis": "Observed native prices, repeated within each source period",
        "first_publication_verified": False, "complete_revision_history": False, "reuse": RIGHTS,
        "energinet": receipt, "zones": {},
    }
    mapped = coverage.copy()
    requested = set()
    for i, row in mapped.iterrows():
        if row.market_status != "modelled":
            continue
        zones = ("DE-LU",) if row.country == "LU" else PRICE_ZONES.get(row.country, (row.country,))
        if row.model_market_area in zones:
            zones = (row.model_market_area,)
        included = [z for z in zones if z in BIDDING_ZONE_EIC and records.AreaCode.eq(BIDDING_ZONE_EIC[z]).any()]
        mapped.at[i, "price_series"] = "|".join(included)
        requested.update(included)
    prices, native = {}, []
    if not requested or set(previous) - requested:
        raise ValueError("The March validation panel would lose an existing price comparison")
    for zone in sorted(requested):
        observed, frame, metadata = _select_zone(records, zone, TIMES)
        if zone in previous:
            before, minutes, source = previous[zone]
            metadata["previous_source"] = "same_catalog" if source.startswith("ENTSO-E 12.1.D") else "Energy-Charts"
            metadata["previous_native_minutes"] = int(minutes)
            metadata["previous_overlap"] = _overlap(zone, observed, before)
            # Preserve the prior accepted values after corroboration. Correct the
            # cadence even when a provider repeats hourly prices every quarter.
            price = before
        else:
            price = observed
        if zone in dk:
            metadata["energinet_overlap"] = _overlap(zone, price, dk[zone])
            metadata["energinet_catalog_overlap"] = _overlap(zone, observed, dk[zone])
        evidence["zones"][zone] = metadata
        prices[zone] = price, metadata["native_minutes"], previous[zone][2] if zone in previous else RIGHTS
        native.append(frame)
    return prices, mapped, pd.concat(native, ignore_index=True), evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Acquire or verify the pinned March 2026 Energinet price archive")
    parser.add_argument("--root", type=Path, default=Path("data"))
    print(json.dumps(acquire_danish(parser.parse_args().root), indent=2))
