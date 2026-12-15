"""Audit paired ENTSO-E A11 series and score only native quarters against fixed grid runs."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import check_zone_delivery_window
from euroenergy.entsoe_evidence import _checked_xml, _utc, _values_digest
from euroenergy.entsoe_schedule import API_URL, EIC, _exchange_periods
from euroenergy.french_independent import CASES, save
from euroenergy.french_windows import BORDERS, FINGERPRINT, _meter_queries, period, windows
from euroenergy.source_contract import source, summarize
from euroenergy.sources import _sha256


TERMS = "https://www.entsoe.eu/data/transparency-platform/"


def _receipt(folder, expected):
    path = folder / "source-receipt.json"
    data = json.loads(path.read_bytes())
    files = data["files"]
    if (data["schema_version"] != 1 or data["source"] != API_URL or data["plan_sha256"] != FINGERPRINT
            or data["source_publication_history_verified"] is not False or data["usage"] != "validation_only"
            or data["terms"] != TERMS or {k: row["request"] for k, row in files.items()} != expected):
        raise ValueError("Wrong ENTSO-E A11 directions, scope or terms")
    return files, _sha256(path)


def read_direction(folder, name, request, entry, digest, start, end):
    raw = _checked_xml(folder, name, request, entry)
    endpoints = name.removeprefix("A11-").split("-to-")
    codes = [EIC[z] for z in endpoints]
    for code in codes:
        check_zone_delivery_window(code, start, end)
    if (not entry["document_id"] or not entry["revision"] or _utc(entry["retrieved_utc"]) < end
            or _utc(entry["retrieved_utc"]) < max(_utc(entry["created_utc"]), _utc(entry["requested_utc"]))
            or entry["native_resolutions"] not in (["PT15M"], ["PT60M"])):
        raise ValueError("Unexpected meter timestamps or resolution")
    step = pd.Timedelta(entry["native_resolutions"][0])
    parts = []
    for a, b, delta, data in _exchange_periods(raw, *endpoints, "A11"):
        if step != delta or a < start or b > end or a.floor(step) != a or np.any(data < 0):
            raise ValueError("Invalid A11 window, native step or sign")
        parts.append(pd.Series(data, index=pd.date_range(a, b, freq=step, inclusive="left")))
    clock = pd.date_range(start, end, freq=step, inclusive="left")
    series = pd.concat(parts, verify_integrity=True).sort_index().reindex(clock)
    missing = series.index[series.isna()]
    row = source(
        "metered_physical_flow", "A11", "validation_only",
        ["IT-North" if a == "IT-NORD" else a for a in endpoints], entry["sha256"], TERMS,
        eic=codes, provider=API_URL, document_id=entry["document_id"], document_revision=entry["revision"],
        delivery_start_utc=start.isoformat(), delivery_end_exclusive_utc=end.isoformat(),
        native_minutes=int(step.total_seconds() / 60), native_intervals=int(series.count()),
        missing_utc=[t.isoformat() for t in missing], receipt_sha256=digest, plan_sha256=FINGERPRINT,
        available_at_utc=entry["retrieved_utc"], availability_basis="retrospective_capture",
        document_created_utc=entry["created_utc"], requested_utc=entry["requested_utc"],
        normalized_mw_sha256=_values_digest(series.dropna()),
    )
    return series, row


def paired_exports(outbound, inbound):
    if (len(outbound) != 672 or not outbound.index.equals(inbound.index) or not outbound.index.is_unique
            or not outbound.index.equals(pd.date_range(outbound.index[0], periods=672, freq="15min"))
            or any(not np.isfinite(x.values).all() or x.lt(0).any() for x in (outbound, inbound))):
        raise ValueError("Require complete directional native quarter-hours")
    return outbound - inbound


def meters(window, folder, retry, *, include_native_hours=False):
    start, end = period(window, "meter")
    queries = dict(_meter_queries(window))
    initial, digest = _receipt(folder / window, queries)
    pairs = {key: (f"A11-FR-to-{key}", f"A11-{key}-to-FR") for key in BORDERS}
    failed = {k: row["issue"] for k, row in initial.items() if "issue" in row}
    again = {k: queries[k] for pair in pairs.values() if failed.keys() & set(pair) for k in pair}
    info = {"start_utc": start.isoformat(), "end_exclusive_utc": end.isoformat(), "initial_issues": failed,
            "receipt_sha256": digest, "borders": {}}
    if again and retry is not None:
        second, proof = _receipt(retry / window, again)
        info["retry_sha256"] = proof
    records, values = [], {}
    for key, pair in pairs.items():
        retried = pair[0] in again and retry is not None
        rows, archive, receipt = (second, retry, proof) if retried else (initial, folder, digest)
        status = {"retried_pair": retried, "directions": {}}
        info["borders"][key] = status
        directions = []
        for name in pair:
            row = rows[name]
            if "issue" in row:
                status["directions"][name] = {"issue": row["issue"]}
                continue
            series, evidence = read_direction(archive / window, name, queries[name], row, receipt, start, end)
            status["directions"][name] = {k: evidence[k] for k in ("native_minutes", "native_intervals", "missing_utc")}
            records.append(evidence)
            directions.append(series)
        if len(directions) != 2 or any(d.isna().any() for d in directions):
            status["status"] = "incomplete"
        elif any(len(d) != 672 for d in directions):
            status["status"] = "hourly_excluded"
            if include_native_hours:
                # Only a separate common-hour comparison may consume these intervals.
                hourly = pd.date_range(start, end, freq="h", inclusive="left")
                if not all(d.index.equals(hourly) for d in directions):
                    raise ValueError("Expected paired complete native hourly series")
                values[key] = directions[0] - directions[1]
        else:
            values[key] = paired_exports(*directions)
            status["status"] = "complete_quarters"
    return values, records, info


def _flow_scores(error):
    return {"pairs": int(error.size), "mae_mw": float(np.abs(error).mean()), "bias_mw": float(error.mean()),
            "max_abs_mw": float(np.abs(error).max())}


def compare(study, observations, window):
    samples = study["samples"]
    clock = pd.date_range(*period(window, "meter"), freq="15min", inclusive="left")[48::96]
    if (not pd.DatetimeIndex([_utc(s["utc_start"]) for s in samples]).equals(clock)
            or not 0 <= study["max_control_gap_mw"] <= 1e-4):
        raise ValueError("Expected replicated control and seven UTC noon snapshots")
    matched = [k for k in BORDERS if k in observations and study["paths"].get(k, 0) > 0]
    if not matched:
        raise ValueError("No complete native meter pairs with modeled endpoints")
    observed = pd.DataFrame({k: observations[k].loc[clock] for k in matched}, index=clock)
    result = {"observed_exports_mw": observed.to_dict("list"), "cases": {}, "unrepresented": sorted(
        set(BORDERS) - set(study["paths"]))}
    for case in CASES[:2]:
        rows = [s[case] for s in samples]
        if any(set(row["net_exports_mw"]) != set(study["paths"]) for row in rows):
            raise ValueError("Missing or altered modeled boundary")
        modeled = pd.DataFrame([r["net_exports_mw"] for r in rows], index=clock)[matched]
        err = modeled - observed
        if not np.isfinite(err.values).all():
            raise ValueError("Incomplete paired flow comparison")
        result["cases"][case] = {
            "overall": _flow_scores(err.values), "by_border": {k: _flow_scores(err[k].values) for k in matched},
            **{metric: sum(row[metric] for row in rows)
               for metric in ("unserved_mwh", "artificial_mwh", "up_mwh", "down_mwh", "solve_seconds")},
            **{metric: max(row[metric] for row in rows) for metric in ("max_balance_residual_mw", "max_overload_mw")},
        }
    return result


def run(folder, retry, grid, allocations, output):
    flows = json.loads((grid / "summary.json").read_bytes())
    regional = json.loads((allocations / "summary.json").read_bytes())
    expected = {key for key, spec in windows().items() if spec["role"] == "transfer"
                and regional["windows"][key]["status"] == "scored"}
    if (flows["allocation_sha256"] != _sha256(allocations / "summary.json") or set(flows["windows"]) != expected
            or any(src["plan_sha256"] != FINGERPRINT or src["forecast_eligible"] is not False
                   for src in (flows, regional))):
        raise ValueError("Independence plan, allocation or grid scope differs")
    report = {"schema_version": 1, "forecast_eligible": False, "plan_sha256": FINGERPRINT,
              "allocation_sha256": flows["allocation_sha256"], "grid_sha256": _sha256(grid / "summary.json"),
              "windows": {}}
    records = []
    for window, spec in windows().items():
        if spec["role"] == "transfer":
            values, sources, info = meters(window, folder, retry)
            report["windows"][window] = info
            records.extend(sources)
            if window in expected:
                study = flows["windows"][window]
                if study["flows_sha256"] != _sha256(grid / (window + ".npz")):
                    raise ValueError("Branch flows changed after solving")
                info["comparison"] = compare(study, values, window)
                for case, item in info["comparison"]["cases"].items():
                    print(window, case, item["overall"], flush=True)
    report["evidence"] = summarize(records)
    output.mkdir(parents=True, exist_ok=False)
    save(output / "evidence.json", records)
    save(output / "summary.json", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("folder", "allocations", "grid", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--retry", type=Path)
    run(**vars(parser.parse_args()))
