"""Confirm G04 aggregate reports, the restored prefix and the exact local G05 chronology."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from math import fsum
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.hydro_decision import audit_identity, decision
from scripts.hydro_dispatch import Replay, carried, metadata, previous_usage
from scripts.hydro_displacement import SIGNS, SOURCES
from scripts.hydro_episodes import fingerprint
from scripts.hydro_handoff import LOCK as SIGNOFF, manifest, selected_paths
from scripts.hydro_ledger import TOL, check, require
from scripts.hydro_recovery import LOCK as RECOVERY
from scripts.hydro_reference import BENCH, control, evidence
from scripts.hydro_replay import LOCK, inputs, location
from scripts.verify_hydro_guidance import read
from scripts.verify_hydro_reference import reference


RESULT = BENCH/"hydro-replay-v1.json"
HANDOFF = BENCH/"hydro-handoff-v1.json"
SCORECARD = BENCH/"hydro-scorecard-v1.json"


def load(path):
    return json.loads(path.read_bytes())


def prefix_digest(file, length):
    digest = sha256()
    with file.open("rb") as f:
        while length > 0:
            chunk = f.read(min(length, 1024*1024))
            require(chunk, "Truncated recovery prefix")
            digest.update(chunk)
            length -= len(chunk)
    return digest.hexdigest()


def verify_resume(root):
    source = location("recovery-01")
    origin = load(RECOVERY)
    record = load(root/"recovery.json")
    require(record["source"] == source.name and record["lock"] == fingerprint(RECOVERY)
            and record["checkpoint"] == origin["checkpoint"] == _sha256(source/"checkpoint.json")
            and record["checkpoint"] == load(root/"manifest.json")["checkpoint"], "Wrong restored state")
    checkpoint = load(source/"checkpoint.json")
    progress = checkpoint["progress"]
    count = progress["solved"]
    require(all(digest == _sha256(source/k) for k, digest in checkpoint["sha256"].items())
            and count == origin["history"][0]["committed_days"] and progress["offset"] == count*96
            and (root/"dispatch/window_index.csv").read_bytes().startswith((source/"window_index.csv").read_bytes()),
            "Different indexed prefix")
    before, after = source/"scenario_windows.zip", root/"dispatch/scenario_windows.zip"
    with ZipFile(before) as prefix, ZipFile(after) as full:
        position = full.getinfo(f"windows/{count+1}.npz").header_offset
        digest = prefix_digest(before, position)
        require(prefix.namelist() == full.namelist()[:count] and prefix.start_dir == position
                and digest == prefix_digest(after, position), "Changed committed windows")
        with np.load(BytesIO(full.read(f"windows/{count}.npz")), allow_pickle=False) as a, np.load(
                BytesIO(full.read(f"windows/{count+1}.npz")), allow_pickle=False) as b:
            initial = carried(a["energy"][95], a["maximum_energy_mwh"][95])
            require(np.array_equal(initial, progress["initial"]) and np.array_equal(initial, b["initial_mwh"]),
                    "Changed boundary water")
            start = pd.Timestamp(checkpoint["settings"]["start"])
            date = start+pd.Timedelta(days=count)
            _, labels, _, caps = Replay(metadata(), read("curves-02"), start).inputs(date)
            used = previous_usage(a, caps.get(labels[0], {}))
            require(used == {int(k): v for k, v in progress["used_daily_weighted_hours"].items()},
                    "Different boundary demand-response usage")
    return dict(matched_prefix_bytes=position, prefix_sha256=digest, matched_days=count, resumed_utc=date.isoformat(),
                storage_states=len(initial), weighted_budgets=len(used), receipt=record)


def verify_aggregates(result, handoff):
    base = reference()
    trial = result["candidate"]
    require(handoff["source"] == fingerprint(BENCH/"hydro-reference-v1.json")
            and handoff["decision"] == result["decision"] and handoff["handoff"] == result["handoff"]
            and result["manifest"]["lock"] == fingerprint(LOCK) and handoff["lock"] == fingerprint(SIGNOFF)
            and handoff["coverage"] == dict(quarters=844224, days=8794, areas=120, stores=141, missing=0),
            "Different study, decision or coverage")
    actual = result["decision"]
    require(actual == decision(load(LOCK)["sources"]["unserved_mwh"], actual["challenge_mwh"], base["threshold_mwh"])
            and trial["quarters"] == 844224 and handoff["handoff"]["activated"] is False
            and max(trial["errors"].values()) <= TOL and trial["errors"]["artificial_mwh"] == 0,
            "Unverified performance or physical accounting")
    areas = handoff["trace"]["regional"]
    require(areas.keys() == base["areas"].keys() == trial["areas"].keys() and
            base["storage"].keys() == trial["storage"].keys(), "Incomplete geography or storage")
    for book in (base, trial):
        for item in book["storage"].values():
            check("whole-period water", abs(fsum([item["opening_mwh"], item["natural_inflow_mwh"],
                  item["stored_charge_mwh"], -item["release_mwh"], -item["spill_mwh"], -item["closing_mwh"]])))
        for item in book["areas"].values():
            check("whole-period power", abs(fsum([item["demand_mwh"], -item["generated_mwh"], -item["imports_mwh"],
                  -item["net_storage_mwh"], -item["unmet_mwh"]])))
        check("internal imports", abs(fsum(a["imports_mwh"] for a in book["areas"].values())))
        for series in ("annual", "seasonal"):
            totals = book[series].values()
            require(sum(r["days"] for r in totals) == 8794 and sum(r["system_hours"] for r in totals)
                    == book["system_hours"], "Incomplete duration")
            check("period totals", abs(fsum(r["unmet_mwh"] for r in totals)-book["unserved_mwh"]))
    for area, directions in areas.items():
        require(set(directions) == set(SIGNS) and trial["areas"][area]["demand_mwh"]
                == base["areas"][area]["demand_mwh"], "Missing direction or changed demand")
        check("reported area change", abs(sum(d["change_mwh"] for d in directions.values())
                                         -trial["areas"][area]["unmet_mwh"]+base["areas"][area]["unmet_mwh"]))
        for sign, row in directions.items():
            require(set(row["contributions_mwh"]) == set(SOURCES), "Missing supply component")
            check("signed total", abs(row["change_mwh"]-trial["areas"][area][sign+"_unmet_mwh"]),
                  abs(fsum(v for by_asset in row["contributions_mwh"].values()
                           for v in by_asset.values())-row["change_mwh"]))
            for kind, by_asset in row["contributions_mwh"].items():
                check("named contributors", abs(fsum(by_asset.values())-trial["areas"][area][f"{sign}_{kind}_mwh"]))
    shift = handoff["trace"]["offsets"]
    common = shift["offset_same_quarter_mwh"]+shift["offset_across_quarters_mwh"]
    check("unserved totals", abs(actual["challenge_mwh"]-trial["unserved_mwh"]),
          abs(actual["saved_mwh"]+shift["net_increase_mwh"]),
          abs(min(shift["gross_lower_mwh"], shift["gross_higher_mwh"])-common))


def scorecard():
    plan, root, files = inputs("resumed-02")
    pairs, native, export = root/"accounting/pairs-01", root/"audits/native-01", root/"handoff/trace-01"
    result, handoff = load(pairs/"result.json"), load(export/"handoff.json")
    verify_aggregates(result, handoff)
    _, review, _, _ = evidence()
    source, book = control(review)
    audit, summary = audit_identity(root, native, plan, files, source, book, review)
    selected_paths(root, handoff["handoff"], plan, result["decision"], summary, review, files)
    require(manifest() == load(SIGNOFF) and handoff["primary_sha256"] == _sha256(pairs/"result.json")
            and handoff["native_sha256"] == _sha256(native/"audit.json")
            and handoff["trace"]["events_sha256"] == _sha256(export/"events.npz")
            and handoff["exports"] == result["candidate"]["exports"]
            and all(_sha256(pairs/k) == v for k, v in handoff["exports"].items()), "Private results changed")
    costs = {k: load(folder/"cost.json") for k, folder in (("dispatch", root), ("paired", pairs), ("native", native))}
    require(costs == handoff["costs"], "Different costs")
    costs["handoff"] = load(export/"cost.json")
    require(all(c["completed"] and c["purchases_eur"] == c["external_requests"] == 0 for c in costs.values()),
            "Incomplete delivery")
    prefix, interrupted = load(RECOVERY)["history"]
    total = sum(v["seconds"] for v in costs.values())+prefix["recovery_seconds"]+prefix["cumulative_solver_seconds"]
    record = dict(schema_version=1, scope="G04 planning engineering only", dispatch=root.as_posix(),
                  primary=handoff["primary_sha256"], trace=_sha256(export/"handoff.json"),
                  coverage=handoff["coverage"], decision=result["decision"], handoff=result["handoff"],
                  solver_seconds=summary["runtime_seconds"], completed_costs=costs,
                  failed_attempt_seconds=interrupted["cost"]["seconds"],
                  recovery_seconds=prefix["recovery_seconds"], prefix_seconds=prefix["cumulative_solver_seconds"],
                  recorded_replay_and_audit_seconds=total+interrupted["cost"]["seconds"],
                  restored=verify_resume(root), native=audit)
    return result, handoff, record


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", action="store_true", help="Write the original aggregate records once")
    args = parser.parse_args()
    reports = scorecard()
    for path, obj in zip((RESULT, HANDOFF, SCORECARD), reports, strict=True):
        if args.record and not path.exists():
            write(path, obj)
        require(load(path) == obj, f"Different G04 report {path.name}")
        print(path.name, fingerprint(path))
