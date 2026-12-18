"""Cross-check the daily G04 ledgers and the fixed full-horizon baseline."""

import argparse
import json
from math import fsum
import re

import numpy as np

from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256
from scripts.hydro_ledger import TOL, check, require
from scripts.hydro_reference import BENCH, PIN, ROOT, evidence


REPORT = BENCH/"hydro-reference-v1.json"
REPORT_SHA = "59aba805b8c1d4a4f03d3e974959cec571ddb651fa1f8d995d76a81dd2900d8d"
GAPS = ("power_gap_mwh", "inherited_stock_gap_mwh", "minimum_stock_gap_mwh", "unresolved_mwh")


def reference():
    _, review, hours, _ = evidence()
    report = verified(REPORT, REPORT_SHA)
    require(report["plan_sha256"] == PIN and report["control_sha256"] == review["archive_sha256"]
            and report["quarters"] == review["quarters"] and report["errors"]["artificial_mwh"] == 0
            and max(report["errors"].values()) < TOL, "Unverified reference physics")
    check("baseline", abs(report["unserved_mwh"]-review["unserved_mwh"]),
          abs(report["threshold_mwh"]*2-review["unserved_mwh"]))
    require(set(report["areas"]) == set(hours["regions"]) and len(report["storage"]) == review["storage_units"],
            "Incomplete geography or storage")
    for key, row in report["areas"].items():
        old = hours["regions"][key]["control"]
        require(row["shortage_hours"] == old["duration_h"] and abs(row["unmet_mwh"]-old["mwh"]) <= .00051,
                "Unmatched area totals")
        check("reported partition", abs(sum(row[name] for name in GAPS)-row["unmet_mwh"]))
    for label in ("annual", "seasonal"):
        periods = report[label].values()
        require(sum(p["days"] for p in periods) == review["windows"]
                and sum(p["system_hours"] for p in periods) == report["system_hours"], "Time aggregation error")
        check("energy aggregation", abs(sum(p["unmet_mwh"] for p in periods)-review["unserved_mwh"]))
    return report


def verify(name):
    report = reference()
    plan, _, _, _ = evidence()
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,40}", name), "Unsafe folder name")
    folder = ROOT/name
    require(json.loads((folder/"report.json").read_bytes()) == report, "Changed report")
    days = np.arange(np.datetime64("2026-12-03T23:00"), np.datetime64("2050-12-31T23:00"), np.timedelta64(1, "D"))
    errors = {}
    for filename, key in report["exports"].items():
        require(_sha256(folder/filename) == key, "Different daily archive")
        with np.load(folder/filename, allow_pickle=False) as data:
            identifiers = data["identifiers"].tolist()
            require(np.array_equal(np.array([s.removesuffix("Z") for s in data["start_utc"]], dtype="datetime64[m]"),
                                   days), "Broken day sequence")
            group = report["areas" if filename == "energy.npz" else "storage"]
            require(len(identifiers) == len(group) and set(identifiers) == set(group), "Missing ledger columns")
            d = {k: data[k] for k in data.files if k not in ("identifiers", "start_utc")}
        require(all(a.shape == (plan["windows"], len(group)) and np.isfinite(a).all() for a in d.values()),
                "Invalid daily values")
        if filename == "energy.npz":
            gap = sum(d[k] for k in GAPS)
            errors["power_mwh"] = check("daily balance", abs(d["demand_mwh"]-d["generated_mwh"]-d["imports_mwh"]
                                                          -d["net_storage_mwh"]-d["unmet_mwh"]),
                                        abs(gap-d["unmet_mwh"]), abs(d["imports_mwh"].sum(axis=1)))
            for k, a in d.items():
                # Avoid accumulation error when summing billions of MWh down long strided columns.
                totals = a.max(axis=0) if k == "peak_unserved_mw" else np.array([fsum(col) for col in a.T])
                check(k, abs(totals-[group[i][k] for i in identifiers]))
        else:
            errors["water_mwh"] = check("daily water", abs(d["opening_mwh"]+d["natural_inflow_mwh"]
                                             +d["stored_charge_mwh"]-d["release_mwh"]-d["spill_mwh"]-d["closing_mwh"]))
            errors["handoff_mwh"] = check("daily carryover", abs(d["opening_mwh"][1:]-d["closing_mwh"][:-1]))
    print("G04 reference verified", name, errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    verify(parser.parse_args().name)
