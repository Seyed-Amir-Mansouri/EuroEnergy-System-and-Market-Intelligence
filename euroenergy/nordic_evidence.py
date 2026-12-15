"""Verify the frozen Nordic ENTSO-E inputs and keep clock diagnostics outside replay."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import entsoe_evidence as api
from euroenergy import italian_clock, nordic_meter_panel, october_load
from euroenergy.entsoe_schedule import API_URL, STEP
from euroenergy.nordic_panel import load_nordic_panel
from euroenergy.nordic_plan import NORDIC_SHA256, norwegian_archive, read_nordic_plan
from euroenergy.source_contract import VERSION, digest, summarize
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import check_registry_portfolio, read_registry


BENCHMARKS = Path("docs/benchmarks")


def proof(name):
    study = json.loads((BENCHMARKS / (name + ".json")).read_bytes())
    if study["plan_sha256"] != NORDIC_SHA256:
        raise ValueError(f"{name} belongs to a different study")
    return study


def clocks(span):
    replay = pd.Timestamp(span["start"])
    clock = pd.date_range(span["calibration_start"], span["end_exclusive"], freq=STEP, inclusive="left")
    if len(clock) != 1344 or clock[672] != replay:
        raise ValueError("Require one full calibration week and one full evaluation week")
    return clock, clock[672:]


def _diagnostic(folder, query, clock, observed, kind, expected_sha, *, purpose):
    """Use only the actual delivery support. Preserve hourly observations as such."""
    path = folder / "source-receipt.json"
    receipt = json.loads(path.read_bytes())
    if (_sha256(path) != expected_sha or receipt["plan_sha256"] != NORDIC_SHA256
            or receipt["source_publication_history_verified"] is not False or receipt["source"] != API_URL
            or set(receipt["files"]) != set(query)):
        raise ValueError("Different receipt or request set for load comparison")
    rows = []
    for key, params in query.items():
        area = key.removeprefix("A65-")
        entry = receipt["files"][key]
        api._checked_xml(folder, key, params, entry)
        times = observed[area].dropna()
        if not np.isfinite(times.to_numpy()).all() or times.lt(0.).any():
            raise ValueError("Invalid load in time check")
        step = pd.Timedelta(entry["native_resolutions"][0])
        if (not observed.index.equals(clock[::step // STEP])
                or params["periodStart"] != clock[0].strftime("%Y%m%d%H%M")
                or params["periodEnd"] != (clock[-1] + STEP).strftime("%Y%m%d%H%M")
                or params["processType"] != ("A01" if kind == "A65/A01" else "A16")):
            raise ValueError("Wrong scope or process for load comparison")
        coverage = clock[clock.floor(step).isin(times.index)]
        row = api.record(entry, kind, [area], clock, coverage, "validation_only", receipt["terms"], expected_sha)
        rows.append(dict(row, purpose=purpose, normalized_mw_sha256=api._values_digest(times)))
    return rows


def october_checks(data, span):
    clock, _ = clocks(span)
    load = october_load.audit(data)
    if load != proof("nordic-national-controls-2026")["windows"]["october"]["load_evidence"]:
        raise ValueError("Danish or Bulgarian gaps differ from the original October control")
    captures = []
    for focused in (False, True):
        base = data / october_load.ARCHIVE
        folder = base.with_name("focused-01") if focused else base
        timeline = clock[-48*4:] if focused else clock
        actual = october_load._load_capture(folder, timeline[::4], focused=focused)
        rows = _diagnostic(folder, october_load._requests(focused=focused), timeline, actual, "A65",
                           load["receipts"][folder.name], purpose="national_load_gap_check")
        captures.append(rows)
    # The last 48 hours are an exact subset of the full capture. Retain the repeat as
    # corroborating metadata on the parent instead of adding those hours to the totals.
    rows, repeated = captures
    for row, check in zip(rows, repeated, strict=True):
        if row["eic"] != check["eic"] or row["gaps_utc"] != check["gaps_utc"]:
            raise ValueError("Focused observation differs in geography or coverage")
        row["overlap_check"] = check

    italian = italian_clock.audit(data)
    if italian != proof("october-2026-italian-clock"):
        raise ValueError("Different Italian evidence at the autumn clock change")
    for forecast, column in ((False, "Total Load [MW]"), (True, "Forecast Total Load [MW]")):
        folder = data / italian_clock.ARCHIVE
        if forecast:
            folder = folder.with_name("forecast-01")
        values, receipt = italian_clock.loads(folder, forecast=forecast)
        if receipt != italian["cross_checks"][column]["receipt_sha256"]:
            raise ValueError("Changed Italian load archive")
        observed = values.add_prefix("IT-")
        rows.extend(_diagnostic(folder, italian_clock._requests(forecast), clock, observed,
                                "A65/A01" if forecast else "A65", receipt, purpose="italian_clock_check"))
    return rows, {"overlapping_subsets": len(repeated), "repeat_documents_sha256": digest(repeated),
                  "unresolved_italian_quarters_utc": italian["unresolved_utc"],
                  "missing_hours_utc": load["missing_hours_utc"]}


def _meters(data, window, span, clock):
    meters, belt, evidence, directions = nordic_meter_panel.measurements(data, window, with_directions=True)
    if {**span, **evidence} != proof("nordic-independent-meters-2026")["windows"][window]:
        raise ValueError("Different Nordic meter series")
    folder = data / "raw/nordic-independent" / window / "a11"
    receipt = json.loads((folder / "source-receipt.json").read_bytes())
    rows = []
    for key, query in nordic_meter_panel.requests_for(window).items():
        entry = receipt["files"][key]
        api._checked_xml(folder, key, query, entry)
        areas = key.removeprefix("A11-").split("-to-")
        values = directions[key].dropna()
        row = api.record(entry, "A11", areas, clock, values.index, "validation_only",
                         receipt["terms"], evidence["a11_receipt_sha256"])
        cross_check = all(area.startswith("SE") for area in areas)
        rows.append(dict(row, purpose="svk_cross_check" if cross_check else "meter_comparison",
                         normalized_mw_sha256=api._values_digest(values)))
    return rows, meters, belt


def _norway(base, window):
    folder = norwegian_archive(base, window)
    if window != "august":
        return folder, {}
    if folder == base / "no":
        raise ValueError("The complete August retry is required")
    old, new = [(p / "source-receipt.json") for p in (base / "no", folder)]
    first, retry = [json.loads(p.read_bytes())["files"] for p in (old, new)]
    failed = {k: v for k, v in first.items() if "issue" in v}
    if (list(failed) != ["A09-NO1-to-NO3"] or next(iter(failed.values()))["http_status"] != 599
            or {k: v["request"] for k, v in first.items()} != {k: v["request"] for k, v in retry.items()}):
        raise ValueError("Unexpected August failure, retry or source scope")
    return folder, {"failed": failed, "first_receipt_sha256": _sha256(old),
                    "used_receipt_sha256": _sha256(new), "discarded_batch_size": len(first)}


def api_window(data, geo, window):
    span = read_nordic_plan()["windows"][window]
    full, clock = clocks(span)
    base = data / "raw/nordic-independent" / window
    specs = {c: read_registry(geo / window / f"{c}.json") for c in ("NO", "SE", "DK", "IT")}
    geographic = proof("nordic-independent-geography-2026")["windows"][window]
    expected = geographic["registry_sha256"]
    if (expected != {c: h for c, (_, h) in specs.items()} or not geographic["dated_metadata_complete"]
            or any(spec["country"] != c or spec["valid_from_utc"] != span["calibration_start"]
                   or spec["valid_to_utc"] != span["end_exclusive"] for c, (spec, _) in specs.items())):
        raise ValueError("Registry evidence differs from the independent window")
    check_registry_portfolio([spec for spec, _ in specs.values()], full[0], full[-1]+STEP)
    panel = load_nordic_panel(data, full, clock[0])
    rows = api.panel_documents(panel, full)
    for row in rows:
        row["purpose"] = "preceding_week_calibration_and_validation" if row["dataset"] == "A44" else "offered_capacity"
        if row["dataset"] == "A44":
            row["calibration_end_exclusive_utc"] = clock[0].isoformat()
        else:
            row["registry_sha256"] = expected["IT"]
    no, failure = _norway(base, window)
    actuals = {}
    for country, folder in (("NO", no), ("SE", base / "se-entsoe")):
        actuals[country], _, records = api.market(geo / window / (country + ".json"), folder)
        for row in records:
            row["registry_sha256"] = expected[country]
            row["purpose"] = "zonal_reconstruction" if country == "NO" else "swedish_observation_check"
            if row["dataset"] == "A65":
                load = actuals[country][row["areas"][0]].load
                row["normalized_mw_sha256"] = api._values_digest(load)
        rows.extend(records)
    a11, meters, belt = _meters(data, window, span, clock)
    rows.extend(a11)
    issues = {}
    if window == "october":
        diagnostics, issues = october_checks(data, span)
        rows.extend(diagnostics)
    rows = [dict(r, schema=VERSION, plan_sha256=NORDIC_SHA256, window=window) for r in rows]
    return rows, {"registries": expected, "norwegian_retry": failure, "load_checks": issues,
                  "records": summarize(rows), "delivery": api.inventory(rows)}, actuals, meters, belt
