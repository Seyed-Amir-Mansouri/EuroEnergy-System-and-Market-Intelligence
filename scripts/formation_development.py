"""Run the registered development cases, keeping experiment inputs and scores private."""

import argparse
from hashlib import sha256
from pathlib import Path
import platform
from time import perf_counter

import numpy as np
import pandas as pd
import scipy

from euroenergy.price_drivers import PRICE
from euroenergy.replay_integrity import TOLERANCE_MW as TOL
from euroenergy.validation_archive import write
from scripts.formation_alternatives import change, prior_inputs
from scripts.formation_balance import belt_errors, belt_frame, reconcile
from scripts.formation_clearing import clear, compare
from scripts.formation_commodities import build
from scripts.formation_inputs import BASE, WEEKS, load
from scripts.formation_panel import measurements, score
from scripts.formation_plan import SHA, registered
from scripts.verify_foundation import require


def file_digest(file):
    return sha256(file.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def implementation():
    paths = [Path("scripts")/f"formation_{k}.py" for k in ("alternatives", "balance", "clearing", "commodities",
                                                           "development", "inputs", "panel", "plan")]
    paths.extend([Path("scripts/price_formation_diagnostics.py"), Path("euroenergy/clearing.py"),
                  Path("euroenergy/replay_integrity.py"), Path("euroenergy/zonal_inputs.py"),
                  Path("euroenergy/history.py"), Path("euroenergy/replay_archive.py")])
    return {f.as_posix(): file_digest(f) for f in paths}


def signature(inputs):
    h = sha256()
    for table in (inputs.areas, inputs.clock, inputs.offers, inputs.links):
        h.update(pd.util.hash_pandas_object(table).to_numpy().astype("<u8").tobytes())
    for k in ("price", "available_mw", "demand_mw", "lower_mw", "upper_mw"):
        h.update(k.encode())
        h.update(inputs.values[k].astype("<f8").tobytes())
    return h.hexdigest()


def unexplained(report):
    return sum(max(0., row["shortage_mwh"]-row["minimum_shortage_mwh"])
               for row in report["shortage_cuts"].values())


def feasibility(reference, candidate):
    blocked = []
    for key in ("artificial_supply_mwh", "artificial_absorption_mwh"):
        if candidate["total"][key] > reference["total"][key]+TOL:
            blocked.append(key)
    if unexplained(candidate) > unexplained(reference)+TOL:
        blocked.append("unexplained_shortage_mwh")
    return blocked


def diagnostics(r):
    v = r.values
    return np.max(v["unmodelled_generation_mw"]+v["unmodelled_absorption_mw"], axis=1) > TOL


def study_week(week, plan, commodities, root, base):
    require(week in WEEKS, "Unregistered development week")
    start = perf_counter()
    joint = load(week, "joint", base)
    national = load(week, "national-eur", base)
    obs = measurements(joint, root, base)
    prior = prior_inputs(joint, obs, root, base)
    solutions, runs = {}, {}
    clean = joint.clean.copy()
    for name, reference in (("national-eur", national), ("joint", joint)):
        solved, elapsed = clear(reference)
        compare(reference, solved)
        solutions[name] = solved
        runs[name] = dict(input_sha256=signature(reference), seconds=elapsed,
                          dispatch=reconcile(solved), eligible_for_ranking=name == "joint", infeasible=[])
    for names in plan["experiments"]:
        if not names:
            continue
        name = "+".join(names)
        parameters, note = change(joint, names, prior, commodities)
        result, elapsed = clear(parameters)
        audit = reconcile(result, check_control=False)
        failed = feasibility(runs["joint"]["dispatch"], audit)
        eligible = all(plan["alternatives"][key]["purpose"] == "selection" for key in names)
        solutions[name] = result
        clean &= ~diagnostics(result)
        runs[name] = dict(input_sha256=signature(parameters), settings=note, seconds=elapsed, dispatch=audit,
                          eligible_for_ranking=eligible, infeasible=failed)
        print(week, name, round(elapsed, 2), "s", flush=True)
    require(clean.any(), "Empty common clean sample")
    for name, solution in solutions.items():
        control = name in ("joint", "national-eur")
        report = runs[name]
        report["diagnostic_quarters"] = int(diagnostics(solution).sum())
        report["all"] = score(solution, obs, np.ones_like(clean), verify_control=control)
        report["common_without_diagnostics"] = score(solution, obs, clean)
        if name != "national-eur":
            frame = belt_frame(national, solution)
            report["belt"] = belt_errors(frame)
        report["unexplained_shortage_mwh"] = unexplained(report["dispatch"])
        require(np.isfinite(solution.values[PRICE]).all(), "Nonfinite area price")
    return dict(week=week, comparison_sha256=joint.fingerprint, cases=runs, quarters=len(clean),
                excluded_utc=[s.isoformat() for s in joint.clock[~clean]], total_seconds=perf_counter()-start)


def run(root, base, output):
    plan = registered()
    output.mkdir(exist_ok=False, parents=True)
    code = implementation()
    write(output/"run.json", dict(plan_sha256=SHA, implementation_sha256=code, python=platform.python_version(),
                                  numpy=np.__version__, pandas=pd.__version__, scipy=scipy.__version__,
                                  purpose="development_only", forecast_and_trial_eligible=False))
    cost = build(root/"raw")
    write(output/"inputs.json", cost)
    require(file_digest(output/"inputs.json") == plan["historical_input_audit_sha256"], "Unregistered costs")
    digests = {}
    for week in WEEKS:
        result = study_week(week, plan, cost, root, base)
        file = output/f"{week}.json"
        write(file, result)
        digests[week] = file_digest(file)
    require(implementation() == code, "Implementation changed during experiment")
    write(output/"completed.json", dict(weeks=digests, manifest_sha256=file_digest(output/"run.json"),
                                        inputs_sha256=file_digest(output/"inputs.json")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--base", type=Path, default=BASE)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
