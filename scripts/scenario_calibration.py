"""Freeze and solve the G05 stock-preference case on the retained continuous G04 inputs."""

import argparse
from hashlib import sha256
from importlib.metadata import version
import os
from pathlib import Path
import platform
import re
from time import perf_counter

from euroenergy.scenario_audit import audit_scenario_archive
from euroenergy.scenario_run import run_chronological_scenario
from euroenergy.sources import _sha256
from euroenergy.tyndp_costs import SOURCE_FILES
from euroenergy.validation_archive import write
from scripts.hydro_episodes import fingerprint
from scripts.hydro_ledger import require
from scripts.hydro_recovery import protected_io
from scripts.hydro_reference import ARCHIVE, BASE, BENCH, CASE, CONFIG
from scripts.hydro_replay import FILES, PENALTIES, REGISTRY, TARGETS, extend, objective
from scripts.hydro_scorecard import HANDOFF, SCORECARD, load
from scripts.verify_hydro_guidance import read


PLAN = Path("data/validation/scenario-calibration-v1.json")
LOCK = PLAN.with_name("scenario-calibration-lock-v1.json")
ROOT = BASE/"g05/stock-v1"
RAW = Path("data/raw/tyndp-2026")
ORIGINAL = CASE/"continuous-2026-2050-final-verification"
YEARS = (2030, 2035, 2040, 2050)
PIN = "9c872535bc2f72637d72b7c7ab6e2eb77a9c5ac56f940d37a615d40ce4aa5938"


def location(name):
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,30}", name), "Require a fresh run identifier")
    return ROOT/name


def dispatch_files(path):
    return {f: _sha256(path/f) for f in FILES}


def sources(plan, control):
    files = [RAW/name for name in (*SOURCE_FILES, "NT+_TimeSeriesDashboard.zip", "NT+_KPI_Dashboard.xlsx")]
    tables = {p.name: _sha256(p) for p in files}
    records = [CONFIG.parent/"coverage.json", ORIGINAL/"scenario-audit.json"]
    require(load(records[0])["scenario_sha256"] == control["configuration"], "Wrong source coverage")
    for year in YEARS:
        weather, hours, zones, positive = plan["anchors"][str(year)]
        ref, supply = CASE/f"official-hourly-{year}", CASE/f"tyndp-supply-{year}"
        kpi = ORIGINAL/f"tyndp-kpi-{year}"
        index = load(kpi/"kpi.comparison.json")
        hourly = index["hourly_price_reference"]
        require((index["planning_year"], index["weather_scenario"], index["matched_quarters"],
                 hourly["zones"], index["matched_eu27_native_load_weighted_price"]["zones"])
                == (year, weather, hours*4, zones, positive) and
                index["scenario_sha256"] == control["configuration"] and
                index["window_archive_sha256"] == control["archive"] and
                index["window_index_sha256"] == control["index"], "Different anchor benchmark")
        origin, costs = load(ref/"summary.json"), load(supply/"summary.json")
        require((origin["year"], origin["weather_scenario"]) == (year, weather)
                == (costs["target_year"], costs["weather_scenario"]) and
                origin["input_sha256"] == tables["NT+_TimeSeriesDashboard.zip"] and
                index["official_workbook_sha256"] == tables["NT+_KPI_Dashboard.xlsx"] and
                all(costs["input_sha256"][k] == tables[k] for k in SOURCE_FILES) and
                _sha256(ref/"official_hourly.npz") == hourly["reference_sha256"] and
                _sha256(kpi/"hourly_price_comparison.csv") == hourly["comparison_sha256"],
                "Different dashboard or price, load or cost evidence")
        records.extend([ref/"summary.json", ref/"official_hourly.npz", kpi/"kpi.comparison.json",
                        kpi/"hourly_price_comparison.csv", supply/"thermal_offers.csv",
                        supply/"other_supply_offers.csv", supply/"summary.json"])
    return {p.as_posix(): _sha256(p) for p in records} | {(RAW/k).as_posix(): v for k, v in tables.items()}


def build(plan, curves, raw, expected):
    require(sha256(raw).hexdigest() == expected, "Wrong original scenario")
    extra = objective(curves, "soft_stock")
    require(set(extra) == {TARGETS, PENALTIES} and
            extra[PENALTIES] == dict.fromkeys(plan["reservoirs"], 30.) and
            set(extra[TARGETS]) == {"2026", "2028", *map(str, YEARS)} and
            all(set(targets) == set(extra[PENALTIES]) for targets in extra[TARGETS].values()),
            "All penalties must have explicit targets in every phase")
    return extend(raw, extra)


