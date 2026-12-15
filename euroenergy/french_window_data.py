"""Check RTE clocks, receipts, and product use separately for each French test week."""

import json

import numpy as np
import pandas as pd

from euroenergy.french_archive import CATALOG
from euroenergy.french_geography import REGIONS
from euroenergy.french_observations import BALANCE, LOAD, _values
from euroenergy.french_windows import FINGERPRINT, PRODUCTS, issue_queries, period, requests_for
from euroenergy.source_contract import RTE_FIELDS, source, summarize
from euroenergy.sources import _sha256


THERMAL = ("fioul", "charbon", "gaz")
NATIONAL_FIELDS = [k for k in RTE_FIELDS if k != "thermique"] + list(THERMAL)
CLASSES = {"Données consolidées", "Données définitives"}


class InvalidConsumption(ValueError):
    """Unusable observations on an otherwise complete regional clock."""

    def __init__(self, rows):
        super().__init__("Nonpositive regional consumption")
        self.failures = [
            {"utc": utc.isoformat(), "region": region, "load_mw": float(row[LOAD]),
             "balance_mw": float(row.drop(LOAD).sum() - row[LOAD])}
            for (utc, region), row in rows.iterrows()
        ]


def check_gaps(folder):
    receipt = json.loads((folder / "receipt.json").read_bytes())
    report = {}
    for key, query in issue_queries().items():
        path = folder / (key + ".json")
        proof = receipt[key]
        if (proof["url"] != CATALOG + PRODUCTS["calibration"] + "/records" or proof["params"] != query
                or proof["status"] != 200 or proof["sha256"] != _sha256(path)
                or pd.Timestamp(proof["retrieved_utc"]).tzinfo is None):
            raise ValueError(f"Unverified RTE record query {key}")
        data = json.loads(path.read_bytes())
        if len(data["results"]) != min(data["total_count"], 1):
            raise ValueError("Incomplete RTE query response")
        report[key] = {**proof, "total_count": data["total_count"]}
        if key == "latest":
            report[key]["last_utc"] = data["results"][0]["date_heure"]
        if key == "august-row" and data["results"]:
            row = data["results"][0]
            if row["code_insee_region"] != "11" or pd.Timestamp(row["date_heure"]) != pd.Timestamp("2026-08-23T16Z"):
                raise ValueError("Different regional record returned")
            report[key]["load_mw"] = float(row[LOAD])
            report[key]["balance_mw"] = sum(float(row[c]) for c in RTE_FIELDS if c != LOAD) - float(row[LOAD])
    return report


def _verify(folder, name, url, params):
    receipt = json.loads((folder / "receipt.json").read_bytes())
    entry = receipt["files"][name]
    path = folder / name
    if (receipt["schema_version"] != 1 or receipt["forecast_eligible"] is not False
            or receipt["plan_sha256"] != FINGERPRINT or entry["url"] != url or entry["params"] != params
            or entry.get("status") != 200 or entry.get("issue") or entry["bytes"] != path.stat().st_size
            or entry["sha256"] != _sha256(path) or pd.Timestamp(entry["retrieved_utc"]).tzinfo is None):
        raise ValueError(f"Unverified RTE document {name}")
    return entry


def _metadata(folder, purpose):
    dataset = PRODUCTS[purpose]
    name = dataset + ".json"
    _verify(folder, name, CATALOG + dataset, {})
    info = json.loads((folder / name).read_bytes())
    fields = {f["name"]: f for f in info["fields"]}
    expected = NATIONAL_FIELDS if purpose == "national" else RTE_FIELDS
    meta = info["metas"]["default"]
    if (info["dataset_id"] != dataset or meta["publisher"] != "RTE" or "demi-heure" not in meta["description"]
            or meta["license"] != "Licence Ouverte v2.0 (Etalab)"
            or any("(MW)" not in fields[k]["label"] for k in expected)):
        raise ValueError("Wrong RTE source, unit, native cadence or licence")
    return meta


