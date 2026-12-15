"""Separate verified delivery panels from incomplete capture windows without changing the design."""

import argparse
import json
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy.entsoe_evidence import _spans
from euroenergy.italian_validation_plan import ARCHIVE, PIN, read_italian_plan
from euroenergy.nordic_panel import PRODUCTS, audit
from euroenergy.sources import _sha256


def missing(raw, key, clock):
    root = ElementTree.fromstring(raw)
    sequence = "1" if key in ("DE-LU", "AT") else None
    covered = pd.Series(0, index=clock)
    for series in root.findall("{*}TimeSeries"):
        if series.findtext("{*}classificationSequence_AttributeInstanceComponent.position") != sequence:
            continue
        for period in series.findall("{*}Period"):
            a, b = [pd.Timestamp(period.findtext("{*}timeInterval/{*}"+field)) for field in ("start", "end")]
            if (period.findtext("{*}resolution") != "PT15M" or pd.isna(a) or pd.isna(b)
                    or a.floor("15min") != a or b.floor("15min") != b or a >= b):
                raise ValueError("Invalid period in diagnostic coverage check")
            covered.loc[(clock >= a) & (clock < b)] += 1
    if np.any(covered > 1):
        raise ValueError("Overlapping delivery periods")
    return _spans(covered.index[covered == 0])


def inspect(data, report, *, external=False):
    if external:
        from euroenergy.external_validation_plan import ARCHIVE as archive, PIN as pin, read_external_plan

        plan = read_external_plan()
    else:
        plan, pin, archive = read_italian_plan(), PIN, ARCHIVE
    if report["plan_sha256"] != pin or set(report["windows"]) != set(plan["windows"]):
        raise ValueError("Different plan or missing study")
    issues, complete, restored = {}, {}, {}
    for name, window in report["windows"].items():
        clock = pd.date_range(window["calibration_start"], window["end_exclusive"], freq="15min", inclusive="left")
        if not all(window[k] == v for k, v in plan["windows"][name].items()):
            raise ValueError("Wrong validation dates")
        for kind in PRODUCTS:
            for key, record in window[kind]["documents"].items():
                row = record["attempts"][-1]
                identity = name+"/"+kind+"/"+key
                if "issue" not in record:
                    if record["quarters"] != 1344:
                        raise ValueError("Incomplete purported success")
                    if len(record["attempts"]) > 1:
                        restored[identity] = [r["issue"] for r in record["attempts"][:-1]]
                    continue
                issue = {"issue": record["issue"], "request": record["request"], "attempts": record["attempts"]}
                if "sha256" in row:
                    path = data/archive/row["capture"]/f"{name}-{key}.xml"
                    if _sha256(path) != row["sha256"]:
                        raise ValueError("Changed source for a blocked document")
                    issue["missing_utc"] = missing(path.read_bytes(), key, clock)
                issues[identity] = issue
        if not any(k.startswith(name+"/") for k in issues):
            complete[name] = window
    if report["requests"] != 108 or report["verified"] != 108-len(issues):
        raise ValueError("Delivery coverage totals do not reconcile")
    coverage = {"schema_version": 1, "plan_sha256": pin, "forecast_eligible": False, "periods": plan["windows"],
                "requests": report["requests"], "verified": report["verified"], "verified_windows": list(complete),
                "issues": issues, "recovered": restored}
    return complete, coverage


def run(output, *, data=Path("data"), attempts=2, external=False):
    # Rebuild from receipts. No document is refreshed during the check.
    report = audit(data, attempts=attempts, italian=not external, external=external)
    complete, summary = inspect(data, report, external=external)
    output.mkdir(parents=True, exist_ok=False)
    for name, window in complete.items():
        subset = dict(report, windows={name: window}, requests=54, verified=54)
        target = output/(name+".json")
        target.write_text(json.dumps(subset, indent=2, allow_nan=False)+"\n", encoding="utf-8", newline="\n")
        summary.setdefault("complete_panel_sha256", {})[name] = _sha256(target)
    (output/"coverage.json").write_text(json.dumps(summary, indent=2, allow_nan=False)+"\n",
                                        encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--attempts", type=int, default=2)
    parser.add_argument("--external", action="store_true")
    run(**vars(parser.parse_args()))
