"""Cross-check the G04 full-run ledgers and prepare the local engineering receipt for G05."""

import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
from time import perf_counter

import numpy as np

from euroenergy.closed_loop_hours import check_index
from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.hydro_chronology import BOUND, bound_totals
from scripts.hydro_decision import audit_identity, decision, reconcile, regional_seasons
from scripts.hydro_dispatch import metadata
from scripts.hydro_displacement import explain
from scripts.hydro_episodes import fingerprint
from scripts.hydro_ledger import TOL, check, require
from scripts.hydro_reference import ARCHIVE, CONFIG, ROOT as REFERENCE, control, evidence, summarize
from scripts.hydro_replay import LOCK as REPLAY_LOCK, inputs, location
from scripts.verify_hydro_reference import GAPS, REPORT_SHA, reference, verify


PLAN = Path("data/validation/hydro-handoff-v1.json")
SHA = "fb29ceb967c53df39e2356d650a591e3e1b9f317f8dd60de647c6a93d11e5ac1"
LOCK = PLAN.with_name("hydro-handoff-lock-v1.json")


def manifest():
    plan = verified(PLAN, SHA)
    require(fingerprint(REPLAY_LOCK) == plan["replay_lock"], "Different registered replay")
    return dict(schema_version=1, plan=SHA, primary=plan["replay_lock"], reference=REPORT_SHA,
                code={f.name: fingerprint(f) for f in (Path(__file__), Path("scripts/hydro_displacement.py"))})


def checked_table(folder, filename, report, ids, starts):
    path = folder/filename
    require(_sha256(path) == report["exports"][filename], "Changed private ledger")
    with np.load(path, allow_pickle=False) as data:
        require(data["identifiers"].tolist() == ids and data["start_utc"].tolist() == starts, "Different ledger keys")
        fields = {k: data[k] for k in data.files if k not in ("identifiers", "start_utc")}
    require(all(v.shape == (len(starts), len(ids)) and np.isfinite(v).all() for v in fields.values()),
            "Invalid daily shape or data")
    return fields


def daily_errors(water, areas):
    return dict(water_mwh=check("daily water", abs(water["opening_mwh"]+water["natural_inflow_mwh"]
                                                +water["stored_charge_mwh"]-water["release_mwh"]
                                                -water["spill_mwh"]-water["closing_mwh"])),
                continuity_mwh=check("day transition", abs(water["opening_mwh"][1:]-water["closing_mwh"][:-1])),
                nodal_mwh=check("daily energy", abs(areas["demand_mwh"]-areas["generated_mwh"]-areas["imports_mwh"]
                                                    -areas["net_storage_mwh"]-areas["unmet_mwh"]),
                                abs(areas["imports_mwh"].sum(axis=1))),
                partition_mwh=check("local bound", abs(sum(areas[k] for k in GAPS)-areas["unmet_mwh"])))


def ledgers(folder, book, plan, baseline, report):
    days = plan["windows"]
    first = datetime.fromisoformat(plan["start"])
    stamps = [first+timedelta(days=i) for i in range(days)]
    starts = [d.strftime("%Y-%m-%dT%H:%M:%SZ") for d in stamps]
    old = checked_table(REFERENCE/"baseline-01", "energy.npz", baseline, book.areas, starts)
    energy = checked_table(folder, "energy.npz", report, book.areas, starts)
    water = checked_table(folder, "water.npz", report, book.names, starts)
    residuals = daily_errors(water, energy)
    require(np.array_equal(old["demand_mwh"], energy["demand_mwh"]), "Changed demand")
    path = folder/"network.npz"
    require(_sha256(path) == report["exports"][path.name], "Different network file")
    with np.load(path, allow_pickle=False) as archive:
        require(archive["start_utc"].tolist() == starts and archive["identifiers"].tolist() == list(BOUND),
                "Different optimistic screen")
        hours = archive["system_hours"]
        require(hours.shape == (days,) and archive["peak_mw"].shape == (days,)
                and archive["peak_mw"].max() == report["peak_mw"], "Missing day or peak")
        for role, expected in (("control", baseline), ("challenge", report)):
            values = archive[role]
            require(values.shape == (days*96, 4) and np.isfinite(values).all(), "Incomplete network bounds")
            require(bound_totals(values, expected["unserved_mwh"]) == report["simultaneous_bound_mwh"][role],
                    "Different network attribution")
    recalculated = summarize(energy, water, book, hours, [d+timedelta(hours=1) for d in stamps])
    require(all(report[k] == value for k, value in recalculated.items()), "Different area, asset or time aggregation")
    return old, energy, hours, residuals


