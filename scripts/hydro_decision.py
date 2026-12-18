"""Audit matched G04 full runs, quantify displacements, and prepare the engineering-only G05 decision."""

import argparse
import csv
from datetime import datetime, timedelta
import json
from math import fsum
from pathlib import Path
import re
from time import perf_counter

import numpy as np

from euroenergy.scenario_audit import METRICS
from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.hydro_chronology import scan
from scripts.hydro_episodes import fingerprint, locked
from scripts.hydro_floor import read_floor
from scripts.hydro_ledger import TOL, check, require
from scripts.hydro_reference import ARCHIVE, CONFIG, ROOT as REFERENCE, control, evidence
from scripts.hydro_replay import LOCK, inputs
from scripts.verify_hydro_reference import GAPS, reference, verify


def audit_identity(root, audit_root, plan, files, source, book, review):
    require(json.loads((audit_root/"cost.json").read_bytes())["completed"], "Missing native audit")
    audit = json.loads((audit_root/"audit.json").read_bytes())
    summary = json.loads((root/"dispatch"/"summary.json").read_bytes())
    fields = ("study", "start", "end_exclusive", "intervals", "areas", "offers", "storage_units", "corridors",
              "lookahead_hours", "commit_hours", "solved_windows", "exact_repeated_windows", "export_format",
              "variants", "fixed_schedule_relief_mw", "dated_storage_limits", "interpolated_storage_between_phases",
              "dated_energy_limit_clock", "signed_market_demand", "demand_response_daily_clock")
    require(all(summary[k] == source[k] for k in fields), "Different scenario assumptions")
    require(summary["planning_assignment"] == audit["planning_assignment"] == review["assignment"]
            and audit["archive_sha256"] == files["scenario_windows.zip"]
            and audit["index_sha256"] == files["window_index.csv"]
            and audit["configuration_sha256"] == summary["scenario_sha256"] == _sha256(root/"scenario.json")
            and audit["areas"] == len(book.areas) and audit["storage_units"] == len(book.names)
            and audit["quarters"] == plan["quarters"] and audit["committed_windows"] == plan["windows"]
            and audit["start"] == plan["start"] and audit["end_exclusive"] == plan["end_exclusive"],
            "Different audit coverage, assignment or archive")
    require(all(abs(audit[k]) <= TOL for k in METRICS) and not any(audit["market_artificial_mwh"].values())
            and summary["market_artificial_balance_intervals"] == 0, "Failed physical audit")
    return audit, summary


def decision(source, trial, threshold):
    """The predeclared performance test is inclusive, on raw chronological MWh."""
    require(np.isfinite(source) and np.isfinite(trial) and source > 0 and trial >= 0 and threshold == source/2,
            "Invalid denominator")
    passed = trial <= threshold
    return dict(control_mwh=source, challenge_mwh=trial, threshold_mwh=threshold, saved_mwh=source-trial,
                improvement_fraction=(source-trial)/source, met=passed,
                selected="challenge" if passed else "control", qualification="pending",
                scope="planning engineering only")


def periods(base, trial):
    output = {}
    for series in ("annual", "seasonal"):
        old, new = base[series], trial[series]
        require(set(old) == set(new), "Unmatched time coverage")
        results = output[series] = {}
        for key in old:
            require(old[key]["days"] == new[key]["days"], "Missing dates")
            gain = old[key]["unmet_mwh"]-new[key]["unmet_mwh"]
            row = results[key] = dict(saved_mwh=gain, hours_change=new[key]["system_hours"]-old[key]["system_hours"])
            if series == "annual" and old[key]["days"] >= 365:
                remaining = base["unserved_mwh"]-old[key]["unmet_mwh"]
                require(remaining > 0, "No remaining years")
                row["leave_year_out_improvement_fraction"] = (remaining-trial["unserved_mwh"]+new[key]["unmet_mwh"])/remaining
    return output


