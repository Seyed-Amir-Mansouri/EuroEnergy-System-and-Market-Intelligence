"""Read directional ENTSO-E exchanges and retrieve day-ahead schedules."""

import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree

import numpy as np
import pandas as pd
import requests

from euroenergy.bidding_zones import BIDDING_ZONE_EIC, bidding_zone_eic
from euroenergy.swiss_schedule import compare_swiss_schedules


API_URL = "https://web-api.tp.entsoe.eu/api"
EIC = BIDDING_ZONE_EIC | {area: bidding_zone_eic(area) for area in ("IT-NORD", "IT-CSUD", "NO2_NSL")}
EIC["IT"] = "10YIT-GRTN-----B"  # Italy's legacy exchange domain used by the replay.
NEIGHBOURS = {"AT--CH": "AT", "CH--DE-LU": "DE-LU", "CH--FR": "FR", "CH--IT": "IT-NORD"}
STEP = pd.Timedelta(minutes=15)


def _exchange_periods(raw, origin, destination, document_type, *, contract_type="A01"):
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError:
        raise ValueError("The ENTSO-E response is not valid XML") from None
    if root.findtext("{*}type") != document_type:
        raise ValueError(f"Expected an ENTSO-E exchange document ({document_type})")
    out_domain, in_domain = EIC[origin], EIC[destination]
    for series in root.findall("{*}TimeSeries"):
        if (series.findtext("{*}out_Domain.mRID") != out_domain
                or series.findtext("{*}in_Domain.mRID") != in_domain):
            raise ValueError("An ENTSO-E schedule has unexpected bidding-zone codes")
        contract = series.findtext("{*}contract_MarketAgreement.type")
        if document_type == "A09":
            valid_contracts = (None, "A01") if contract_type == "A01" else (contract_type,)
            if contract not in valid_contracts:
                raise ValueError(f"Expected an ENTSO-E schedule contract ({contract_type})")
        if document_type == "A11" and series.findtext("{*}businessType") != "A66":
            raise ValueError("Expected an ENTSO-E physical flow (A66)")
        curve = series.findtext("{*}curveType")
        if curve not in ("A01", "A03") or series.findtext("{*}quantity_Measure_Unit.name") != "MAW":
            raise ValueError("Expected an ENTSO-E fixed or variable block schedule in MW")
        for period in series.findall("{*}Period"):
            start = pd.Timestamp(period.findtext("{*}timeInterval/{*}start")).tz_convert("UTC")
            end = pd.Timestamp(period.findtext("{*}timeInterval/{*}end")).tz_convert("UTC")
            step = pd.Timedelta(period.findtext("{*}resolution"))
            if (step not in (STEP, 2 * STEP, 4 * STEP) or start != start.floor("15min")
                    or end <= start or (end - start) % step):
                raise ValueError("Expected a quarter-hour-aligned ENTSO-E period at 15, 30 or 60 minutes")
            slots = (end - start) // step
            data = {}
            for point in period.findall("{*}Point"):
                position = int(point.findtext("{*}position")) - 1
                if not 0 <= position < slots or position in data:
                    raise ValueError("Invalid or duplicated point position in an ENTSO-E schedule")
                quantity = point.findtext("{*}quantity")
                if quantity not in (None, "") and not np.isfinite(float(quantity)):
                    raise ValueError("Expected a finite ENTSO-E schedule quantity")
                data[position] = float(quantity) if quantity not in (None, "") else np.nan
            native = pd.Series(data, dtype=float).sort_index().reindex(
                range(slots), method="ffill" if curve == "A03" else None,
            )
            yield start, end, step, native.to_numpy()


def _read_direction(raw, origin, destination, *, contract_type="A01"):
    periods = [
        pd.Series(np.repeat(native, step // STEP), index=pd.date_range(start, end, freq=STEP, inclusive="left"))
        for start, end, step, native in _exchange_periods(raw, origin, destination, "A09", contract_type=contract_type)
    ]
    if not periods:
        raise ValueError("The ENTSO-E response contains no scheduled exchange periods")
    return pd.concat(periods, verify_integrity=True).sort_index()


def _download_direction(path, origin, destination, start, end):
    token = os.environ.get("ENTSOE_API_KEY")
    if not token:
        raise ValueError("Set ENTSOE_API_KEY or populate the official-response cache")
    params = {
        "securityToken": token, "documentType": "A09", "contract_MarketAgreement.Type": "A01",
        "out_Domain": EIC[origin], "in_Domain": EIC[destination],
        "periodStart": start.strftime("%Y%m%d%H%M"), "periodEnd": end.strftime("%Y%m%d%H%M"),
    }
    try:
        response = requests.get(API_URL, params=params, timeout=(6, 20), allow_redirects=False)
    except requests.RequestException as error:
        raise ValueError(f"ENTSO-E connection failed for {origin} to {destination} ({type(error).__name__})") from None
    if response.status_code != 200:
        raise ValueError(f"ENTSO-E returned HTTP {response.status_code} for {origin} to {destination}")
    raw = response.content
    series = _read_direction(raw, origin, destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".xml.part", delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(raw)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return series, hashlib.sha256(raw).hexdigest()


def run_swiss_dayahead_audit(replay_dir, cache_dir, *, offline=False):
    replay_dir = Path(replay_dir)
    summary = json.loads((replay_dir / "summary.json").read_text(encoding="utf-8"))
    start = pd.Timestamp(summary["start"]).tz_convert("UTC")
    end = pd.Timestamp(summary["end_exclusive"]).tz_convert("UTC")
    timeline = pd.date_range(start, end, freq=STEP, inclusive="left")
    cache = Path(cache_dir) / f"{start:%Y%m%dT%H%MZ}_{end:%Y%m%dT%H%MZ}"
    provenance = {"entsoe_endpoint": API_URL, "document_type": "A09", "contract_type": "A01", "xml_sha256": {}}
    published = pd.DataFrame(index=timeline)
    for border, neighbour in NEIGHBOURS.items():
        directions = []
        for origin, destination in (("CH", neighbour), (neighbour, "CH")):
            path = cache / f"{origin}-to-{destination}.xml"
            if path.exists():
                raw = path.read_bytes()
                series, digest = _read_direction(raw, origin, destination), hashlib.sha256(raw).hexdigest()
            elif offline:
                raise ValueError(f"Missing cached ENTSO-E response: {path.name}")
            else:
                series, digest = _download_direction(path, origin, destination, start, end)
            directions.append(series.reindex(timeline))
            provenance["xml_sha256"][path.name] = digest
        published[border] = directions[0] - directions[1]
    return compare_swiss_schedules(published, replay_dir, "entsoe_dayahead", provenance)
