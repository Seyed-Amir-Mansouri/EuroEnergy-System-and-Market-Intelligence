"""Archive and reconcile observed Trading Hub Europe gas-day index values."""

import hashlib
import json
import math
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from euroenergy.day_ahead import AVAILABLE, _utc
from euroenergy.sources import _sha256, read_verified_snapshot, snapshot_source


URL = "https://api.tradinghub.eu/api/dataexport/xmlexport/PricesEnergyImbalance"
GERMAN_TIME = ZoneInfo("Europe/Berlin")
REPORT_TYPE = "PricesEnergyImbalance"
INDEX = "the_vtp_daily_average"


def _gas_boundary(day):
    return datetime.combine(day, time(6), GERMAN_TIME).astimezone(timezone.utc)


def _bounds(start, end):
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if first > last:
        raise ValueError("Choose an inclusive gas-day range with start on or before end")
    return first, last


def _parse_report(content):
    root = ElementTree.fromstring(content)
    if root.tag != REPORT_TYPE:
        raise ValueError("Expected the Trading Hub Europe final imbalance XML report")
    rows = {}
    for row in root.findall(REPORT_TYPE):
        day = date.fromisoformat(row.findtext("Gasday") or "")
        if row.findtext("Unit") != "EUR/MWh":
            raise ValueError(f"{day}: expected an EUR/MWh gas-day index")
        raw = row.findtext("VTPDailyAveragePrice")
        value = float(raw) if raw not in (None, "") else None
        if value is not None and not math.isfinite(value):
            raise ValueError(f"{day}: nonfinite THE index value")
        if day in rows:
            raise ValueError(f"{day}: duplicate gas day in the THE report")
        rows[day] = value
    return rows


def archive_the_gas_prices(root, start, end):
    """Fetch one closed daily-history range and cache the original response."""
    first, last = _bounds(start, end)
    now = datetime.now(timezone.utc)
    berlin = now.astimezone(GERMAN_TIME)
    current_gas_day = (berlin - timedelta(hours=6)).date()
    if last >= current_gas_day - timedelta(days=1):
        raise ValueError("Use closed gas days for the final-history cache")
    folder = Path(root) / f"{first}_{last}"
    manifest = folder / "manifest.json"
    if manifest.is_file():
        return manifest
    try:
        with requests.get(URL, params={"startDate": first.isoformat(), "endDate": last.isoformat()},
                          headers={"User-Agent": "EuroEnergy/0.1", "Accept": "application/xml"},
                          timeout=(10, 65)) as response:
            response.raise_for_status()
            body = response.content
            observed = datetime.now(timezone.utc)
            digest = hashlib.sha256(body).hexdigest()
            entry = {
                "file": f"final-imbalance-{digest}.xml",
                "snapshot_date": observed.astimezone(GERMAN_TIME).date().isoformat(),
                AVAILABLE: observed.isoformat(), "sha256": digest,
                "source_ref": response.url, "http_etag": response.headers.get("ETag"),
                "http_last_modified": response.headers.get("Last-Modified"),
            }
    except requests.RequestException as error:
        raise ValueError(f"Unable to archive THE {first} through {last}: {error}") from None
    try:
        records = _parse_report(body)
    except ElementTree.ParseError as error:
        raise ValueError(f"Invalid XML in the THE response: {error}") from None
    if any(not first <= day <= last for day in records):
        raise ValueError("The THE response includes unrequested gas days")
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder) as temp:
        temporary = Path(temp)
        (temporary / entry["file"]).write_bytes(body)
        (temporary / "manifest.json").write_text(json.dumps({"captures": [entry]}, indent=2) + "\n", encoding="utf-8")
        (temporary / entry["file"]).replace(folder / entry["file"])
        (temporary / "manifest.json").replace(manifest)
    return manifest


def import_the_gas_prices(manifest, output, start, end, *, as_of=None):
    """Keep capture availability, calendar coverage and native gas-day boundaries explicit."""
    first, last = _bounds(start, end)
    manifest, output = Path(manifest).resolve(), Path(output).resolve()
    config = manifest.read_bytes()
    spec = json.loads(config)
    if not isinstance(spec, dict) or not isinstance(spec.get("captures"), list) or not spec["captures"]:
        raise ValueError("Supply a manifest with a nonempty captures list")
    sources = [snapshot_source(manifest, entry, "Europe/Berlin") for entry in spec["captures"]]
    if {output / "gas_index.csv", output / "summary.json"} & {manifest, *[Path(entry["path"]) for entry in sources]}:
        raise ValueError("Use output paths separate from the capture inputs")
    cutoff = _utc(pd.Series([as_of], dtype="string"), "THE gas index cutoff").iat[0] if as_of is not None else None
    rows, seen, excluded = [], set(), []
    for source in sources:
        available = pd.Timestamp(source[AVAILABLE])
        if cutoff is not None and available > cutoff:
            excluded.append(source["path"])
            continue
        body = read_verified_snapshot(source)
        try:
            indexed = _parse_report(body)
        except ElementTree.ParseError as error:
            raise ValueError(f"Invalid XML in {source['path']}: {error}") from None
        for day, value in indexed.items():
            if not first <= day <= last:
                continue
            begin, stop = _gas_boundary(day), _gas_boundary(day + timedelta(days=1))
            if available < stop:
                raise ValueError(f"{day}: capture predates the end of the reported final gas day")
            seen.add(day)
            if value is not None:
                rows.append((day, begin, stop, INDEX, value, "EUR/MWh", int((stop - begin).total_seconds() // 60),
                             available, "documented_snapshot", source["sha256"], source["source_ref"]))
    frame = pd.DataFrame(rows, columns=["gas_day", "gas_day_start_utc", "gas_day_end_exclusive_utc", "series",
                                        "value", "unit", "native_minutes", AVAILABLE, "availability_basis",
                                        "revision_id", "source_ref"])
    frame["published_at_utc"] = pd.NaT
    keys = ["gas_day", AVAILABLE]
    frame = frame.drop_duplicates([*keys, "value"]).sort_values(keys)
    if frame.duplicated(keys).any():
        raise ValueError("Conflicting THE revisions share a gas day and documented capture time")
    expected = {first + timedelta(days=index) for index in range((last - first).days + 1)}
    populated = set(frame.gas_day)
    report = {
        "series": INDEX, "first_gas_day": first.isoformat(), "last_gas_day_inclusive": last.isoformat(),
        "as_of_utc": cutoff.isoformat() if cutoff is not None else None, "expected_gas_days": len(expected),
        "populated_gas_days": len(populated), "missing_gas_days": sorted(day.isoformat() for day in expected - seen),
        "gas_days_without_values": sorted(day.isoformat() for day in seen - populated),
        "documented_revisions": len(frame),
        "native_day_minutes": sorted(frame.native_minutes.unique().tolist()),
        "manifest_sha256": hashlib.sha256(config).hexdigest(), "input_captures": sources,
        "excluded_captures": excluded,
    }
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        csv_path = Path(temp) / "gas_index.csv"
        receipt = Path(temp) / "summary.json"
        frame.to_csv(csv_path, index=False)
        report["output_sha256"] = _sha256(csv_path)
        receipt.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        csv_path.replace(output / csv_path.name)
        receipt.replace(output / receipt.name)
    return report
