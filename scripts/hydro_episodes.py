"""Run or verify G04 matched stress episodes with native transfer and stock evidence."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import platform
import re
from time import perf_counter
from zipfile import ZipFile

import numpy as np
import pandas as pd
import scipy

from euroenergy.chronological import DailyWeightedActivationLimit
from euroenergy.routing_inventory import verified
from euroenergy.scenario_run import WINDOW_FIELDS, _daily_activation_limits, _profile_clocks
from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.hydro_comparison import close_case, record, select
from scripts.hydro_dispatch import (
    ROLES, Replay, carried, committed, guidance, metadata, payload, previous_usage, verify_response,
)
from scripts.hydro_ledger import check, require
from scripts.hydro_floor import FLOOR, effective, read_floor, verify_floor
from scripts.hydro_reference import ARCHIVE, BASE, HARD, PIN, control, evidence
from scripts.hydro_transport import simultaneous
from scripts.verify_hydro_guidance import GUIDANCE_SHA, read
from scripts.verify_hydro_reference import REPORT_SHA, reference


PLAN = Path("data/validation/hydro-episodes-v2.json")
SHA = "cfdc0d9cb5d17b38072172e09b386c667a453057d7d58a8a32f22291a8eca56f"
LOCK = PLAN.with_name("hydro-episodes-lock-v2.json")
ROOT = BASE/"g04/episodes-v2"


def fingerprint(file):
    return sha256(file.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def manifest():
    plan = verified(PLAN, SHA)
    require(plan["baseline"] == REPORT_SHA and plan["guidance"] == GUIDANCE_SHA
            and set(plan["alternatives"]) == set(ROLES[1:]) and len(plan["windows"]) == 6, "Wrong experiment")
    source = [Path("scripts")/(name+".py") for name in (
        "hydro_episodes", "hydro_dispatch", "hydro_comparison", "hydro_transport", "hydro_reference",
        "hydro_ledger", "hydro_guidance", "hydro_floor", "verify_hydro_reference", "verify_hydro_guidance")]
    source.append(PLAN.with_name("hydro-reserve-v1.json"))
    source.extend(sorted(Path("euroenergy").glob("*.py")))
    return dict(schema_version=2, plan=SHA, control=PIN, guidance=GUIDANCE_SHA, ledger=REPORT_SHA,
                code={f.as_posix(): fingerprint(f) for f in source}, python=platform.python_version(),
                numpy=np.__version__, scipy=scipy.__version__, pandas=pd.__version__)


def locked():
    require(manifest() == json.loads(LOCK.read_bytes()), "Altered study code, plan or numerical environment")
    return verified(PLAN, SHA)


def destination(run):
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,40}", run), "Invalid study name")
    return ROOT/run


def horizon(window, review):
    first, end = pd.Timestamp(review["start"]), pd.Timestamp(review["end_exclusive"])
    start = pd.Timestamp(window["first"])
    require(start.tz is not None and start.utcoffset() == pd.Timedelta(0)
            and first < start and start+pd.Timedelta(days=15) <= end
            and (start-first) % pd.Timedelta(days=1) == pd.Timedelta(0), "Misaligned stress period")
    return start, (start-first).days+1


def hard_fingerprint(digest, block):
    for k in HARD:
        digest.update(block[k].astype("<f8", copy=False).tobytes())


def episode(folder, window, review, book, replay, floor, *, verify=False):
    first, number = horizon(window, review)
    started = perf_counter()
    if not verify:
        folder.mkdir(parents=True, exist_ok=False)
    progress = dict(completed=False, elapsed_by_day=[], external_requests=0, purchases_eur=0)
    try:
        return evaluate(folder, first, number, book, replay, floor, progress, verify)
    except Exception as exc:
        progress.update(error=str(exc), kind=type(exc).__name__)
        raise
    finally:
        if not verify:
            progress["seconds"] = round(perf_counter()-started, 3)
            write(folder/"cost.json", progress)


def evaluate(folder, start, number, book, replay, floor, progress, verify):
    rows = {r: [] for r in ROLES}
    bounds = {r: [] for r in ROLES}
    deficits = {r: np.zeros(len(book.names)) for r in ROLES}
    previous, deployed, budgets = {}, {}, {}
    hard = sha256()
    info = dict(lock=fingerprint(LOCK), start=start.isoformat(), days=[], files={})
    with ZipFile(ARCHIVE/"scenario_windows.zip") as archive:
        prior = payload(archive, number-1, book)
        for day in range(14):
            before = perf_counter()
            source = payload(archive, number+day, book)
            old = committed(source)
            first = start+pd.Timedelta(days=day)
            inputs = replay.inputs(first)
            limits = inputs[3].get(inputs[1][0], {})
            hard_fingerprint(hard, source)
            offset = (number+day-1)*96
            common = floor[offset:offset+192]
            adjustment = verify_floor(common, source, book.charge_efficiency)
            step = dict(date=first.isoformat(), expanded={}, roundoff_mwh={"control": adjustment})
            if day == 0:
                opening, actual = source["initial_mwh"], prior["energy"][95]
                check("first carry", abs(opening-actual))
                used = previous_usage(prior, limits)
                for role in ROLES:
                    previous[role], deployed[role], budgets[role] = actual, opening, used
                # Independently re-solve the first control day even when verifying saved alternatives.
                recovered, _, step["expanded"]["control"] = replay.clear(inputs, source, "control", opening, used)
                info["opening_control_max_differences"] = {
                    k: check("control "+k, abs(recovered[k]-old[k])) for k in WINDOW_FIELDS}
            for role in ROLES:
                path = folder/f"{role}-{day:02d}.npz"
                extras = {}
                if role != "control":
                    minimum, amount = effective(common, source, deployed[role], book.charge_efficiency)
                    step["roundoff_mwh"][role] = amount
                    adjusted = {**source, FLOOR: minimum}
                if role == "control":
                    q = old
                    audit_response(inputs, source, budgets[role])
                elif verify:
                    q = {k: old[k] for k in HARD}
                    with np.load(path, allow_pickle=False) as data:
                        q.update({k: data[k] for k in ("initial_mwh", FLOOR, *WINDOW_FIELDS)})
                        extras = {k: data[k] for k in data.files if k not in q and k != "expanded"}
                        step["expanded"][role] = bool(data["expanded"])
                    validate_saved(replay, inputs, q, extras, budgets[role], role)
                else:
                    q, extras, expanded = replay.clear(inputs, adjusted, role, deployed[role], budgets[role])
                    step["expanded"][role] = expanded
                    with path.open("xb") as out:
                        np.savez_compressed(out, **{k: q[k] for k in ("initial_mwh", FLOOR, *WINDOW_FIELDS)},
                                            **extras, expanded=expanded)
                if role != "control":
                    info["files"][path.name] = _sha256(path)
                check("transferred stock", abs(q["initial_mwh"]-deployed[role]))
                physical = source if role == "control" else adjusted
                require(all(np.array_equal(q[k], physical[k][:96]) for k in HARD), "Changed hard input")
                rows[role].append(record(book, q, old, previous[role]))
                bounds[role].append(simultaneous(book, q))
                if role == "soft_stock":
                    deficits[role] += extras["deficit_mwh"].sum(axis=0)
                previous[role] = q["energy"][-1]
                deployed[role] = carried(previous[role], q["maximum_energy_mwh"][-1])
                budgets[role] = previous_usage(q, inputs[3].get(inputs[1][95], {}))
            info["days"].append(step)
            progress["elapsed_by_day"].append(round(perf_counter()-before, 3))
            if not verify:
                print(folder.name, day+1, "of 14 stored", flush=True)
    results = {r: close_case(book, rows[r], previous["control"], np.vstack(bounds[r]), deficits[r]) for r in ROLES}
    info.update(hard_input_sha256=hard.hexdigest(), roles=results)
    if verify:
        require(info == json.loads((folder/"results.json").read_bytes()), "Different reconstructed study")
    else:
        write(folder/"results.json", info)
    progress["completed"] = True
    return results


def audit_response(inputs, q, used):
    times, labels, _, caps = inputs
    length = len(q["generation"])
    slots = _profile_clocks(times)[96][:length]
    limits = _daily_activation_limits(labels[:length], slots, caps, used, DailyWeightedActivationLimit)
    verify_response(q["generation"], q["available"], limits)


def validate_saved(replay, inputs, q, extras, used, role):
    audit_response(inputs, q, used)
    times, labels, _, _ = inputs
    terminal, targets = guidance(replay.optimizer, role, times, labels, replay.curves)
    if role == "soft_stock":
        expected = targets[0][:96]
        require(np.array_equal(expected, extras["target_mwh"]), "Changed checkpoint")
        check("reported deficit", abs(extras["deficit_mwh"]-np.where(expected > 0,
                                                                     np.maximum(0., expected-q["energy"]), 0.)))
    else:
        require(np.array_equal(terminal, extras["terminal_value"]), "Changed terminal value")


def run(run_name, episodes, verify=False):
    plan = locked()
    windows = plan["windows"]
    require(set(episodes) <= set(windows) and len(episodes) == len(set(episodes)), "Unexpected case")
    require(not verify or not episodes, "Verify all registered cases together")
    _, review, _, _ = evidence()
    reference()
    _, book = control(review)
    floor = read_floor("reserve-01", plan["reserve_sha256"], review, book)
    replay = Replay(metadata(), read("curves-02"), pd.Timestamp(review["start"]))
    root = destination(run_name)
    failures, cases = {}, {}
    for key in episodes or windows:
        try:
            cases[key] = episode(root/key, windows[key], review, book, replay, floor, verify=verify)
        except Exception as error:
            failures[key] = str(error)
            print("Failure", key, str(error), flush=True)
    require(not failures, f"Failed cases {failures}")
    if verify:
        result = select(cases, windows)
        result["episodes"] = {k: _sha256(root/k/"results.json") for k in windows}
        result["lock"] = fingerprint(LOCK)
        record_path = root/"selection.json"
        if record_path.exists():
            require(result == json.loads(record_path.read_bytes()), "Selection mismatch")
        else:
            write(record_path, result)
        print("Verified", result["challenger"], _sha256(record_path))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_name")
    parser.add_argument("episodes", nargs="*")
    parser.add_argument("--verify", action="store_true")
    run(**vars(parser.parse_args()))
