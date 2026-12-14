"""Repeat one archived 23:00 UTC commitment experiment with the NO5 stock proxy."""

import argparse
from pathlib import Path

from euroenergy.planning_identity import REGISTRY
from euroenergy.scenario_audit import audit_scenario_archive
from euroenergy.scenario_run import run_chronological_scenario
from euroenergy.stock_reference import NATIVE, NVE, build


def run(prior, work, year):
    folder = work / f"native-no5-{year}"
    evidence = build(prior, year, NVE, REGISTRY, folder, native=True)
    print(year, evidence["changed_targets"], "changed daily targets", flush=True)
    source, trial = folder / "scenario.json", folder / "trial"
    run_chronological_scenario(source, trial, evidence["start"], evidence["end"],
                               compact=True, planning_registry=REGISTRY)
    audit = audit_scenario_archive(trial, source, folder / "physical.json", planning_registry=REGISTRY)
    print(year, audit["quarters"], "quarters audited", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prior", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--year", type=int, choices=NATIVE, required=True)
    args = parser.parse_args()
    run(args.prior, args.work, args.year)
