"""Assemble G02 historical evidence for lock review. No trial labels, requests or model approval."""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import platform

import numpy as np
import pandas as pd
import scipy

from euroenergy.routing_inventory import verified
from euroenergy.validation_archive import write
from scripts.formation_calendar import CONTROL, analyze
from scripts.formation_development import file_digest
from scripts.formation_inputs import BASE, WEEKS
from scripts.formation_plan import digest, registered
from scripts.formation_reproduction import CHOICE, FROZEN, nomination, verify_trees
from scripts.formation_selection import read
from scripts.register_validation import design, stamp
from scripts.validation_controls import development_window
from scripts.verify_foundation import BENCH, require


EXPOSURE = "66e4a92405f8c017c64a53376bd54dd3cb17f29ab42892709078e4b7c97268b4"
REPRODUCTION = "7703dff0b2bdd1f356d3c648b33f66d48eb96a2590a861edb2c689c2dbbc2968"
CALENDAR = "dfdc34bf9eebab914ef2c25351d929de139dd67b46a87887b23eca6c9c11f1a1"
MODEL_KEYS = {"national": "national-eur", "joint": "joint", "candidate": CHOICE}


def calendar_disposition(spec, checked, *, exposed, lock_time=None):
    """Classify timing only. A supplied timestamp cannot establish an approved lock."""
    checked = stamp(checked)
    deadline = stamp(spec["lock"]["before_utc"])
    require(type(exposed) is bool, "Unknown exposure flag")
    if exposed:
        return "new_dates_required_exposure"
    if lock_time is None:
        return "new_dates_required_missing_lock" if checked >= deadline else "pending_before_deadline"
    locked = stamp(lock_time)
    require(locked <= checked, "Lock timestamp in the future")
    return "new_dates_required_late_lock" if locked >= deadline else "timing_only_requires_review"


def checked_windows(baseline, record, reconstruction, runs):
    spec = design()
    require(set(record["windows"]) == set(reconstruction["weeks"]) == set(WEEKS) == set(runs),
            "Different historical windows")
    results = {}
    for key in WEEKS:
        row = baseline["windows"][key]
        development_window(row["calibration_start"], row["end_exclusive"], spec)
        replica = reconstruction["weeks"][key]
        current = record["windows"][key]
        require(current["comparison_sha256"] == row["comparison_sha256"]
                and stamp(replica["start"]) == stamp(row["calibration_start"])
                and stamp(replica["end_exclusive"]) == stamp(row["start"])
                and replica["prior_cells"] == 5*672 and replica["quarters"] == 672,
                "Different input lineage")
        source = runs[key]
        candidate = source[CHOICE]
        require(replica["aggregate_input_sha256"] == current["selected_input_sha256"] == candidate["input_sha256"]
                and replica["scores_sha256"] == digest({k: candidate[k] for k in replica["checked_sections"]}),
                "Different reconstructed candidate")
        results[key] = dict(role=current["role"], calibration_start=row["calibration_start"],
                            start=row["start"], end_exclusive=row["end_exclusive"],
                            market_manifest_sha256=row["manifest_sha256"],
                            comparison_sha256=row["comparison_sha256"], native_prices_sha256=replica["native_price_sha256"],
                            prior_norwegian_prices_sha256=replica["ordered_values_sha256"],
                            inputs={role: source[model]["input_sha256"] for role, model in MODEL_KEYS.items()})
    return results


def describe_models(spec, plan, trees, windows, environment):
    """Only existing evidence is fingerprinted. Missing lock artifacts remain null."""
    reference = verified(Path("data/independent-replay-2026.json"), CONTROL)
    fields = spec["lock"]["required_per_candidate"]
    models, declarations = {}, {}
    for role in spec["lock"]["roles"]:
        values = dict.fromkeys(fields)
        if role in MODEL_KEYS:
            candidate = role == "candidate"
            tree = trees["candidate" if candidate else "controls"]
            config = dict(reference_sha256=CONTROL, control_case="national-eur" if role == "national" else "joint",
                          change=plan["alternatives"][CHOICE] if candidate else None,
                          change_sha256=plan["configuration_sha256"][CHOICE] if candidate else None)
            weights = dict(fitted_weights=False, scope="Historical reconstruction only",
                           basis="Deterministic market clearing with archived parameters and lagged input rules")
            declarations[role] = dict(configuration=config, weights=weights)
            values.update(git_tree=tree["source_sha256"], configuration=digest(config), weights=digest(weights),
                          training_manifest=digest(windows), environment=digest(environment))
        require(set(values) == set(fields), "Unknown lock field")
        models[role] = dict(historical_references=values, missing=[k for k, v in values.items() if v is None],
                            locked=False)
    return models, declarations