def prepare():
    plan = load(PLAN)
    require(fingerprint(HANDOFF) == PIN and load(SCORECARD)["decision"]["selected"] == "control",
            "Wrong G04 handoff")
    control = load(HANDOFF)["handoff"]
    require(control["dispatch"] == ARCHIVE.as_posix() and control["inputs"] == CONFIG.as_posix() and
            all(plan[k] == control[k] for k in ("start", "end_exclusive", "quarters")), "Different clock")
    files = dispatch_files(ARCHIVE)
    require(files["scenario_windows.zip"] == control["archive"] and files["window_index.csv"] == control["index"],
            "Different control archive")
    evidence = sources(plan, control)
    code = [*sorted(Path("euroenergy").glob("*.py")), *sorted(Path("scripts").glob("*hydro*.py")),
            Path("scripts/scenario_calibration.py"), PLAN, HANDOFF, SCORECARD, REGISTRY,
            BENCH/"hydro-guidance-v1.json", BENCH/"hydro-episodes-v2.json"]
    environment = {k: version(k) for k in ("numpy", "scipy", "highspy", "pandas", "openpyxl", "tzdata")}
    environment.update(python=platform.python_version(), machine=platform.machine())
    for k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS"):
        require(os.environ.get(k) == "1", f"Set {k}=1")
        environment[k] = "1"
    config = build(plan, read("curves-02"), CONFIG.read_bytes(), control["configuration"])
    seal = dict(schema_version=1, plan=fingerprint(PLAN), control=files, control_config=control["configuration"],
                candidate_config=sha256(config).hexdigest(), sources=evidence, environment=environment,
                code_and_registrations_lf_sha256={p.as_posix(): fingerprint(p) for p in code})
    return plan, seal, config


def worker(name, checkpoint=None):
    started = perf_counter()
    timing = dict(completed=False, external_requests=0, purchases_eur=0)
    root = location(name)
    root.mkdir(exist_ok=False, parents=True)
    retries = []
    try:
        plan, seal, config = prepare()
        require(seal == load(LOCK), "Not the frozen experiment")
        path = root/"scenario.json"
        with path.open("xb") as stream:
            stream.write(config)
        del config
        require(_sha256(path) == seal["candidate_config"], "Changed candidate configuration")
        recovery = None
        if checkpoint:
            require(checkpoint.resolve().is_relative_to(ROOT.resolve()), "Wrong recovery directory")
            recovery = _sha256(checkpoint/"checkpoint.json")
        write(root/"manifest.json", dict(lock=fingerprint(LOCK), configuration=seal["candidate_config"],
                                         checkpoint=recovery))
        print("Starting continuous dispatch", name, flush=True)
        with protected_io(retries):
            report = run_chronological_scenario(path, root/"dispatch", plan["start"], plan["end_exclusive"],
                                                lookahead_hours=48, compact=True, use_cache=False,
                                                planning_registry=REGISTRY, resume_from=checkpoint)
        require(report["intervals"] == plan["quarters"] and report["solved_windows"] == plan["days"]
                and report["exact_repeated_windows"] == 0, "Incomplete commitment")
        files = dispatch_files(root/"dispatch")
        write(root/"dispatch-receipt.json", files)
        timing["dispatch_seconds"] = round(perf_counter()-started, 3)
        print("Dispatch stored, running native audit", flush=True)
        audit = audit_scenario_archive(root/"dispatch", path, root/"audit.json", planning_registry=REGISTRY)
        require(audit["archive_sha256"] == files["scenario_windows.zip"] and
                audit["quarters"] == plan["quarters"] and audit["committed_windows"] == plan["days"] and
                sum(audit["market_artificial_mwh"].values()) == 0, "Incomplete or artificial dispatch")
        timing["completed"] = True
        print("Native audit", _sha256(root/"audit.json"), flush=True)
    except Exception as exc:
        timing.update(error=str(exc), kind=type(exc).__name__)
        raise
    finally:
        timing.update(seconds=round(perf_counter()-started, 3), journal_retries=retries)
        write(root/"cost.json", timing)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--name", default="run-01")
    parser.add_argument("--checkpoint", type=Path)
    args = parser.parse_args()
    if args.register:
        write(LOCK, prepare()[1])
        print("G05 lock", fingerprint(LOCK))
    else:
        worker(args.name, args.checkpoint)
