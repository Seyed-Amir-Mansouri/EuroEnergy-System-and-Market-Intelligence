"""Recover the historical G03 register, export the unchanged joint control, or reproduce a complete study."""

import argparse
import json

from euroenergy.sources import _sha256
from euroenergy.transformer_groups import run as rebuild
from euroenergy.validation_archive import write
from scripts.grid_evidence import BASE, CASES, COUNTRIES, ROOT, WINDOWS, history, observations, register
from scripts.grid_scorecard import score
from scripts.grid_study import LOCK, capture, fingerprint, locked, output
from scripts.verify_foundation import BENCH, require


RELEASE = BENCH/"grid-development-v1.json"


def restore_register():
    for number in ("01", "02"):
        destination = ROOT/f"register-{number}"
        if not destination.exists():
            rebuild(BASE/f"physical-registry-march-{number}", BASE/f"italian-assignments/march-{number}",
                    BASE/f"input-lineage/verified-zone-configuration-checked-{number}/stable.json", destination)
    register()


def controls(name):
    """Export signed physical controls in a clean folder without loading any alternative mapping or meter."""
    folder = output(name)
    folder.mkdir(parents=True, exist_ok=False)
    checks = {}
    for week in WINDOWS:
        for country in COUNTRIES:
            source = history(week, country)
            for case in CASES:
                path = folder/f"{week}-{country}-{case}.csv"
                source.traces[case].to_csv(path, mode="x", lineterminator="\n")
                checks[path.name] = dict(sha256=_sha256(path), original=source.archived["traces_sha256"])
    write(folder/"controls.json", checks)


def verified_results(name):
    locked()
    register()
    root = output(name)
    folder = root/"scorecard"
    report = json.loads((folder/"results.json").read_bytes())
    require(report["lock_sha256"] == fingerprint(LOCK), "Different registration")
    expected = {}
    for week in WINDOWS:
        for country in COUNTRIES:
            source = history(week, country)
            series, receipt = observations(source)
            stored = report["weeks"][week][country]
            inputs = stored["inputs"]
            require(inputs["meter_receipt_sha256"] == receipt and inputs["controls"] == source.archived["traces_sha256"]
                    and inputs["comparison"] == source.report["comparison_sha256"]
                    and inputs["report"] == source.archived["report_sha256"], "Source revision")
            path = root/week/country
            if country == "NO":
                require(_sha256(path/"connections.csv") == inputs["connections_sha256"], "Different connection register")
            for case, record in stored["cases"].items():
                require(_sha256(path/(case+".csv")) == record["sha256"], "Different dispatch export")
            for label in series:
                file = folder/week/country/(label+".csv")
                expected[file.relative_to(folder).as_posix()] = _sha256(file)
    require(expected == report["signed_exports"] and len(expected) == 12, "Unverified signed comparisons")
    return report


def summary(name):
    """Archive aggregate scores only. Keep native series, individual sites and daily detail private."""
    report = verified_results(name)
    root = output(name)
    report["detailed_results_sha256"] = _sha256(root/"scorecard/results.json")
    for regions in report["weeks"].values():
        for region in regions.values():
            for record in region["cuts"].values():
                days = record.pop("utc_days")
                record["daily_gain_mw"] = {k: v["gain_mw"] for k, v in days.items()}
    return report


def reproduce(run, action):
    locked()
    if action == "controls":
        controls(run)
        return
    restore_register()
    if action == "run":
        require(not output(run).exists(), "Use a fresh run identifier")
        failed = []
        for week in WINDOWS:
            for country in COUNTRIES:
                try:
                    capture(run, week, country)
                except Exception as exc:
                    failed.append((week, country, str(exc)))
        require(not failed, f"Incomplete study {failed}")
        score(run)
    actual = summary(run)
    require(actual == json.loads(RELEASE.read_bytes()), "Results differ from the recorded study")
    print("Verified G03", run, actual["detailed_results_sha256"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["controls", "run", "verify"])
    parser.add_argument("run")
    args = parser.parse_args()
    reproduce(args.run, args.action)
