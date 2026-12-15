"""Audit completed March networks on seven native hourly metered boundaries for the full week."""

import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import balkan_grid as study
from euroenergy import balkan_grid_audit as audit
from euroenergy import balkan_grid_week as replay
from euroenergy.balkan_exchanges import observations
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256


NOON = Path("docs/benchmarks/march-2026-balkan-grid.json")
HOURS = study.CLOCK[::4]


def panel(report, case, *, times=None):
    times = study.CLOCK if times is None else times
    rows = [r for r in report["solutions"] if r["market_case"] == case]
    if (case not in study.CASES or [r["utc_start"] for r in rows] != [t.isoformat() for t in times]
            or any(r["case"] not in (case, "reference") for r in rows)):
        raise ValueError("Incomplete, unordered or inconsistent market panel")
    frame = pd.DataFrame([r["exports_mw"] for r in rows], index=times)
    metrics = {k[:-3]+"_mwh": float(sum(r[k] for r in rows)/4)
               for k in ("redispatch_mw", "unserved_mw", "artificial_mw")}
    gaps = pd.DataFrame([r["residuals"] for r in rows])
    if (set(gaps) != {"balance_mw", "overload_mw", "angle_mw"} or not np.isfinite(gaps.values).all()
            or np.abs(gaps.values).max() > study.EQUATION_TOLERANCE_MW):
        raise ValueError("Failed grid constraints")
    metrics["max_residuals"] = gaps.max().to_dict()
    metrics["used_including_shared"] = dict(Counter(r["used"] for r in rows))
    return audit.hourly(frame, times=times), metrics


def effect(before, after, actual, *, hours=HOURS):
    difference = (after-actual).abs() - (before-actual).abs()
    if (not difference.index.equals(hours) or list(difference) != audit.BORDERS
            or not np.isfinite(difference.values).all()):
        raise ValueError("Comparison requires matched hourly meters")
    tol = study.EQUATION_TOLERANCE_MW
    return {"border_hours": int(difference.size), "mae_change_mw": float(difference.values.mean()),
            "by_border_mw": difference.mean().to_dict(),
            "improved": int((difference.values < -tol).sum()), "worse": int((difference.values > tol).sum()),
            "unchanged": int((np.abs(difference.values) <= tol).sum()),
            "max_abs_change_in_exports_mw": float((after-before).abs().values.max())}


def compare(reports, meters, noon):
    if (noon["forecast_eligible"] is not False or noon["market_sha256"] != study.benchmark_hash()
            or noon["grid_sha256"] != study.GRID_HASH
            or noon["hours_utc"] != [h.isoformat() for h in audit.HOURS]
            or noon["meter"]["net_mw"] != meters.loc[audit.HOURS].to_dict("list")):
        raise ValueError("Different noon study or meter vintage")
    out = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_development_only",
           "market_sha256": study.benchmark_hash(), "noon_digest": digest(noon),
           "meter_evidence_digest": noon["meter"]["evidence_digest"], "meter_product": "A11",
           "quarters_per_case": len(study.CLOCK), "hours_utc": [h.isoformat() for h in HOURS],
           "net_meters_mw": meters.to_dict("list"), "grids": {}, "topology_changes": {}, "market_changes": {}}
    models = {}
    for key in ("original", "extended"):
        report = reports[key]
        if (report["market_sha256"] != out["market_sha256"] or report["forecast_eligible"] is not False
                or report["added_crossing"] != (key == "extended") or report["grid_sha256"] != study.GRID_HASH
                or report.get("extension") != (noon["added_line"] if key == "extended" else None)
                or len(report["solutions"]) != len(study.CLOCK)*len(study.CASES)):
            raise ValueError("Unmatched grid source, inventory or cases")
        distinct = {r["file"]: r for r in report["solutions"]}
        if len(distinct) != report["distinct_solves"]:
            raise ValueError("Inconsistent solution counts")
        result = {k: v for k, v in report.items() if k not in ("solutions", "extension", "cases")}
        result["solver_counts"] = dict(Counter(r["used"] for r in distinct.values()))
        result["shared"] = len(report["solutions"])-len(distinct)
        out["grids"][key] = result
        for case in study.CASES:
            model, diagnostics = panel(report, case)
            models[key, case] = model
            scores = audit.errors(model, meters, hours=HOURS)
            control = noon["solutions"][key+"_highs-ipm"][case]["by_border"]
            expected = pd.DataFrame({k: control[k]["model_mw"] for k in audit.BORDERS}, index=audit.HOURS)
            delta = model.loc[audit.HOURS] - expected
            if not np.isfinite(delta.values).all() or np.abs(delta.values).max() > study.EQUATION_TOLERANCE_MW:
                raise ValueError("The complete week does not reproduce the noon sample")
            result[case] = {**scores, **diagnostics, "noon_max_difference_mw": float(np.abs(delta.values).max())}
        out["market_changes"][key] = effect(models[key, "reference"], models[key, "both"], meters)
    for case in study.CASES:
        out["topology_changes"][case] = effect(models["original", case], models["extended", case], meters)
    out["combined_change"] = effect(models["original", "reference"], models["extended", "both"], meters)
    return out


def run(runs, grid_root, output, data=Path("data")):
    reports = {}
    for name in ("original", "extended"):
        reports[name] = replay.run(runs, grid_root / name, add_crossing=name == "extended", verify_only=True)
    net, _, proof = observations(data)
    noon = json.loads(NOON.read_bytes())
    if digest(proof) != noon["meter"]["evidence_digest"]:
        raise ValueError("Changed source evidence")
    out = compare(reports, audit.observed(net, hours=HOURS), noon)
    out["summary_sha256"] = {name: _sha256(grid_root / name / "summary.json") for name in reports}
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("runs", "grid-root", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--data", type=Path, default=Path("data"))
    run(**vars(parser.parse_args()))
