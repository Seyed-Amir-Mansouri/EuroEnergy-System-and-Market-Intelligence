"""Source repair for Denmark's truncated November archive, shared by every frozen case."""

import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.entsoe_schedule import API_URL
from euroenergy.history import OFFER_PRICES, _series_frame
from euroenergy.independent_panel import _block
from euroenergy.settlement_replay import _danish_production
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import _queries, read_registry


ORIGINAL = "05c59265ba92344353781c657c0b512e78892b4837fd3cb4ea8917981fa9ab61"
LOADS = {
    "DK1": "87d8907c1a69dde981f90dfeb4c91e7f3e03e182ba70ba50b9c7b7c968add548",
    "DK2": "10d5de8f20602acfaab1f00d2ed4b8b5fb257eb3042eb09e2b0fdd02f287db31",
}
SETTLEMENTS = {
    "ProductionConsumptionSettlement-week-limit500": "86edc4eabe21635a77e6dcdf8eddd8e1946f9f6be13a3e9c484e9515a46fb13d",
    "ProductionConsumptionSettlement-calibration-limit500": "42b2476afb5e99d9cd67044bc746c5dce18a92939d33999c4a8deba5b50f8435",
}
LABEL = "ENTSO-E A65 load, Energinet hourly wind and solar, available Energy-Charts calibration peaks"
TIMES = pd.date_range("2026-11-02T00:00Z", periods=1344, freq="15min")


def _load(raw, zone, hours):
    root = ElementTree.fromstring(raw)
    series = root.findall("{*}TimeSeries")
    if (root.findtext("{*}type") != "A65" or root.findtext("{*}process.processType") != "A16"
            or len(series) != 1):
        raise ValueError("Expected one Danish actual load series")
    ts = series[0]
    if (ts.findtext("{*}businessType") != "A04" or ts.findtext("{*}inBiddingZone_Domain.mRID") is not None
            or ts.findtext("{*}outBiddingZone_Domain.mRID") != BIDDING_ZONE_EIC[zone]
            or ts.findtext("{*}quantity_Measure_Unit.name") != "MAW"):
        raise ValueError("Invalid load area, direction, business or unit")
    blocks = [_block(period, ts.findtext("{*}curveType"), "quantity", minutes=60)
              for period in ts.findall("{*}Period")]
    load = pd.concat(blocks, verify_integrity=True).sort_index()
    if not load.index.equals(hours):
        raise ValueError("Expected all native Danish hours")
    return load


def november_denmark(root, archive, timeline):
    if not timeline.equals(TIMES):
        raise ValueError("Danish replacement sources apply only to the November study")
    root = Path(root)
    base = Path(archive) / "public_power/DK.json"
    if _sha256(base) != ORIGINAL:
        raise ValueError("Denmark source differs from the original truncated archive")
    payload = json.loads(base.read_bytes())
    columns = {r["name"]: r["data"] for r in payload["production_types"] if r["name"] in {*OFFER_PRICES, "Load"}}
    frame, minutes = _series_frame(payload, columns, timeline)
    if minutes != 15 or not frame.dropna().index.equals(timeline[:224]) or frame.iloc[224:].notna().any().any():
        raise ValueError("Unexpected Danish availability before the source repair")
    folder = root / "raw/nordic-independent/november"
    spec, registry = read_registry(root / "local/independent-2026/november/DK.json")
    path = folder / "dk-entsoe/source-receipt.json"
    receipt = json.loads(path.read_bytes())
    if receipt["registry_sha256"] != registry or receipt["source"] != API_URL:
        raise ValueError("Unexpected Danish load archive")
    hours = timeline[::4]
    national = pd.Series(0.0, index=hours)
    for zone, digest in LOADS.items():
        name = f"A65-{zone}"
        raw = (path.parent / f"{name}.xml").read_bytes()
        meta = receipt["files"][name]
        if (hashlib.sha256(raw).hexdigest() != digest or meta["sha256"] != digest or meta["http_status"] != 200
                or meta["request"] != dict(_queries(spec))[name] or "issue" in meta):
            raise ValueError("Changed load document or request")
        national += _load(raw, zone, hours)
    load = national.reindex(timeline.floor("h")).set_axis(timeline)
    delta = (frame.Load - load).dropna().abs()
    if len(delta) != 224 or delta.max() > 0.050001:
        raise ValueError("National Danish load disagrees beyond Energy-Charts rounding")
    frame["Load"] = load
    production, hashes = _danish_production(folder / "energinet", timeline)
    if hashes != SETTLEMENTS:
        raise ValueError("Danish generation capture changed")
    overlap = {}
    for fuel, field in (("Wind offshore", "windOffshore"), ("Wind onshore", "wind"), ("Solar", "solar")):
        actual = sum(p[field] for p in production.values())
        differences = (actual - frame[fuel]).resample("h").mean().dropna()
        if len(differences) != 56 or not np.isfinite(actual).all():
            raise ValueError("Incomplete Danish renewable evidence")
        overlap[fuel] = float(differences.abs().mean())
        frame[fuel] = actual
    # Thermal offers still use the observed peak within the calibration week.
    # Leave all missing fuel-level generation observations missing for scoring.
    return frame, {
        "source": LABEL, "window": "november", "original_sha256": ORIGINAL, "original_quarters": 224,
        "missing_source_quarters": 1120, "missing_from_utc": timeline[224].isoformat(),
        "load_sha256": LOADS, "load_receipt_sha256": _sha256(path), "production_sha256": hashes,
        "native_hours": len(hours), "native_minutes": 60, "load_overlap_max_abs_mw": float(delta.max()),
        "hourly_renewable_overlap_mae_mw": overlap, "dispatchable_calibration_quarters": 224,
        "limitation": "Hourly renewable proxy. Fuel-specific production unavailable during evaluation.",
    }
