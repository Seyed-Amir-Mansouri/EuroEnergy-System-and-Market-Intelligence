"""Normalize the published constraints in JAO Core Final Computation exports."""

import gzip
import hashlib
import json
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

import numpy as np
import pandas as pd

from euroenergy.day_ahead import AVAILABLE, DELIVERY, _utc
from euroenergy.flow_based import FLOW_COLUMNS
from euroenergy.sources import _sha256


REQUIRED = {"Id", "DateTimeUtc", "Presolved", "Ram"}
PTDF_PREFIX = "Ptdf_"
TRANSPARENCY_ONLY_HUBS = {"Ptdf_CH"}


def _read_api_export(source):
    opener = gzip.open if source.suffix.lower() == ".gz" else open
    with opener(source, "rt", encoding="utf-8-sig") as stream:
        payload = json.load(stream)
    if not isinstance(payload, dict) or payload.get("rejected") is not False:
        raise ValueError("A JAO Final Computation response must be a successful JSON export")
    rows = payload.get("data")
    if (not isinstance(rows, list) or not rows or len(rows) != payload.get("totalRowsWithFilter")
            or payload.get("skip") != 0):
        raise ValueError("A JAO JSON export must contain the complete result set")
    rows = pd.DataFrame.from_records(rows)
    names = {"id": "Id", "dateTimeUtc": "DateTimeUtc", "presolved": "Presolved", "ram": "Ram"}
    names.update({field: PTDF_PREFIX + field.removeprefix("ptdf_") for field in rows if field.startswith("ptdf_")})
    return rows.rename(columns=names).astype("string"), payload.get("lastModifiedOn")


def _read_presolved(source):
    counts, constraints = {}, []
    api_last_modified = None
    with ExitStack() as stack:
        if source.name.lower().endswith((".json", ".json.gz")):
            rows, api_last_modified = _read_api_export(source)
            chunks = (rows,)
        else:
            if source.suffix.lower() == ".zip":
                archive = stack.enter_context(ZipFile(source))
                members = [member for member in archive.infolist() if not member.is_dir()]
                if len(members) != 1 or not members[0].filename.lower().endswith(".csv"):
                    raise ValueError("A JAO export ZIP must contain a single CSV")
                stream = stack.enter_context(archive.open(members[0]))
            else:
                stream = stack.enter_context(source.open("rb"))
            chunks = pd.read_csv(stream, sep=";", encoding="utf-8-sig", dtype="string", chunksize=50_000,
                                 usecols=lambda col: col in REQUIRED or col.startswith(PTDF_PREFIX))
        for rows in chunks:
            ptdf_columns = [name for name in rows if name.startswith(PTDF_PREFIX)]
            if not REQUIRED.issubset(rows) or not ptdf_columns:
                raise ValueError("A JAO export needs Id, DateTimeUtc, Presolved, Ram, and Ptdf_ columns")
            flags = rows.Presolved.str.strip().str.lower()
            if not flags.isin(("true", "false")).all():
                raise ValueError("JAO Presolved needs a true or false flag for every row")
            rows[DELIVERY] = pd.to_datetime(rows.DateTimeUtc.str.replace("/", "-", regex=False),
                                            format="ISO8601", utc=True)
            if rows[DELIVERY].isna().any() or not rows[DELIVERY].eq(rows[DELIVERY].dt.floor("15min")).all():
                raise ValueError("JAO DateTimeUtc needs valid delivery timestamps on the UTC quarter-hour clock")
            for period, count in rows[DELIVERY].value_counts().items():
                counts[period] = counts.get(period, 0) + int(count)
            constraints.append(rows.loc[flags.eq("true"), [DELIVERY, "Id", "Ram", *ptdf_columns]])
    if not counts:
        raise ValueError("The JAO export contains no delivery rows")
    return pd.concat(constraints, ignore_index=True), counts, api_last_modified


def _publication_evidence(path, delivery_periods, api_last_modified):
    if api_last_modified is None:
        raise ValueError("JAO publication monitoring requires a JSON domain with a response modification timestamp")
    days = pd.DatetimeIndex(delivery_periods).tz_convert("Europe/Berlin").normalize().tz_convert("UTC").unique()
    if len(days) != 1:
        raise ValueError("JAO publication monitoring applies to one Berlin delivery day per domain")
    raw = Path(path).read_bytes()
    monitor = json.loads(raw)
    if (not isinstance(monitor, dict) or monitor.get("rejected") is not False
            or not isinstance(monitor.get("data"), list)):
        raise ValueError("Supply a successful JAO Core monitoring JSON response")
    rows = pd.DataFrame.from_records(monitor["data"])
    fields = {"page", "businessDayUtc", "status", "lastModifiedOn"}
    if not fields.issubset(rows):
        raise ValueError("JAO Core monitoring rows need delivery day, page, status and modification time")
    final = rows.loc[rows.page.eq("Final Computation")]
    delivery = _utc(final.businessDayUtc, "JAO monitoring business day")
    found = final.loc[delivery.eq(days[0])]
    if len(found) != 1 or not found.status.eq("Received").all():
        raise ValueError(f"JAO monitoring needs one Received Final Computation record for {days[0].isoformat()}")
    changed = _utc(pd.Series([api_last_modified], dtype="string"), "JAO data modification time").iat[0]
    stamp = found.lastModifiedOn.astype("string")
    if not stamp.str.contains(r"(?:Z|[+-]\d{2}:\d{2})$", na=False).all():
        raise ValueError("JAO monitoring status modification time needs an explicit UTC offset")
    received = pd.to_datetime(stamp, format="ISO8601", utc=True).iat[0]
    available = max(changed, received)
    return available, {
        "available_at_utc": available.isoformat(),
        "data_last_modified_utc": changed.isoformat(),
        "received_status_last_modified_utc": received.isoformat(),
        "monitoring_sha256": hashlib.sha256(raw).hexdigest(),
    }


