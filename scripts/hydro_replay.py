"""Freeze and execute the single G04 full chronological challenge on local planning files."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from time import perf_counter

from euroenergy.routing_inventory import verified
from euroenergy.scenario_audit import audit_scenario_archive
from euroenergy.scenario_run import run_chronological_scenario
from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.hydro_episode_report import REPORT, STUDY, build
from scripts.hydro_episodes import LOCK as EPISODE_LOCK, fingerprint, locked
from scripts.hydro_ledger import require
from scripts.hydro_reference import BASE, CONFIG, control, evidence
from scripts.verify_hydro_guidance import read
from scripts.verify_hydro_reference import reference


ROOT = BASE/"g04/full-v1"
REGISTRY = Path("data/planning-market-2026.json")
PLAN = Path("data/validation/hydro-replay-v1.json")
LOCK = PLAN.with_name("hydro-replay-lock-v1.json")
FILES = ("scenario_windows.zip", "summary.json", "window_index.csv")
TARGETS = "reservoir_minimum_target_mwh_by_profile"
PENALTIES = "reservoir_minimum_penalty_eur_per_mwh"
VALUES = "reservoir_terminal_value_eur_per_mwh_by_profile"


def location(name):
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,40}", name), "Invalid replay name")
    return ROOT/name


def objective(curves, role):
    require(role in ("soft_stock", "water_value"), "Unknown policy")
    first = set(next(iter(curves.values())))
    require(len(first) == 7 and len(curves) == 6 and all(set(v) == first for v in curves.values()),
            "Partial reservoir coverage")
    index = int(role == "soft_stock")
    data = {phase: {k: v[index].tolist() for k, v in stores.items()} for phase, stores in curves.items()}
    if role == "water_value":
        return {VALUES: data}
    # Without ALL explicit target columns, the production engine has a separate legacy soft-minimum mode.
    return {TARGETS: data, PENALTIES: dict.fromkeys(sorted(first), 30.)}


def extend(raw, extra):
    """Preserve the exact input bytes except for inserting the registered objective keys."""
    end = raw.rfind(b"}")
    require(end > 0 and not raw[end+1:].strip() and
            all(json.dumps(k).encode() not in raw for k in extra), "Existing policy or invalid case")
    payload = json.dumps(extra, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return raw[:end] + b"," + payload.encode()[1:] + raw[end+1:]


def preparation(episodes=None):
    plan = json.loads(PLAN.read_bytes())
    require(plan["reserve_sha256"] == locked()["reserve_sha256"], "Different physical reserve")
    require(fingerprint(EPISODE_LOCK) == STUDY and fingerprint(REGISTRY) == plan["registry"], "Changed sources")
    recorded = verified(REPORT, plan["episodes"])
    study = episodes or recorded["run"]
    results, costs = build(study)
    require(results == recorded["results"] and (study != recorded["run"] or costs == recorded["costs"]),
            "Different episode selection")
    policy = results["selection"]["challenger"]
    _, review, _, _ = evidence()
    baseline = reference()
    require(policy == plan["policy"] and plan["threshold_mwh"] == baseline["threshold_mwh"]
            and plan["windows"] == review["windows"]
            and plan["baseline_mwh"] == review["unserved_mwh"] and plan["quarters"] == review["quarters"]
            and plan["start"] == review["start"] and plan["end_exclusive"] == review["end_exclusive"],
            "Misregistered challenger or clock")
    control(review)
    extra = objective(read("curves-02"), policy)
    raw = CONFIG.read_bytes()
    require(sha256(raw).hexdigest() == review["scenario_sha256"], "Reference changed during preparation")
    config = extend(raw, extra)
    files = [Path(__file__), Path("scripts/hydro_episode_report.py"),
             Path("scripts/hydro_chronology.py"), Path("scripts/hydro_decision.py")]
    seal = dict(schema_version=1, plan=fingerprint(PLAN), inherited_code_and_environment=STUDY,
                sources=review, hard_inputs_sha256=baseline["hard_inputs_sha256"],
                objective_keys=sorted(extra), selection=results["selection_sha256"],
                code={f.name: fingerprint(f) for f in files}, scenario_sha256=sha256(config).hexdigest())
    return plan, seal, config


def frozen(episodes):
    plan, seal, config = preparation(episodes)
    require(seal == json.loads(LOCK.read_bytes()), "Unfrozen replay")
    return plan, config


def freeze():
    _, seal, _ = preparation()
    write(LOCK, seal)
    print("G04 full lock", fingerprint(LOCK), "scenario", seal["scenario_sha256"])


def solve(name, resume=None, episodes=None):
    plan, config = frozen(episodes)
    root = location(name)
    checkpoint = None
    if resume is not None:
        checkpoint = Path(resume).resolve()
        require(checkpoint.is_relative_to(ROOT.resolve()) and (checkpoint/"checkpoint.json").is_file(),
                "Require a recovered local G04 checkpoint")
    root.mkdir(exist_ok=False, parents=True)
    started = perf_counter()
    timing = dict(completed=False, external_requests=0, purchases_eur=0)
    try:
        path = root/"scenario.json"
        with path.open("xb") as file:
            file.write(config)
        del config
        receipt = dict(lock=fingerprint(LOCK), configuration=_sha256(path), episodes=episodes,
                       checkpoint=None if checkpoint is None else _sha256(checkpoint/"checkpoint.json"))
        require(receipt["configuration"] == json.loads(LOCK.read_bytes())["scenario_sha256"], "Changed input")
        write(root/"manifest.json", receipt)
        print("Starting", plan["policy"], "for", plan["quarters"], "quarters", flush=True)
        result = run_chronological_scenario(path, root/"dispatch", plan["start"], plan["end_exclusive"],
                                            lookahead_hours=48, compact=True, use_cache=False,
                                            planning_registry=REGISTRY, resume_from=checkpoint)
        require(result["intervals"] == plan["quarters"] and result["solved_windows"] == 8794 and
                result["exact_repeated_windows"] == 0, "Incomplete replay")
        write(root/"dispatch-receipt.json", {f: _sha256(root/"dispatch"/f) for f in FILES})
        timing["completed"] = True
        print("Full chronology stored for physical verification", flush=True)
    except Exception as exc:
        timing.update(error=str(exc), kind=type(exc).__name__)
        raise
    finally:
        timing["seconds"] = round(perf_counter()-started, 3)
        write(root/"cost.json", timing)


def inputs(name):
    root = location(name)
    record = json.loads((root/"manifest.json").read_bytes())
    plan, config = frozen(record["episodes"])
    require(record["lock"] == fingerprint(LOCK) and
            record["configuration"] == _sha256(root/"scenario.json") == sha256(config).hexdigest() and
            json.loads((root/"cost.json").read_bytes())["completed"], "Different or incomplete dispatch")
    files = json.loads((root/"dispatch-receipt.json").read_bytes())
    require(files == {f: _sha256(root/"dispatch"/f) for f in FILES}, "Changed dispatch evidence")
    return plan, root, files


def audit(name, attempt):
    _, root, files = inputs(name)
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,40}", attempt), "Invalid audit name")
    target = root/"audits"/attempt
    target.mkdir(exist_ok=False, parents=True)
    started = perf_counter()
    cost = dict(completed=False, external_requests=0, purchases_eur=0)
    try:
        report = audit_scenario_archive(root/"dispatch", root/"scenario.json", target/"audit.json",
                                        planning_registry=REGISTRY)
        require(report["archive_sha256"] == files["scenario_windows.zip"] and report["quarters"] == 844224
                and report["committed_windows"] == 8794, "Missing audit evidence")
        cost["completed"] = True
        print("Audit verified", _sha256(target/"audit.json"))
    except Exception as exc:
        cost.update(error=str(exc), kind=type(exc).__name__)
        raise
    finally:
        cost["seconds"] = round(perf_counter()-started, 3)
        write(target/"cost.json", cost)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("freeze")
    dispatch = commands.add_parser("solve")
    dispatch.add_argument("name")
    dispatch.add_argument("--resume")
    dispatch.add_argument("--episodes")
    review = commands.add_parser("audit")
    review.add_argument("name")
    review.add_argument("attempt")
    args = vars(parser.parse_args())
    {"freeze": freeze, "solve": solve, "audit": audit}[args.pop("command")](**args)
