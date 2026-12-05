"""Normalize dated ENTSO-E A44 quarter-hour price captures."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy.day_ahead import AVAILABLE, DELIVERY, _utc
from euroenergy.entsoe_schedule import EIC, STEP
from euroenergy.forecast_benchmark import ACTUAL
from euroenergy.replay import _quarter_hour
from euroenergy.sources import _sha256


START = "delivery_start_utc"
END = "delivery_end_utc"
COLUMNS = ["file", START, END, AVAILABLE, "sha256", "source_ref"]


def _price_period(period, curve):
    if period.findtext("{*}resolution") != "PT15M":
        raise ValueError("A44 captures require native quarter-hour prices")
    start = _quarter_hour(period.findtext("{*}timeInterval/{*}start"))
    end = _quarter_hour(period.findtext("{*}timeInterval/{*}end"))
    if end <= start:
        raise ValueError("An A44 price period must be nonempty")
    index = pd.date_range(start, end, freq=STEP, inclusive="left", name=DELIVERY)
    points = {}
    for point in period.findall("{*}Point"):
        position = int(point.findtext("{*}position") or "0") - 1
        price = float(point.findtext("{*}price.amount") or "nan")
        if not 0 <= position < len(index) or position in points or not np.isfinite(price):
            raise ValueError("An A44 price point has an invalid or duplicated position or a nonfinite price")
        points[position] = price
    prices = pd.Series(points, dtype=float).sort_index().reindex(
        range(len(index)), method="ffill" if curve == "A03" else None,
    )
    if prices.isna().any():
        raise ValueError("An A44 price period starts late or has missing fixed-block prices")
    return pd.Series(prices.to_numpy(), index=index, name=ACTUAL)


def _read_snapshot(raw, code, sequence, delivery, capture):
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError:
        raise ValueError("The ENTSO-E price capture is not valid XML") from None
    if root.findtext("{*}type") != "A44":
        raise ValueError("Expected an ENTSO-E A44 price document")
    created = _utc(pd.Series([root.findtext("{*}createdDateTime")], dtype="string"), "Document creation time").iat[0]
    if created > capture:
        raise ValueError("A44 document creation is later than the declared capture")
    segments = []
    for series in root.findall("{*}TimeSeries"):
        if (series.findtext("{*}classificationSequence_AttributeInstanceComponent.position") != str(sequence)
                or series.findtext("{*}in_Domain.mRID") != code or series.findtext("{*}out_Domain.mRID") != code):
            continue
        required = {"auction.type": "A01", "businessType": "A62", "contract_MarketAgreement.type": "A01",
                    "currency_Unit.name": "EUR", "price_Measure_Unit.name": "MWH"}
        curve = series.findtext("{*}curveType")
        if curve not in {"A01", "A03"} or any(series.findtext(f"{{*}}{field}") != value for field, value in required.items()):
            raise ValueError("Expected day-ahead A44 prices in EUR/MWh with fixed or variable blocks")
        for period in series.findall("{*}Period"):
            segments.append(_price_period(period, curve))
    if not segments:
        raise ValueError("The A44 capture does not contain the requested area and price sequence")
    prices = pd.concat(segments, verify_integrity=True).sort_index()
    if not prices.index.equals(delivery):
        raise ValueError("The A44 delivery horizon differs from the declared snapshot window")
    return prices, created


def import_price_snapshots(manifest, output, start, end, *, area, sequence, area_code=None):
    """Use a verified capture time as a conservative availability timestamp."""
    known_code = EIC.get(area)
    if known_code and area_code not in (None, known_code):
        raise ValueError(f"The ENTSO-E area code for {area} is {known_code}")
    code = area_code or known_code
    if not code or not isinstance(sequence, int) or sequence < 1:
        raise ValueError("Supply the bidding-zone code and a positive, explicitly identified price sequence")
    start, end = map(_quarter_hour, (start, end))
    if start >= end:
        raise ValueError("Choose a nonempty permitted delivery window")
    manifest, output = Path(manifest).resolve(), Path(output).resolve()
    entries = pd.read_csv(manifest, dtype="string")
    missing = set(COLUMNS) - set(entries)
    if missing or entries.empty or entries[COLUMNS].isna().any().any():
        raise ValueError("A nonempty snapshot manifest requires " + ", ".join(COLUMNS))
    for label in (START, END, AVAILABLE):
        entries[label] = _utc(entries[label], label)
    permitted = entries[START].ge(start) & entries[END].le(end) & entries[START].lt(entries[END])
    aligned = entries[START].eq(entries[START].dt.floor("15min")) & entries[END].eq(entries[END].dt.floor("15min"))
    if not (permitted & aligned).all():
        raise ValueError("A snapshot manifest entry falls outside the permitted delivery window or is off the quarter hour")
    sources = [(manifest.parent / name).resolve() for name in entries["file"]]
    if output in {manifest, *sources} or not entries.sha256.str.fullmatch(r"[a-fA-F0-9]{64}").all():
        raise ValueError("Supply SHA-256 checksums and a separate output path")

    frames = []
    for row, path in zip(entries.itertuples(index=False), sources, strict=True):
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != row.sha256.lower():
            raise ValueError(f"{path.name}: price capture checksum mismatch")
        try:
            window = pd.date_range(row.delivery_start_utc, row.delivery_end_utc, freq=STEP, inclusive="left")
            prices, created = _read_snapshot(raw, code, sequence, window, row.available_at_utc)
        except ValueError as error:
            raise ValueError(f"{path.name}: {error}") from error
        frames.append(prices.reset_index().assign(
            area=area, available_at_utc=row.available_at_utc, source_ref=row.source_ref,
            revision_id=digest, native_minutes=15, source_document_created_at_utc=created, source_sequence=sequence,
        ))
    rows = pd.concat(frames, ignore_index=True)
    keys = [DELIVERY, AVAILABLE]
    if rows.duplicated(keys).any():
        raise ValueError("Two captures share the same delivery and availability timestamp")
    columns = ["area", DELIVERY, AVAILABLE, ACTUAL, "source_ref", "revision_id", "native_minutes",
               "source_document_created_at_utc", "source_sequence"]
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        temporary = Path(temp) / output.name
        rows.sort_values(keys).to_csv(temporary, columns=columns, index=False)
        checksum = _sha256(temporary)
        temporary.replace(output)
    return {"area": area, "area_code": code, "price_sequence": sequence, "availability_basis": "documented_capture",
            "captures": len(entries), "intervals": int(rows[DELIVERY].nunique()), "revision_rows": len(rows),
            "delivery_start_utc": rows[DELIVERY].min().isoformat(),
            "delivery_end_utc": (rows[DELIVERY].max() + STEP).isoformat(),
            "manifest_sha256": _sha256(manifest), "output": str(output), "output_sha256": checksum}