def regional_seasons(output):
    with np.load(output/"energy.npz", allow_pickle=False) as fresh, np.load(
            REFERENCE/"baseline-01"/"energy.npz", allow_pickle=False) as old:
        require(all(np.array_equal(fresh[k], old[k]) for k in ("identifiers", "start_utc", "demand_mwh")),
                "Different regions, clock or serving obligations")
        areas = fresh["identifiers"].tolist()
        dates = [datetime.fromisoformat(d)+timedelta(hours=1) for d in fresh["start_utc"]]
        groups = np.array(["DJF MAM JJA SON".split()[(d.month%12)//3] for d in dates])
        delta = fresh["unmet_mwh"]-old["unmet_mwh"]
        hours = fresh["shortage_hours"]-old["shortage_hours"]
        return {key: {k: dict(increase_mwh=float(x), hours_change=float(y))
                      for k, x, y in zip(areas, delta[groups == key].sum(axis=0),
                                         hours[groups == key].sum(axis=0), strict=True)}
                for key in sorted(set(groups))}


def reconcile(report, baseline, summary, audit, book, plan):
    require(report["quarters"] == plan["quarters"] and set(report["areas"]) == set(baseline["areas"]) and
            set(report["storage"]) == set(baseline["storage"]), "Unmatched audit ledger")
    check("total unmet", abs(report["unserved_mwh"]-audit["market_unserved_mwh"]),
          abs(report["unserved_mwh"]-summary["market_unserved_mwh"]))
    check("roundoff maximum", abs(report["roundoff"]["challenge_max_mwh"]-summary["max_storage_bound_roundoff_mwh"]))
    deltas = []
    for key, row in report["areas"].items():
        old = baseline["areas"][key]
        check("regional attribution", abs(row["unmet_mwh"]-fsum(row[k] for k in GAPS)))
        require(row["demand_mwh"] == old["demand_mwh"], "Changed area demand")
        deltas.append(row["unmet_mwh"]-old["unmet_mwh"])
    gross = [fsum(row[k+"_unmet_mwh"] for row in report["areas"].values()) for k in ("higher", "lower")]
    difference = report["unserved_mwh"]-baseline["unserved_mwh"]
    check("gross change", abs(fsum(deltas)-difference), abs(fsum(gross)-difference))
    draw = {}
    for i, key in enumerate(book.names):
        row, old = report["storage"][key], baseline["storage"][key]
        check("closing stock", abs(row["closing_mwh"]-summary["end_storage_mwh"][key]))
        require(row["opening_mwh"] == old["opening_mwh"] and row["natural_inflow_mwh"] == old["natural_inflow_mwh"],
                "Changed water endowment")
        draw[key] = float(max(0., old["closing_mwh"]-row["closing_mwh"])*book.discharge_efficiency[i])
    return dict(gross_higher_mwh=gross[0], gross_lower_mwh=-gross[1],
                regional_higher_mwh=fsum(x for x in deltas if x > 0),
                regional_lower_mwh=-fsum(x for x in deltas if x < 0),
                areas_worse=sum(x > TOL for x in deltas), areas_better=sum(x < -TOL for x in deltas),
                terminal_depletion_mwh=fsum(draw.values()), by_store_deliverable_depletion_mwh=draw,
                system_hours_change=report["system_hours"]-baseline["system_hours"],
                period_differences=periods(baseline, report))


def run(name, audit_name, attempt):
    require(all(re.fullmatch("[a-z0-9][a-z0-9-]{0,40}", v) for v in (audit_name, attempt)), "Invalid run name")
    plan, root, files = inputs(name)
    audit_root = root/"audits"/audit_name
    output = root/"accounting"/attempt
    output.mkdir(exist_ok=False, parents=True)
    begun = perf_counter()
    timing = dict(completed=False, purchases_eur=0, external_requests=0)
    try:
        verify("baseline-01")
        base_plan, review, _, _ = evidence()
        baseline = reference()
        source, book = control(review)
        floor = read_floor("reserve-01", locked()["reserve_sha256"], review, book)
        audit, summary = audit_identity(root, audit_root, plan, files, source, book, review)
        with (root/"dispatch"/"window_index.csv").open(newline="", encoding="utf-8") as f:
            rows = csv.reader(f)
            require(next(rows) == ["utc_start", "intervals", "window"], "Wrong archive index")
            rows = list(rows)
        manifest = dict(schema_version=1, lock=fingerprint(LOCK), result_files=files,
                        audit=_sha256(audit_root/"audit.json"), control=review["archive_sha256"],
                        code={n: fingerprint(Path("scripts")/n) for n in ("hydro_chronology.py", "hydro_decision.py")})
        write(output/"manifest.json", manifest)
        report = scan(root, base_plan, book, floor, rows, baseline, output)
        metrics = reconcile(report, baseline, summary, audit, book, plan)
        metrics["regional_seasons"] = regional_seasons(output)
        result = decision(plan["baseline_mwh"], summary["market_unserved_mwh"], plan["threshold_mwh"])
        selected = root/"dispatch" if result["selected"] == "challenge" else ARCHIVE
        selected_config = summary if selected != ARCHIVE else source
        handoff = dict(goal="G05", activated=False, dispatch=selected.as_posix(),
                       inputs=((root/"scenario.json") if selected != ARCHIVE else CONFIG).as_posix(),
                       configuration=selected_config["scenario_sha256"],
                       archive=_sha256(selected/"scenario_windows.zip"), index=_sha256(selected/"window_index.csv"),
                       start=plan["start"], end_exclusive=plan["end_exclusive"], quarters=plan["quarters"])
        write(output/"result.json", dict(manifest=manifest, candidate=report, changes=metrics, decision=result,
                                         handoff=handoff))
        timing["completed"] = True
        print("Verified", result["selected"], _sha256(output/"result.json"))
    except Exception as exc:
        timing.update(error=str(exc), kind=type(exc).__name__)
        raise
    finally:
        timing["seconds"] = round(perf_counter()-begun, 3)
        write(output/"cost.json", timing)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("audit_name")
    parser.add_argument("attempt")
    run(**vars(parser.parse_args()))