def selected_paths(root, handoff, plan, primary, summary, review, files):
    expected = decision(review["unserved_mwh"], summary["market_unserved_mwh"], plan["threshold_mwh"])
    require(primary == expected and handoff["goal"] == "G05" and handoff["activated"] is False,
            "Decision differs from the frozen rule")
    revised = expected["selected"] == "challenge"
    dispatch, config = (root/"dispatch", root/"scenario.json") if revised else (ARCHIVE, CONFIG)
    require(handoff["dispatch"] == dispatch.as_posix() and handoff["inputs"] == config.as_posix()
            and handoff["configuration"] == (summary["scenario_sha256"] if revised else review["scenario_sha256"])
            and handoff["archive"] == (files["scenario_windows.zip"] if revised else review["archive_sha256"])
            and handoff["index"] == (files["window_index.csv"] if revised else review["index_sha256"])
            and all(plan[k] == handoff[k] for k in ("start", "end_exclusive", "quarters")), "Incorrect G05 paths")


def collect(name, audit_name, pairs, output):
    plan, root, files = inputs(name)
    native, folder = root/"audits"/audit_name, root/"accounting"/pairs
    costs = {k: json.loads((p/"cost.json").read_bytes()) for k, p in
             (("dispatch", root), ("native", native), ("paired", folder))}
    require(all(c["completed"] and c["purchases_eur"] == c["external_requests"] == 0 for c in costs.values()),
            "Incomplete primary work")
    verify("baseline-01")
    _, review, _, _ = evidence()
    baseline = reference()
    source, book = control(review)
    audit, summary = audit_identity(root, native, plan, files, source, book, review)
    for path in (ARCHIVE, root/"dispatch"):
        check_index(path/"window_index.csv", plan["windows"])
    result = json.loads((folder/"result.json").read_bytes())
    original = result["manifest"]
    require(original == json.loads((folder/"manifest.json").read_bytes()) and original["lock"] == fingerprint(REPLAY_LOCK)
            and original["result_files"] == files and original["audit"] == _sha256(native/"audit.json")
            and original["control"] == review["archive_sha256"], "Unmatched paired receipt")
    report = result["candidate"]
    require(report["control_hard_inputs_sha256"] == baseline["hard_inputs_sha256"] and
            max(report["errors"].values()) <= TOL and report["errors"]["artificial_mwh"] == 0,
            "Changed hard input or failed balance")
    old, candidate, hours, errors = ledgers(folder, book, plan, baseline, report)
    metrics = reconcile(report, baseline, summary, audit, book, plan)
    metrics["regional_seasons"] = regional_seasons(folder)
    require(metrics == result["changes"], "Different aggregate displacement")
    selected_paths(root, result["handoff"], plan, result["decision"], summary, review, files)
    trace = explain(ARCHIVE/"scenario_windows.zip", root/"dispatch"/"scenario_windows.zip", output,
                    metadata(), old, candidate, hours, report["areas"])
    shift = trace["offsets"]
    check("unmatched change", abs(shift["net_increase_mwh"]+result["decision"]["saved_mwh"]),
          abs(shift["gross_higher_mwh"]-metrics["gross_higher_mwh"]),
          abs(shift["gross_lower_mwh"]-metrics["gross_lower_mwh"]))
    roles = dict(control=dict(configuration=review["scenario_sha256"], archive=review["archive_sha256"],
                              index=review["index_sha256"], summary=review["summary_sha256"],
                              errors=baseline["errors"], system_hours=baseline["system_hours"]),
                 challenge=dict(configuration=summary["scenario_sha256"], archive=files["scenario_windows.zip"],
                                index=files["window_index.csv"], summary=files["summary.json"],
                                errors=report["errors"], system_hours=report["system_hours"]))
    return dict(schema_version=1, lock=fingerprint(LOCK), source=REPORT_SHA, roles=roles,
                native_sha256=original["audit"], exports=report["exports"],
                primary_sha256=_sha256(folder/"result.json"), decision=result["decision"],
                handoff=result["handoff"], coverage=dict(quarters=plan["quarters"], days=plan["windows"],
                areas=len(book.areas), stores=len(book.names), missing=0),
                daily_maximum_residuals=errors, costs=costs, trace=trace)


def run(name, audit_name, pairs, attempt):
    require(all(re.fullmatch("[a-z0-9][a-z0-9-]{0,40}", k) for k in (audit_name, pairs, attempt)),
            "Invalid audit name")
    require(manifest() == json.loads(LOCK.read_bytes()), "Unregistered verification")
    output = location(name)/"handoff"/attempt
    output.mkdir(exist_ok=False, parents=True)
    begun = perf_counter()
    timing = dict(completed=False, external_requests=0, purchases_eur=0)
    try:
        receipt = collect(name, audit_name, pairs, output)
        write(output/"handoff.json", receipt)
        require(receipt == json.loads((output/"handoff.json").read_bytes()), "Receipt changed on export")
        print("Verified G04 handoff", _sha256(output/"handoff.json"))
        timing["completed"] = True
    except Exception as exc:
        timing.update(error=str(exc), kind=type(exc).__name__)
        raise
    finally:
        timing["seconds"] = round(perf_counter()-begun, 3)
        write(output/"cost.json", timing)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("name", "audit_name", "pairs", "attempt"):
        parser.add_argument(key)
    run(**vars(parser.parse_args()))
