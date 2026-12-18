"""Freeze and reproduce the G03 historical Nordic study in new local directories."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import platform
import re
from time import perf_counter

import numpy as np
import pandas as pd
import scipy

from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.formation_plan import digest
from scripts.grid_evidence import (COUNTRIES, GRID_SHA, METER_SHA, ORIGINAL, REGISTER, ROOT, WINDOWS,
                                   connections, history, network, observations, register)
from scripts.grid_experiments import PRIORITY, STRESSES, experiment, redistribute
from scripts.register_validation import DESIGN, design
from scripts.verify_foundation import require


PLAN = Path("data/validation/grid-development-v1.json")
LOCK = PLAN.with_name("grid-development-lock-v1.json")


def fingerprint(path):
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def manifest():
    plan = json.loads(PLAN.read_bytes())
    spec = design()
    sources = dict(design=fingerprint(DESIGN), baseline=spec["baseline_sha256"], five_country=REGISTER,
                   march_registry=ORIGINAL, meter_plan=METER_SHA, physical_controls=GRID_SHA)
    variants = plan["alternatives"]
    require(plan["dates"] == WINDOWS and plan["sources"] == sources and not plan["trial_access"]
            and plan["purpose"] == "development_and_regression_only" and not plan["production_change"]
            and [k for k, v in variants.items() if v["purpose"] == "selection"] == ["hydro"]
            and max(Counter(v["module"] for v in variants.values()).values()) <= 3, "Invalid G03 design")
    code = [Path(f"scripts/{k}.py") for k in (
        "grid_evidence", "grid_experiments", "grid_study", "grid_scorecard", "run_independent_meters",
        "formation_plan", "register_validation", "validation_controls", "verify_european_dispatch", "verify_foundation")]
    code += sorted(Path("euroenergy").glob("*.py"))
    return dict(schema_version=1, plan_sha256=fingerprint(PLAN), source_manifest_sha256=digest(sources),
                code_sha256={k.as_posix(): fingerprint(k) for k in code},
                alternatives_sha256={k: digest(v) for k, v in variants.items()},
                environment=dict(python=platform.python_version(), numpy=np.__version__, scipy=scipy.__version__,
                                 pandas=pd.__version__))


def locked():
    result = json.loads(LOCK.read_bytes())
    require(manifest() == result, "Different frozen G03 implementation, sources, parameters or environment")
    return verified(PLAN, result["plan_sha256"])


def output(name):
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", name) is not None, "Invalid run identifier")
    return ROOT/"v1"/name


def capture(run, week, country):
    """Solve independently per region. Never discard an unsuccessful case or overwrite an earlier run."""
    require(week in WINDOWS and country in COUNTRIES, "Unsupported input scope")
    locked()
    folder = output(run)/week/country
    folder.mkdir(exist_ok=False, parents=True)
    started = perf_counter()
    log = dict(schema_version=1, week=week, country=country, lock_sha256=fingerprint(LOCK), cases={})
    try:
        e = history(week, country)
        market, region, powers, border, cuts = network(e)
        log.update(controls=e.archived["traces_sha256"], report=e.archived["report_sha256"],
                   comparison=e.report["comparison_sha256"], original_path_limits=border.limits,
                   branches={label: {k: dict(sign=int(sign), rating_mw=float(region.branches.at[k, "rating_mw"]),
                                              kind=region.branches.at[k, "kind"])
                                     for k, sign in series.items()} for label, series in cuts.items()})
        if country == "NO":
            mapping = register()
            trace = connections(*mapping[:2], market)
            trace.to_csv(folder/"connections.csv", index=False, mode="x", lineterminator="\n")
            log["connections_sha256"] = _sha256(folder/"connections.csv")
        jobs = [] if country == "DK" else [*STRESSES, "ties"]
        if country == "NO":
            jobs = ["hydro", "demand", *jobs, "ties-hydro"]
        for job in jobs:
            before = perf_counter()
            item = log["cases"][job] = {}
            try:
                inputs = powers
                if job in ("hydro", "demand", "ties-hydro"):
                    inputs, item["allocation"] = redistribute(e, market, region, powers, job.removeprefix("ties-"), mapping)
                result, item["details"] = experiment(e, region, inputs, border, cuts, job)
                if job.startswith("ties"):
                    reference = (pd.read_csv(folder/"hydro.csv", parse_dates=["utc_start"]).set_index("utc_start").flow_mw
                                 if job == "ties-hydro" else e.traces["joint"][PRIORITY[country]])
                    diff = result.default_mw - reference.loc[result.index]
                    item["max_control_gap_mw"] = float(diff.abs().max())
                result.to_csv(folder/(job+".csv"), mode="x", lineterminator="\n")
                item["sha256"] = _sha256(folder/(job+".csv"))
            except Exception as exc:
                item["failed"] = f"{type(exc).__name__}: {exc}"
            item["seconds"] = round(perf_counter()-before, 3)
            write(folder/(job+".json"), item)
            print(week, country, job, item["seconds"], item.get("failed", "stored"), flush=True)
        _, log["meter_receipt_sha256"] = observations(e)
    except Exception as exc:
        log["failed"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        log["elapsed_seconds"] = round(perf_counter()-started, 3)
        write(folder/"manifest.json", log)
    require(not any("failed" in item for item in log["cases"].values()), "Failed dispatch, retained in manifest")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    parser.add_argument("week", choices=WINDOWS)
    parser.add_argument("country", choices=COUNTRIES)
    args = parser.parse_args()
    capture(args.run, args.week, args.country)


if __name__ == "__main__":
    main()
