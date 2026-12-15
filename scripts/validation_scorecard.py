"""Reproduce the v1 engineering scorecard from local archives. Never open a future outcome."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from importlib.metadata import version
import io
from pathlib import Path
import platform

from euroenergy.routing_inventory import verified
from euroenergy.validation_archive import ARCHIVE, PLAN_HASH, plan, write
from scripts.audit_validation_archive import audit
from scripts.rebuild_validation_baseline import BASELINE, rebuild
from scripts.register_validation import design, report
from scripts.validation_site import SITE_HASH, run as run_sites
from scripts.verify_foundation import BENCH, require, verify


DATA = Path("data/validation")
EXPOSURE = "66e4a92405f8c017c64a53376bd54dd3cb17f29ab42892709078e4b7c97268b4"
CAPTURES = "e14a2b5c574df04b33fea18821317f0f1a9512fe64b90ed517bae35c15aab703"
FIELDS = "d90c03fc4bfa7713751d43e01c8bcd4dd525b538158620cabb272c725277050e"
INCIDENTS = "821f33b7c16056b7278147ea1550231b8222742abe6c1097b1ea7f00bd0513fc"
SCHEDULES = "98d0c671f35048703fb7f8afb09fd46fc0699ad0541db7b08f124a42346f2919"
READERS = ("euroenergy/validation_archive.py", "euroenergy/european_evidence.py",
           "euroenergy/site_comparison.py", "euroenergy/prospective_prices.py",
           "euroenergy/independent_panel.py", "scripts/verify_european_dispatch.py",
           "scripts/verify_foundation.py", "scripts/rebuild_validation_baseline.py",
           "scripts/register_validation.py", "scripts/audit_validation_archive.py",
           "scripts/validation_controls.py", "scripts/validation_site.py", "scripts/validation_scorecard.py")


def normalized(path):
    return Path(path).read_bytes().replace(b"\r\n", b"\n")


def coverage(raw):
    require(sha256(raw).hexdigest() == FIELDS, "Different field inventory")
    records = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
    fields = {}
    for entry in records:
        require(set(entry) == {"field", "unit", "source", "status", "geography", "time_basis", "permitted_use"}
                and all(v and v.strip() for v in entry.values()) and entry["field"] not in fields,
                "Invalid or duplicate field")
        if entry["status"] in {"unverified", "unavailable", "not_provided", "not_agreed", "not_evaluated"}:
            require(entry["permitted_use"] == "blocked", "An unavailable field was authorized")
        fields[entry["field"]] = entry
    return dict(count=len(fields), by_use=dict(Counter(v["permitted_use"] for v in records)),
                blocked_fields=sorted(k for k, v in fields.items() if v["permitted_use"] == "blocked"))


def evidence():
    spec = design()
    control = verified(BENCH/"validation-baseline-v1.json", spec["baseline_sha256"])
    foundation = verify()
    require(control["baseline_commit"] == spec["control_commit"] == BASELINE
            and control["purpose"] == "regression_only" and len(control["builds"]) == 2,
            "Unverified control")
    exposures = verified(BENCH/"validation-exposure-v1.json", EXPOSURE)
    require(report() == exposures and not exposures["scoring_enabled"], "Exposure or lock changed")
    observations = verified(BENCH/"validation-captures-v1.json", CAPTURES)
    records = [r for cycle in observations["cycles"].values() for r in cycle["rows"].values()]
    require(len(records) == len({r["response_sha256"] for r in records}) == 16 and
            all(r["http_status"] == 200 and not r["eligible_for_prediction"]
                and r["operator_publication_utc"] is r["forecast_issue_utc"] is r["operator_revision_utc"] is None
                for r in records), "Unexpected coverage or inferred publication")
    site = verified(DATA/"site-v1.json", SITE_HASH)
    require(site["zone"] == spec["provisional_site_zone"] and site["designs"] == spec["designs"]
            and len(site["sites"]) == spec["sites"] and not site["investment_acceptance"]["annual_qualification"],
            "Site scope changed")
    incident = verified(DATA/"incidents-v1.json", INCIDENTS)
    schedules = verified(DATA/"source-windows-v1.json", SCHEDULES)
    require(len(schedules["scopes"]) == 8 and all(all(s.values()) for s in schedules["scopes"]),
            "Incomplete delivery windows")
    require(all(set(row) == {"dataset", "scope", "dates", "access", "impact", "alternative", "evidence"}
                and all(row.values()) and Path(row["evidence"].split("#")[0]).is_file()
                for row in incident["records"]), "Incomplete incident evidence")
    hashes = dict(registration=plan()["registration_sha256"], fields=FIELDS, incidents=INCIDENTS,
                  source_windows=SCHEDULES,
                  capture_plan=PLAN_HASH, captures=CAPTURES, sites=SITE_HASH, exposure=EXPOSURE,
                  baseline=spec["baseline_sha256"])
    return dict(schema_version=1, control_commit=BASELINE, manifest_sha256=hashes,
                source_windows=[s["key"] for s in schedules["scopes"]],
                reader_sha256={k: sha256(normalized(k)).hexdigest() for k in READERS},
                field_coverage=coverage(normalized(DATA/"fields-v1.csv")),
                incident_records=len(incident["records"]), protected_forecast=foundation["forecast"],
                study=dict(records=len(exposures["episodes"]), weeks=exposures["weeks"],
                           quarters_per_panel=exposures["quarters_per_panel"], scoring_enabled=False,
                           model_lock="pending_before_any_fresh_access", accuracy="unevaluated", promotion=False,
                           inference=spec["inference"], thresholds=spec["targets"]),
                commissioning=dict(cycles=len(observations["cycles"]), http_200=len(records),
                                   unique_intervals=observations["unique_native_intervals"],
                                   observed_curve_changes=sum(observations["observed_curve_change"].values()),
                                   original_vintages_verified=False),
                historical=dict(comparators=["national-eur", "joint"], purpose=control["purpose"],
                                development=control["development"], regression=control["regression"],
                                native_meters=control["physical_meters"]),
                investment=dict(zone=site["zone"], designs=site["designs"], scope=site["scope"],
                                illustrative_cases=sorted(site["cases"]), decision=site["investment_acceptance"],
                                recommendation=None),
                pilot_release=False, commercial_qualification=False)


def reproduce(output):
    """Use a fresh destination. A failed gate leaves no final scorecard."""
    require(not output.exists(), "Use a fresh output directory")
    result = evidence()
    require(audit(ARCHIVE) == verified(BENCH/"validation-captures-v1.json", CAPTURES),
            "Local receipts differ from frozen archive")
    output.mkdir(parents=True, exist_ok=False)
    site = run_sites(output/"private-site")
    require(all(v["intervals_checked"] == 4*672 for v in site["cases"].values())
            and sorted(site["cases"]) == result["investment"]["illustrative_cases"],
            "Incomplete site comparison")
    rebuild(output/"historical", Path("outputs/data-foundation"), Path("data"))
    baseline = verified(output/"historical"/"baseline.json", result["manifest_sha256"]["baseline"])
    require(result["historical"]["regression"] == baseline["regression"], "Different rebuilt sample")
    require(result["reader_sha256"] == {k: sha256(normalized(k)).hexdigest() for k in READERS},
            "Reader changed during audit")
    write(output/"environment.json", {"python": platform.python_version(),
                                     "packages": {k: version(k) for k in
                                                  ("numpy", "pandas", "scipy", "requests", "tzdata", "openpyxl")}})
    result["verified_local_checks"] = ["historical_rebuilds", "capture_integrity", "exposure_inventory",
                                        "site_energy_and_cashflows"]
    write(output/"scorecard.json", result)
    print("Local evidence reproduced. No fresh score, model promotion or release.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New private output directory")
    args = parser.parse_args()
    reproduce(args.output)