def build(base, at_utc):
    spec, record = design(), nomination()
    roster = verified(BENCH/"validation-exposure-v1.json", EXPOSURE)
    require(roster["design_sha256"] == record["design_sha256"] and not roster["candidate_lock_complete"]
            and not roster["scoring_enabled"], "Different G01 registration snapshot")
    baseline = verified(BENCH/"validation-baseline-v1.json", spec["baseline_sha256"])
    reconstruction = verified(base/"reproduction-01.json", REPRODUCTION)
    trees = verify_trees(record)
    require(reconstruction["nomination_sha256"] == FROZEN and reconstruction["source_trees"] == trees
            and not reconstruction["trial_eligible"], "Different historical reconstruction")
    calendar = verified(base/"calendar-01.json", CALENDAR)
    require(calendar == analyze(), "Changed component calendar")
    for path, fingerprint in record["private_sha256"].items():
        require(file_digest(base/path) == fingerprint, f"Changed local evidence {path}")
    sensitivity = verified(base/"power-01.json", record["private_sha256"]["power-01.json"])
    require(sensitivity["development_choice"] == CHOICE and not sensitivity["trial_eligible"]
            and sensitivity["sensitivity"]["status"] == "inconclusive", "Different power evidence")
    plan, runs, completed = read(base/"development-02", base/"panel-01.json")
    require(completed == record["source"] and plan == registered(), "Different experiment")
    run = verified(base/"development-02/run.json", completed["manifest_sha256"])
    environment = dict(python=platform.python_version(), numpy=np.__version__, pandas=pd.__version__, scipy=scipy.__version__)
    require(all(run[k] == v for k, v in environment.items()), "Different historical solver environment")
    windows = checked_windows(baseline, record, reconstruction, runs)
    models, declarations = describe_models(spec, plan, trees, windows, environment)
    disposition = calendar_disposition(spec, at_utc, exposed=roster["fresh_labels_read"] > 0)
    return dict(schema_version=1, use="historical_evidence_for_review_only", as_of_utc=at_utc,
                calendar_disposition=disposition, scoring_enabled=False, access_authorized=False,
                all_entrant_lock=False, buyer_approved=spec["buyer_approved"], target_status=spec["targets"]["status"],
                provisional_zone=spec["provisional_site_zone"], power_status=sensitivity["sensitivity"]["status"],
                lock_before_utc=spec["lock"]["before_utc"], design_sha256=record["design_sha256"],
                access_inventory_sha256=EXPOSURE, access_history_independently_certified=False,
                historical_sources_verified_for_trial=False, first_prior_input_utc=min(
                    v["prior_start_utc"] for v in calendar["weeks"].values()),
                last_evidence_deadline_utc=max(v["evidence_deadline_utc"] for v in calendar["weeks"].values()),
                source_windows_sha256=calendar["source_windows_sha256"], component_calendar_sha256=CALENDAR,
                price_rule=calendar["price_rule"], prior_price_role_confirmed=calendar["prior_price_role_confirmed"],
                planned_cells=calendar["planned_cells"], candidate_reproduction_sha256=REPRODUCTION,
                nomination_sha256=FROZEN, trial_blocks_verified=0, models=models, declarations=declarations,
                source_trees={k: {a: b for a, b in v.items() if a != "files"} | {"python_files": len(v["files"])}
                              for k, v in trees.items()},
                environment=environment, historical_windows=windows, incumbent_retained=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=BASE/"g02")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = build(args.base, datetime.now(timezone.utc).isoformat(timespec="seconds"))
    args.output.parent.mkdir(exist_ok=True, parents=True)
    write(args.output, result)
    print(result["calendar_disposition"], result["target_status"], "trial scoring disabled")
