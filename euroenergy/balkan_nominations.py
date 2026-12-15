"""Cross-check explicit nominations, the Italian exchange domain and the missing BG–TR schedule."""

import argparse
import json
import os
from pathlib import Path
from xml.etree import ElementTree

import pandas as pd

from euroenergy.balkan_exchanges import FREE, ROOT, header, requests
from euroenergy.entsoe_schedule import API_URL, EIC
from euroenergy.nordic_archive import CLOCK
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import _capture_zonal_documents


def queries():
    tasks = {}
    base = requests()
    for a, b in FREE:
        for i, j in ((a, b), (b, a)):
            params = base[f"A31-{i}-to-{j}"].copy()
            del params["contract_MarketAgreement.Type"], params["auction.Type"]
            tasks[f"A26-{i}-to-{j}"] = {**params, "documentType": "A26", "businessType": "B08"}
    for i, j in (("GR", "IT"), ("IT", "GR")):
        tasks[f"A31-{i}-to-{j}"] = {**base["A31-GR-to-IT-South"], "out_Domain": EIC[i], "in_Domain": EIC[j]}
    for i, j in (("BG", "TR"), ("TR", "BG")):
        name = f"A09-{i}-to-{j}"
        tasks[name] = {**base[name], "periodStart": "202603262300", "periodEnd": "202603272300"}
    return tasks


def acquire(folder):
    key = os.environ.get("ENTSOE_API_KEY")
    if not key:
        raise ValueError("Set ENTSOE_API_KEY for nominations and alternate delivery requests")
    folder.mkdir(parents=True, exist_ok=False)
    report = {"schema_version": 1, "source": API_URL, "terms": header()["terms"], "usage": "validation_only",
              "source_publication_history_verified": False, "unit": "MW", "files": {}}
    result = _capture_zonal_documents(queries().items(), folder, report, key)
    for name, row in result["files"].items():
        print(name, row.get("http_status"), row.get("issue"), row.get("native_resolutions"))


RECEIPT = "918c051656738e43e6dc34cc55074c0402770023ca6c9ceb57bf96f5ca093df9"


def nominations(raw, q, minutes):
    """Keep distinct nomination horizons. Daily totals include long-term rights."""
    from euroenergy.independent_panel import _block

    root = ElementTree.fromstring(raw)
    if root.findtext("{*}type") != "A26":
        raise ValueError("Expected A26 document")
    expected = {"businessType": "B08", "quantity_Measure_Unit.name": "MAW",
                "out_Domain.mRID": q["out_Domain"], "in_Domain.mRID": q["in_Domain"]}
    profiles = {}
    for series in root.findall("{*}TimeSeries"):
        horizon = series.findtext("{*}contract_MarketAgreement.type")
        if (horizon not in ("A06", "A01", "A07")
                or any(series.findtext("{*}"+k) != v for k, v in expected.items())):
            raise ValueError("Unexpected explicit nomination area, agreement or units")
        for period in series.findall("{*}Period"):
            values = _block(period, series.findtext("{*}curveType"), "quantity", minutes=minutes)
            profiles.setdefault(horizon, []).append(values)
    if not profiles:
        raise ValueError("Missing explicit nominations")
    return {h: pd.concat(parts, verify_integrity=True).sort_index() for h, parts in profiles.items()}


def check(data):
    from euroenergy import entsoe_evidence as api
    from euroenergy.balkan_exchanges import capacity

    folder = data / ROOT / "recheck-01"
    path = folder / "source-receipt.json"
    manifest = json.loads(path.read_bytes())
    if (_sha256(path) != RECEIPT or set(manifest["files"]) != set(queries())
            or manifest["source"] != API_URL or manifest["usage"] != "validation_only"):
        raise ValueError("Unexpected supplementary request receipt")
    records, failed, evidence = {}, {}, {}
    for key, q in queries().items():
        entry = manifest["files"][key]
        if "issue" in entry:
            path = folder / (key+".xml")
            reason = ElementTree.fromstring(path.read_bytes()).find("{*}Reason")
            if (not key.startswith("A09") or entry["request"] != q or entry["http_status"] != 200
                    or reason is None or reason.findtext("{*}code") != "999" or entry["sha256"] != _sha256(path)):
                raise ValueError("Unsupported supplementary failure")
            failed[key] = {**entry, "reason_text": reason.findtext("{*}text")}
            continue
        raw = api._checked_xml(folder, key, q, entry)
        if (len(entry["native_resolutions"]) != 1 or max(api._utc(entry["requested_utc"]),
                api._utc(entry["created_utc"])) > api._utc(entry["retrieved_utc"])):
            raise ValueError("Unexpected supplementary cadence or document clock")
        minutes = {"PT15M": 15, "PT60M": 60}[entry["native_resolutions"][0]]
        values = (nominations(raw, q, minutes) if key.startswith("A26")
                  else {"A01": capacity(raw, q, minutes)})
        details = {}
        for horizon, gross in values.items():
            series = gross.reindex(CLOCK[::minutes//15])
            if series.isna().any() or series.lt(0.).any():
                raise ValueError("Incomplete nomination or alternative Italian domain")
            details[horizon] = {"native_intervals": len(series), "normalised_sha256": api._values_digest(series),
                                "min_mw": float(series.min()), "max_mw": float(series.max())}
            records[key, horizon] = series
        evidence[key] = {**entry, "by_horizon": details}
    return records, {"receipt_sha256": RECEIPT, "usage": manifest["usage"], "documents": evidence, "unavailable": failed}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acquire", type=Path, required=True)
    acquire(parser.parse_args().acquire)
