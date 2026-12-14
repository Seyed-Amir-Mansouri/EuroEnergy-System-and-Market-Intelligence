"""Acquisition of versioned grid files and historical market observations."""

import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


GRID_URL = "https://zenodo.org/records/14144752/files"
MARKET_URL = "https://api.energy-charts.info"
GB_DEMAND_URL = "https://api.neso.energy/api/3/action/datastore_search_sql"
GB_GENERATION_URL = "https://data.elexon.co.uk/bmrs/api/v1/datasets/FUELHH/stream"
GB_DEMAND_2026_ID = "8a4a771c-3929-4e56-93ad-cdf13219dea5"
GRID_FILES = {
    "buses.csv": "6b6059dca66ce5851bef4be06460bc23",
    "lines.csv": "aa4ad8a608323358db2e866430f33458",
    "transformers.csv": "b48673b9152e16324ef155ae7a9b0365",
    "links.csv": "19a92e63b8788c931b227ea796f9abff",
    "converters.csv": "89cdb6dc392bc272a4bf14ba4eb1255d",
}
COUNTRIES = (
    "AL AT BA BE BG CH CZ DE DK EE ES FI FR GB GR HR HU IE IT LT LU LV MD ME "
    "MK NL NO PL PT RO RS SE SI SK UA XK"
).split()
PRICE_ZONES = {
    "DE": ("DE-LU",),
    "DK": ("DK1", "DK2"),
    "GB": ("GB",),
    "IE": ("IE(SEM)",),
    "IT": ("IT-North", "IT-Centre-North", "IT-Centre-South", "IT-South",
           "IT-Calabria", "IT-Sicily", "IT-Sardinia"),
    "NO": ("NO1", "NO2", "NO3", "NO4", "NO5"),
    "SE": ("SE1", "SE2", "SE3", "SE4"),
    "UA": ("UA-IPS",),
}


def market_folder(root, start, end):
    period = f"{start}_{end}".replace(":", "")
    return Path(root) / "market" / period


@dataclass(frozen=True)
class Download:
    path: Path
    url: str
    parameters: dict[str, str] | None = None
    md5: str | None = None


def _session():
    session = requests.Session()
    retry = Retry(
        total=2, backoff_factor=1, status_forcelist=(429, 500, 502, 503, 504),
        respect_retry_after_header=True,
    )
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def _sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot_source(manifest, item, market_timezone):
    """Resolve a dated source declaration without opening the source bytes."""
    fields = ("file", "sha256", "snapshot_date", "available_at_utc", "source_ref")
    if not isinstance(item, dict) or any(not isinstance(item.get(key), str) or not item[key].strip() for key in fields):
        raise ValueError(f"{manifest.name} entries require {', '.join(fields)}")
    if re.fullmatch(r"[a-fA-F0-9]{64}", item["sha256"]) is None:
        raise ValueError(f"{manifest.name} requires a SHA-256 checksum for {item['file']}")
    snapshot = date.fromisoformat(item["snapshot_date"])
    timestamp = item["available_at_utc"]
    if not timestamp.endswith(("Z", "+00:00")):
        raise ValueError("Source availability requires an explicit UTC timestamp")
    available = datetime.fromisoformat(timestamp)
    if available.tzinfo is None:
        raise ValueError("Source availability requires an explicit UTC timestamp")
    if available.astimezone(ZoneInfo(market_timezone)).date() < snapshot:
        raise ValueError("A source cannot be available before its local reporting date")
    return {**item, "path": str((manifest.parent / item["file"]).resolve()),
            "snapshot_date": snapshot.isoformat(),
            "available_at_utc": timestamp.removesuffix("Z") + "+00:00" if timestamp.endswith("Z") else timestamp}


def read_verified_snapshot(entry):
    """Return original bytes only when their SHA-256 matches the declaration."""
    path = Path(entry["path"])
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != entry["sha256"].lower():
        raise ValueError(f"{path.name} checksum mismatch")
    return raw


def _valid_grid_file(item, path):
    if item.md5 is None:
        return True
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "md5").hexdigest() == item.md5


def download(item):
    item.path.parent.mkdir(parents=True, exist_ok=True)
    partial = item.path.with_suffix(item.path.suffix + ".part")
    receipt = {"url": item.url, "parameters": item.parameters, "path": str(item.path)}
    try:
        if not item.path.is_file() or not _valid_grid_file(item, item.path):
            with _session() as session:
                with session.get(
                    item.url, params=item.parameters, timeout=(15, 75), stream=True
                ) as response:
                    response.raise_for_status()
                    with partial.open("wb") as stream:
                        for chunk in response.iter_content(chunk_size=256 * 1024):
                            stream.write(chunk)
            if not _valid_grid_file(item, partial):
                raise ValueError(f"Checksum mismatch for {item.path.name}")
            if item.path.suffix == ".json":
                with partial.open(encoding="utf-8") as stream:
                    json.load(stream)
            partial.replace(item.path)
        receipt.update(
            status="available", sha256=_sha256(item.path),
            local_file_time_utc=datetime.fromtimestamp(item.path.stat().st_mtime, timezone.utc).isoformat(),
        )
    except (requests.RequestException, OSError, ValueError) as error:
        partial.unlink(missing_ok=True)
        receipt.update(status="unavailable", detail=str(error))
    return receipt


def replay_downloads(root, start, end):
    """Declare the exact historical market and network requests for an archive."""
    root = Path(root)
    grid = root / "grid"
    parameters = {"start": start, "end": end}
    components = [
        Download(grid / name, f"{GRID_URL}/{name}?download=1", md5=checksum)
        for name, checksum in GRID_FILES.items()
    ]
    market = market_folder(root, start, end)
    for country in COUNTRIES:
        if country != "GB":
            for endpoint in ("public_power", "cbet"):
                query = {**parameters, "country": country.lower()}
                components.append(
                    Download(market / endpoint / f"{country}.json", f"{MARKET_URL}/{endpoint}", query)
                )
        if country == "LU":
            continue
        for zone in PRICE_ZONES.get(country, (country,)):
            components.append(
                Download(market / "price" / f"{zone}.json", f"{MARKET_URL}/price",
                         {**parameters, "bzn": zone})
            )
    gb_start = datetime.fromisoformat(start).date()
    gb_end = datetime.fromisoformat(end).date()
    if gb_start.year == gb_end.year == 2026:
        components.extend([
            Download(market / "gb" / "demand.json", GB_DEMAND_URL, {"sql": (
                'SELECT "SETTLEMENT_DATE", "SETTLEMENT_PERIOD", "ND" '
                f'FROM "{GB_DEMAND_2026_ID}" '
                f'WHERE "SETTLEMENT_DATE" >= \'{gb_start}\' AND "SETTLEMENT_DATE" <= \'{gb_end}\' '
                'ORDER BY "SETTLEMENT_DATE", "SETTLEMENT_PERIOD"'
            )}),
            Download(market / "gb" / "generation.json", GB_GENERATION_URL, {
                "settlementDateFrom": str(gb_start), "settlementDateTo": str(gb_end),
            }),
        ])
    return components


def acquire(root, start, end, workers=6):
    """Keep market data local and retain a receipt for each requested input."""
    market = market_folder(root, start, end)
    components = replay_downloads(root, start, end)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        receipts = list(pool.map(download, components))
    manifest = market / "sources.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    temporary = manifest.with_suffix(".json.part")
    temporary.write_text(json.dumps(receipts, indent=2) + "\n", encoding="utf-8")
    temporary.replace(manifest)
    return receipts