def _read_frame(rows, start, end, national):
    clock = pd.date_range(start, end, freq="30min", inclusive="left")
    if (rows.empty or not rows.date_heure.str.endswith("+00:00").all() or not rows.nature.isin(CLASSES).all()):
        raise ValueError("Missing or unexpected French timestamps or revision class")
    utc = pd.to_datetime(rows.date_heure, utc=True)
    wall = pd.to_datetime(rows.date + " " + rows.heure, format="%Y-%m-%d %H:%M")
    if not wall.dt.tz_localize("Europe/Paris").dt.tz_convert("UTC").equals(utc):
        raise ValueError("Inconsistent Paris and UTC clocks")
    rows = rows.assign(utc=utc)
    if national:
        # The export interleaves native observations and additional forecast rows.
        rows = rows.set_index("utc", verify_integrity=True).sort_index()
        complete = pd.date_range(start, end, freq="15min", inclusive="left")
        if (not rows.index.equals(complete) or not rows.perimetre.eq("France").all()
                or not rows.loc[complete[1::2], NATIONAL_FIELDS].eq("").all().all()):
            raise ValueError("Invalid national observation and forecast layout")
        native = rows.loc[clock, NATIONAL_FIELDS].apply(pd.to_numeric, errors="raise")
        positive = native.drop(columns=["pompage", BALANCE])
        if (not np.isfinite(native.values).all() or positive.lt(0).any().any()
                or native.pompage.gt(0).any() or native[LOAD].le(0).any()):
            raise ValueError("Invalid national observation signs or missing MW")
        native["thermique"] = native[list(THERMAL)].sum(axis=1)
        return native[list(RTE_FIELDS)]
    rows = rows.set_index(["utc", "code_insee_region"], verify_integrity=True).sort_index()
    if (not rows.index.equals(pd.MultiIndex.from_product([clock, REGIONS]))
            or rows.groupby(level=1).libelle_region.nunique().ne(1).any()
            or rows.libelle_region.nunique() != len(REGIONS)):
        raise ValueError("Expected complete French regional observations at native half-hours")
    bad = rows.loc[pd.to_numeric(rows[LOAD]).le(0), list(RTE_FIELDS)].apply(pd.to_numeric)
    if not bad.empty:
        raise InvalidConsumption(bad)
    return _values(rows)


def read_rte(folder, window, purpose):
    start, end = period(window, purpose)
    meta = _metadata(folder, purpose)
    url, query = next((u, q) for key, u, q in requests_for(window) if key == purpose)
    name = f"{window}-{purpose}.csv"
    entry = _verify(folder, name, url, query)
    raw = pd.read_csv(folder / name, encoding="utf-8-sig", sep=";", dtype=str, keep_default_na=False)
    info = {"dataset": PRODUCTS[purpose], "window": window, "purpose": purpose,
            "delivery_start_utc": start.isoformat(), "delivery_end_exclusive_utc": end.isoformat(),
            "http_status": entry["status"], "raw_rows": len(raw), "source_sha256": entry["sha256"],
            "retrieved_utc": entry["retrieved_utc"]}
    if raw.empty:
        info["issue"] = "HTTP 200, CSV header only"
        return None, [], info
    national = purpose == "national"
    try:
        frame = _read_frame(raw, start, end, national)
    except InvalidConsumption as exc:
        info.update(issue=str(exc), failures=exc.failures)
        return None, [], info
    records = []
    digest = _sha256(folder / "receipt.json")
    for area in (["FR"] if national else REGIONS):
        for field in RTE_FIELDS:
            usage = "validation_only" if purpose == "evaluation" or field == BALANCE else "historical_reconstruction"
            records.append(source(
                "rte_" + field, PRODUCTS[purpose], usage, ["FR"], entry["sha256"], meta["license"],
                insee_region=area, series_id=area + "/" + field, receipt_sha256=digest, native_minutes=30,
                source_columns=list(THERMAL) if national and field == "thermique" else [field],
                delivery_start_utc=start.isoformat(), delivery_end_exclusive_utc=end.isoformat(),
                available_at_utc=entry["retrieved_utc"], availability_basis="retrospective_capture",
                provider_processed_utc=meta["data_processed"], provider_modified_utc=meta["modified"],
                source_url=url, revision_status=sorted(raw.nature.unique()), purpose=purpose, french_window=window,
                plan_sha256=FINGERPRINT,
            ))
    gap = frame.drop(columns=LOAD).sum(axis=1) - frame[LOAD]
    info.update(verified_rows=len(frame), balance_max_mw=float(gap.abs().max()), balance_mae_mw=float(gap.abs().mean()),
                **summarize(records))
    return frame, records, info