def import_jao_final(source, output, *, captured_at_utc=None, hourly_capacity=False, publication_monitoring=None):
    """Normalize Core constraints and optionally apply each native hour to its four quarters."""
    source, output = map(Path, (source, output))
    if captured_at_utc is not None and publication_monitoring is not None:
        raise ValueError("Supply either an exact JAO capture time or a publication monitoring response")
    capture = None if captured_at_utc is None else _utc(
        pd.Series([captured_at_utc], dtype="string"), "JAO snapshot time",
    ).iat[0]
    try:
        rows, raw_counts, api_last_modified = _read_presolved(source)
    except BadZipFile as error:
        raise ValueError(f"Invalid JAO ZIP file {source.name}") from error
    if hourly_capacity and any(period.minute for period in raw_counts):
        raise ValueError("An hourly JAO capacity export needs timestamps on the UTC hour")
    publication = None
    available = capture
    if publication_monitoring is not None:
        available, publication = _publication_evidence(publication_monitoring, raw_counts, api_last_modified)
    rows = rows.rename(columns={"Id": "constraint", "Ram": "ram_mw"})
    if rows.constraint.str.strip().fillna("").eq("").any() or rows.duplicated([DELIVERY, "constraint"]).any():
        raise ValueError("Presolved JAO rows need a distinct constraint ID per delivery period")
    rows["ram_mw"] = pd.to_numeric(rows.ram_mw).astype(float)
    ptdf_columns = [name for name in rows if name.startswith(PTDF_PREFIX)]
    by_period = rows.groupby(DELIVERY)
    tables, coverage = [], []
    for period, count in sorted(raw_counts.items()):
        if period not in by_period.indices:
            raise ValueError(f"No Presolved constraints at {period.isoformat()}")
        frame = by_period.get_group(period)
        pt = frame[ptdf_columns]
        populated = pt.columns[pt.notna().any()]
        # Swiss sensitivities are published for transparency. Core clearing uses its own hubs.
        columns = [col for col in populated if col not in TRANSPARENCY_ONLY_HUBS]
        if not columns or pt[columns].isna().any().any():
            raise ValueError(f"Incomplete PTDF coefficients for one or more reported hubs at {period.isoformat()}")
        normalized = frame.melt(id_vars=[DELIVERY, "constraint", "ram_mw"], value_vars=columns,
                                var_name="area", value_name="ptdf")
        normalized["area"] = normalized.area.str.removeprefix(PTDF_PREFIX)
        normalized["ptdf"] = pd.to_numeric(normalized.ptdf).astype(float)
        if not np.isfinite(normalized[["ptdf", "ram_mw"]]).all().all():
            raise ValueError(f"Non-finite PTDF or RAM in JAO delivery period {period.isoformat()}")
        tables.append(normalized)
        coverage.append({
            DELIVERY: period.isoformat(), "source_rows": count, "presolved_constraints": len(frame),
            "reported_hubs": [col.removeprefix(PTDF_PREFIX) for col in populated],
            "clearing_hubs": [col.removeprefix(PTDF_PREFIX) for col in columns],
            "transparency_only_hubs": [col.removeprefix(PTDF_PREFIX) for col in populated if col not in columns],
            "empty_hub_columns": [col.removeprefix(PTDF_PREFIX) for col in pt if col not in populated],
        })

    result = {
        "study": "jao_core_final_computation_import", "source": str(source), "source_sha256": _sha256(source),
        "snapshot_utc": capture.isoformat() if capture is not None else None,
        "periods": coverage, "source_periods": len(coverage), "presolved_constraints": len(rows),
        "source_minutes": 60 if hourly_capacity else None,
        "exported_periods": len(coverage) * (4 if hourly_capacity else 1),
    }
    if api_last_modified is not None:
        result["api_response_last_modified"] = api_last_modified
    if publication is not None:
        result["publication_monitoring"] = publication
    domain = pd.concat(tables, ignore_index=True)[FLOW_COLUMNS]
    if hourly_capacity:
        offsets = pd.to_timedelta(np.tile([0, 15, 30, 45], len(domain)), unit="min")
        domain = domain.loc[domain.index.repeat(4)].reset_index(drop=True)
        domain[DELIVERY] += offsets
    if available is not None:
        domain[AVAILABLE] = available
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        csv_path, manifest = Path(temp) / "flow_based.csv", Path(temp) / "jao_import.json"
        domain.to_csv(csv_path, index=False)
        result["output_sha256"] = _sha256(csv_path)
        manifest.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        csv_path.replace(output / csv_path.name)
        manifest.replace(output / manifest.name)
    return result
