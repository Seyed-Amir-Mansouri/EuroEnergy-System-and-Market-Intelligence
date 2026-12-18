"""Two-phase offline historical G02 study. Publish a local input lock before solving."""

import argparse
from datetime import datetime, timezone
from importlib.metadata import version
import json
from pathlib import Path
import platform
import subprocess
from time import perf_counter

from euroenergy.routing_inventory import verified
from euroenergy.validation_archive import write
from scripts.formation_development import file_digest
from scripts.formation_inputs import WEEKS
from scripts.formation_plan import digest
from scripts.formation_reproduction import nomination, source_tree
from scripts.formation_selection import read
from scripts.formation_v2_cases import EXCLUDED, assemble, cost_inputs
from scripts.formation_v2_evaluation import evaluate
from scripts.formation_v2_plan import OUTPUT, ORIGINAL, registered
from scripts.formation_v2_selection import analyze
from scripts.verify_foundation import BENCH, require


LOCK = BENCH/"formation-freeze-v2.json"
CONTROL = "5896a08916abd4f662fcb1d7d335817ef2220a1d5b8d8a365cc8fd27a6e4612c"
GAPS = "2e4df4055e7c0bd5d780b253d1e9550291a5e7191bfd4207cc743ef16452173e"


def software(commit):
    tree = source_tree(commit)
    require(all(f"scripts/formation_v2_{name}.py" in tree["files"]
                for name in ("cases", "evaluation", "gaps", "plan", "run", "selection")),
            "Missing G02 code in frozen commit")
    return dict(commit=tree["commit"], source_sha256=tree["source_sha256"], git_tree=tree["git_tree"],
                python=platform.python_version(), platform=platform.system(), machine=platform.machine(),
                versions={k: version(k) for k in ("numpy", "pandas", "scipy", "openpyxl", "tzdata")})


def key_record(detail):
    return dict(inputs=detail["input_sha256"], detail_sha256=digest(detail),
                thermal_groups=len(detail["thermal_peaks"]), gas_offers=detail["gas_offers"],
                low_segments=detail["low_tranche"]["segments"], skipped=detail["low_tranche"]["skipped"])


def prepare(folder, *, freeze):
    plan, proof = registered()
    if freeze:
        manifest = None
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    else:
        committed = subprocess.check_output(["git", "show", "HEAD:docs/benchmarks/formation-freeze-v2.json"])
        manifest = json.loads(committed)
        require(manifest == json.loads(LOCK.read_bytes()), "Uncommitted input lock")
        commit = manifest["software"]["commit"]
    controls = verified(BENCH/"formation-controls-v2.json", CONTROL)
    gaps = verified(BENCH/"formation-gaps-v2.json", GAPS)
    require(controls["plan_sha256"] == gaps["plan_sha256"] == proof["plan_sha256"] and
            controls["configuration_sha256"] == proof["configuration_sha256"] and
            controls["windows"] == proof["windows"] and not controls["trial_access"] and not gaps["trial_access"]
            and set(gaps["repairs"]) == {"dk_generation", "demand"}, "Different input audit")
    _, original, check = read(ORIGINAL/"development-02", ORIGINAL/"panel-01.json")
    require(check == nomination()["source"], "Changed original development results")
    environment = software(commit)
    costs = cost_inputs(plan)
    write(folder/"costs.json", costs)
    pinned = dict(proof, schema_version=2, purpose="historical_development_only", trial_access=False,
                  software=environment, controls_sha256=CONTROL, gaps_sha256=GAPS, excluded=EXCLUDED,
                  private_costs_sha256=digest(costs), sources=plan["evidence"], cases={})
    # Verify all 66 input tables and archive dependencies before the first LP.
    prepared = {}
    for key in WEEKS:
        models, obs, detail = assemble(key, plan, proof, costs, original)
        write(folder/f"inputs-{key}.json", detail)
        pinned["cases"][key] = key_record(detail)
        if not freeze:
            prepared[key] = (models, obs)
        print(key, "verified", len(models), "input sets", flush=True)
    require(freeze or manifest == pinned, "Changed software, inputs or checkpoint")
    write(folder/"freeze.json", pinned)
    return pinned, original, prepared


def run(folder, freeze):
    require(folder.parent.resolve() == OUTPUT.resolve() and not folder.exists(), "Use a fresh G02 v2 directory")
    folder.mkdir()
    t = perf_counter()
    stage = "preparation"
    try:
        frozen, original, prepared = prepare(folder, freeze=freeze)
        if freeze:
            print("Historical freeze SHA-256", file_digest(folder/"freeze.json"))
            return
        files = {}
        for key in WEEKS:
            stage = key
            models, obs = prepared.pop(key)
            report = evaluate(key, models, obs, original)
            write(folder/f"{key}.json", report)
            files[key] = file_digest(folder/f"{key}.json")
        require(software(frozen["software"]["commit"]) == frozen["software"], "Source drift during evaluation")
        write(folder/"completed.json", dict(freeze_sha256=file_digest(folder/"freeze.json"), weeks=files,
                                           total_seconds=perf_counter()-t, direct_purchase_eur=0))
    except Exception as exc:
        write(folder/"failure.json", dict(stage=stage, error_type=type(exc).__name__, detail=str(exc),
                                         ended_utc=datetime.now(timezone.utc).isoformat(), seconds=perf_counter()-t))
        raise


def recover(folder):
    require(folder.parent.resolve() == OUTPUT.resolve() and not (folder/"failure.json").exists(), "Invalid run")
    completed = json.loads((folder/"completed.json").read_bytes())
    frozen = verified(folder/"freeze.json", completed["freeze_sha256"])
    require(frozen == json.loads(LOCK.read_bytes()) ==
            json.loads(subprocess.check_output(["git", "show", "HEAD:docs/benchmarks/formation-freeze-v2.json"]))
            and not frozen["trial_access"] and frozen["software"] == software(frozen["software"]["commit"])
            and frozen["private_costs_sha256"] == digest(json.loads((folder/"costs.json").read_bytes()))
            and set(completed["weeks"]) == set(WEEKS), "Run lock or source mismatch")
    weeks = {}
    for key in WEEKS:
        inputs = json.loads((folder/f"inputs-{key}.json").read_bytes())
        require(key_record(inputs) == frozen["cases"][key], "Changed private case evidence")
        weeks[key] = verified(folder/f"{key}.json", completed["weeks"][key])
    return frozen, completed, weeks


def report(folder, target):
    require(target.parent.resolve() == OUTPUT.resolve() and not target.exists(), "Use a fresh report directory")
    plan, proof = registered()
    frozen, completed, weeks = recover(folder)
    require(all(frozen[k] == v for k, v in proof.items()) and frozen["excluded"] == EXCLUDED,
            "Historical configuration mismatch")
    historical = verified(BENCH/"formation-matched-v1.json", plan["evidence"]["matched"])
    private, results = analyze(weeks, plan, proof, historical)
    results["run"] = completed
    target.mkdir()
    write(target/"groups.json", private)
    write(target/"results.json", results)
    print(results["decision"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    stage = parser.add_mutually_exclusive_group(required=True)
    stage.add_argument("--freeze", action="store_true")
    stage.add_argument("--solve", action="store_true")
    stage.add_argument("--report", type=Path, help="Directory holding the completed solve")
    args = parser.parse_args()
    if args.report:
        report(args.report, args.output)
    else:
        run(args.output, args.freeze)
