"""Collect scheduled and physical exchange evidence at the edge of the March replay."""

import argparse
import json
import os
from pathlib import Path

from euroenergy.balkan_exchanges import EXTERNAL, header
from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.entsoe_schedule import STEP
from euroenergy.independent_inputs import _collect
from euroenergy.national_periods import periods
from euroenergy.nordic_archive import CLOCK
from euroenergy.sources import Download, replay_downloads
from euroenergy.zonal_inputs import _capture_zonal_documents, _validation_queries


ROOT = Path("raw/entsoe/external-trade-march-2026")
# Inside endpoint first. Each side is a market zone, including the Italian and Ukrainian endpoints.
NEW = (("XK", "AL"), ("ME", "AL"), ("IT-Sicily", "MT"),
       ("MD", "UA-IPS"), ("PL", "UA-IPS"), ("RO", "UA-IPS"), ("SK", "UA-IPS"), ("HU", "UA-IPS"))
BORDERS = EXTERNAL + NEW
REPORTERS = frozenset(a.split("-")[0] for a, _ in BORDERS)
TRADE = Path("raw/energy-charts/external-trade-march-2026")


def commercial_requests(output):
    span = periods()["march"]
    jobs = replay_downloads(Path("data"), span["calibration_start"], span["end_exclusive"])
    selected = [Download(output/j.path.name, j.url, j.parameters) for j in jobs
                if j.path.parent.name == "cbet" and j.path.stem in REPORTERS]
    if len(selected) != len(REPORTERS) or {j.path.stem for j in selected} != REPORTERS:
        raise ValueError("Missing or repeated external trade reporter")
    return selected


def acquire_commercial(root, attempt):
    if attempt < 1:
        raise ValueError("Invalid commercial capture number")
    output = root/f"capture-{attempt:02}"/"cbet"
    jobs = commercial_requests(output)
    output.mkdir(parents=True, exist_ok=False)
    records = _collect(jobs)
    for row in records:
        row["path"] = Path(row["path"]).name
        print(row["path"], row["status"])
    with (output.parent/"source-receipt.json").open("x", encoding="utf-8", newline="\n") as file:
        json.dump({"schema_version": 1, "forecast_eligible": False, "usage": "historical_reconstruction",
                   "unit": "GW", "reported_as": "net_import", "files": records}, file, indent=2, allow_nan=False)
        file.write("\n")


def requests():
    start, stop = CLOCK[0], CLOCK[-1]+STEP
    tasks = {}
    for pair in NEW:
        for zone in pair:
            check_zone_delivery_window(BIDDING_ZONE_EIC[zone], start, stop)
        tasks.update(_validation_queries(pair, start, stop))
    return tasks


def metadata():
    return dict(header(), study="external_trade_march_2026", forecast_eligible=False,
                usage={"A09": "validation_only", "A11": "validation_only"})


def captures(root, attempts, *, tasks=None, spec=None):
    if attempts < 0:
        raise ValueError("Invalid attempt count")
    pending, documents, failures = requests() if tasks is None else dict(tasks), {}, {}
    expected = metadata() if spec is None else spec
    for i in range(1, attempts+1):
        folder = root/f"capture-{i:02}"
        report = json.loads((folder/"source-receipt.json").read_bytes())
        files = report.pop("files")
        if not pending or report != expected or set(files) != set(pending):
            raise ValueError("Changed external trade receipt or retry scope")
        for key, entry in files.items():
            if entry["request"] != pending[key]:
                raise ValueError("Changed external trade query")
            if "issue" in entry:
                failures.setdefault(key, []).append(entry["issue"])
                if "sha256" not in entry:
                    continue
            documents[key] = folder, entry
            del pending[key]
    return pending, documents, failures


def acquire(root, attempt, *, tasks=None, spec=None):
    token = os.environ.get("ENTSOE_API_KEY")
    if attempt < 1 or not token:
        raise ValueError("Provide a positive capture number and ENTSOE_API_KEY")
    pending, _, _ = captures(root, attempt-1, tasks=tasks, spec=spec)
    if pending:
        folder = root/f"capture-{attempt:02}"
        folder.mkdir(parents=True, exist_ok=False)
        report = _capture_zonal_documents(pending.items(), folder, dict(metadata() if spec is None else spec,
                                                                       files={}), token)
        for key, entry in report["files"].items():
            print(key, entry.get("issue", entry.get("native_resolutions")), entry.get("reasons", ""))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--commercial", action="store_true")
    parser.add_argument("--attempt", type=int, default=1)
    args = parser.parse_args()
    if args.commercial:
        acquire_commercial(args.root or Path("data")/TRADE, args.attempt)
    else:
        acquire(args.root or Path("data")/ROOT, args.attempt)
