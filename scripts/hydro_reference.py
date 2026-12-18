"""Independently recover the G04 planning reference and write private daily ledgers."""

import argparse
import csv
from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
import json
import mmap
from pathlib import Path
import re
from time import perf_counter
from zipfile import ZipFile

import numpy as np

from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.hydro_ledger import Accounting, STEP, TOL, check, require


BASE = Path("outputs/data-foundation")
CASE = BASE/"commodities/other-non-res"
ARCHIVE = CASE/"continuous-2026-2050-resumed"
CONFIG = CASE/"continuous-inputs/scenario.json"
ROOT = BASE/"g04/reference-v1"
BENCH = Path("docs/benchmarks")
PLAN = Path("data/validation/hydro-reference-v1.json")
PIN = "872ead2649cb1cb9d1774f87e965295f3ef7f53df1cbc1a2097cacfcfcf1fc8d"
HARD = ("demand", "available", "lower", "upper", "charge_limit_mw", "discharge_limit_mw", "inflow_mw",
        "minimum_energy_mwh", "maximum_energy_mwh")


def evidence():
    plan = verified(PLAN, PIN)
    refs = {name: verified(BENCH/name, key) for name, key in plan["source_manifests_lf_sha256"].items()}
    review = refs["planning-bridge-2026-2050.json"]["continuous"]
    hours = refs["closed-loop-hours-8794.json"]["all_days"]
    totals = refs["closed-loop-all-8794-days.json"]
    require(review["start"] == plan["start_utc"] and review["end_exclusive"] == plan["end_exclusive_utc"]
            and review["quarters"] == totals["quarters"] == hours["quarters"] == plan["quarters"]
            and review["scenario_sha256"] == totals["control_sha256"] and totals["complete_horizon"]
            and review["assignment"]["bidding_zone_to_node"]["NO5"] == "NOS3"
            and review["assignment"]["bidding_zone_to_node"]["SE1"] == "SE01", "Different control study")
    return plan, review, hours, totals["control"]


def control(review):
    for file, field in ((ARCHIVE/"summary.json", "summary"), (ARCHIVE/"window_index.csv", "index"),
                        (CONFIG, "scenario"), (ARCHIVE/"scenario_windows.zip", "archive")):
        require(_sha256(file) == review[field+"_sha256"], f"Different control {file.name}")
    summary = json.loads((ARCHIVE/"summary.json").read_bytes())
    require(summary["scenario_sha256"] == review["scenario_sha256"] and not summary["variants"]
            and not summary["fixed_schedule_relief_mw"] and summary["intervals"] == review["quarters"]
            and summary["study"] == "conditional_chronological_scenario"
            and (summary["lookahead_hours"], summary["commit_hours"]) == (48, 24), "Unmatched scenario")
    # Only the frozen file layout is eligible. No profiles need to be decoded to account for achieved flows.
    with CONFIG.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as raw:
        left, right = raw.find(b',"profiles":'), raw.rfind(b',"phases":')
        require(0 < left < right, "Unexpected scenario metadata")
        meta = json.loads(raw[:left]+raw[right:])
    require(meta["initialize_dated_storage"] and meta["interpolate_dated_storage"] and len(meta["phases"]) == 6
            and meta["market"]["areas"] == summary["areas"], "Wrong opening stocks or geography")
    matrices = Accounting(meta["market"], meta["storage"])
    require((len(matrices.areas), len(matrices.names), matrices.offers.shape[1], matrices.sending.shape[1])
            == (120, 141, 1224, 192), "Unexpected system")
    return summary, matrices


def calendar(rows, plan):
    start = datetime.fromisoformat(plan["start_utc"])
    require(len(rows) == plan["windows"], "Wrong day count")
    for day, (stamp, count, number) in enumerate(rows):
        require(datetime.fromisoformat(stamp) == start+timedelta(days=day) and count == "96"
                and number == str(day+1), "Incorrect commitment sequence")
    require(start+timedelta(days=len(rows)) == datetime.fromisoformat(plan["end_exclusive_utc"]),
            "Wrong end of chronology")


def committed(archive, number, widths, length):
    """Exclude the next lookahead day even where the solver archived both days."""
    with np.load(BytesIO(archive.read(f"windows/{number}.npz")), allow_pickle=False) as raw:
        require(len(raw.files) == len(set(raw.files)), "Duplicate quarter field")
        block = {"initial_mwh": raw["initial_mwh"]}
        require(block["initial_mwh"].shape == (widths["energy"],), "Missing initial state")
        for field, width in widths.items():
            value = raw[field]
            require(value.shape == (length, width), f"Incorrect lookahead or columns in {field}")
            block[field] = value[:96]
    return block


def samples(days, labels, fields):
    result = {}
    for key in fields:
        result[key] = np.empty((days, len(labels)), dtype=np.float64)
    return result


def summarize(areas, water, book, system, dates):
    region = {}
    for i, name in enumerate(book.areas):
        region[name] = {k: float(v[:, i].max() if k == "peak_unserved_mw" else v[:, i].sum())
                        for k, v in areas.items()}
    stores = {}
    for i, key in enumerate(book.names):
        row = {}
        for field, values in water.items():
            series = values[:, i]
            if field == "opening_mwh":
                result = series[0]
            elif field.startswith(("end_", "closing_")):
                result = series[-1]
            elif field.startswith("minimum_"):
                result = series.min()
            elif field.startswith(("maximum_", "peak_")):
                result = series.max()
            else:
                result = series.sum()
            row[field] = float(result)
        stores[key] = row
    aggregates = {}
    for label, keys in (("annual", [str(d.year) for d in dates]),
                        ("seasonal", ["DJF MAM JJA SON".split()[(d.month%12)//3] for d in dates])):
        aggregates[label] = {}
        for key in sorted(set(keys)):
            mask = np.asarray(keys) == key
            aggregates[label][key] = dict(days=int(mask.sum()), system_hours=float(system[mask].sum()),
                                          unmet_mwh=float(areas["unmet_mwh"][mask].sum()))
    return dict(areas=region, storage=stores, unserved_mwh=float(areas["unmet_mwh"].sum()),
                system_hours=float(system.sum()), **aggregates)


def reconcile(results, review, summary, hours, totals):
    mwh = results["unserved_mwh"]
    require(abs(mwh-review["unserved_mwh"]) < TOL and abs(mwh-summary["market_unserved_mwh"]) < TOL
            and abs(mwh-totals["unserved_mwh"]) < 0.00051 and results["system_hours"] == hours["control"]["system_duration_h"],
            "Wrong system energy or duration")
    require(set(results["areas"]) == set(hours["regions"]), "Missing area")
    for area, values in results["areas"].items():
        recorded = hours["regions"][area]["control"]
        require(abs(values["unmet_mwh"]-recorded["mwh"]) < 0.00051
                and values["shortage_hours"] == recorded["duration_h"], f"Different shortage in {area}")
        gap = sum(values[k+"_mwh"] for k in ("power_gap", "inherited_stock_gap", "minimum_stock_gap", "unresolved"))
        require(abs(gap-values["unmet_mwh"]) < TOL, "Unreconciled shortage attribution")
    for field, measured in (("grid_charge_mwh", "charge_mwh"), ("grid_discharge_mwh", "discharge_mwh")):
        require(abs(sum(s[field] for s in results["storage"].values())-totals[measured]) < 0.00051,
                "Different aggregate storage throughput")
    check("closing stocks", max(abs(item["closing_mwh"]-summary["end_storage_mwh"][name])
                                for name, item in results["storage"].items()))


def scan(destination, plan, review, hours, totals):
    summary, book = control(review)
    with (ARCHIVE/"window_index.csv").open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        require(next(reader) == ["utc_start", "intervals", "window"], "Wrong index layout")
        rows = list(reader)
    calendar(rows, plan)
    days = len(rows)
    system = np.zeros(days)
    hard = sha256()
    previous = None
    worst = {}
    with ZipFile(ARCHIVE/"scenario_windows.zip") as archive:
        require(len(archive.infolist()) == len(set(archive.namelist())) == days, "Missing or duplicate day")
        for d in range(days):
            block = committed(archive, d+1, book.widths, 192 if d+1 < days else 96)
            for key in HARD:
                hard.update(block[key].astype("<f8", copy=False).tobytes())
            try:
                water, area, errors = book.account(block, previous)
            except ValueError as exc:
                raise ValueError(f"{rows[d][0]}: {exc}") from exc
            if d == 0:
                per_store = samples(days, book.names, water)
                per_area = samples(days, book.areas, area)
            for target, values in ((per_store, water), (per_area, area)):
                for key, row in values.items():
                    target[key][d] = row
            system[d] = STEP*(block["unserved"].sum(axis=1) > TOL).sum()
            previous = water["closing_mwh"].copy()
            for key, value in errors.items():
                worst[key] = max(worst.get(key, 0.), value)
            if (d+1) % 500 == 0:
                print(f"Checked {d+1}/{days} days", flush=True)
    dates = [datetime.fromisoformat(row[0])+timedelta(hours=1) for row in rows]
    results = summarize(per_area, per_store, book, system, dates)
    reconcile(results, review, summary, hours, totals)
    files = {}
    for label, columns, data in (("water", book.names, per_store), ("energy", book.areas, per_area)):
        file = destination/(label+".npz")
        with file.open("xb") as f:
            np.savez_compressed(f, start_utc=np.array([r[0] for r in rows]), identifiers=np.array(columns), **data)
        files[file.name] = _sha256(file)
    results.update(schema_version=1, plan_sha256=PIN, control_sha256=review["archive_sha256"],
                   quarters=days*96, hard_inputs_sha256=hard.hexdigest(), errors=worst, exports=files,
                   threshold_mwh=review["unserved_mwh"]/2)
    write(destination/"report.json", results)
    print("Physical ledger verified", _sha256(destination/"report.json"))


def run(name):
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,40}", name), "Unsafe folder name")
    sources = evidence()
    destination = ROOT/name
    destination.mkdir(parents=True, exist_ok=False)
    started = perf_counter()
    code = {p.name: sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            for p in (Path(__file__), Path(__file__).with_name("hydro_ledger.py"))}
    write(destination/"manifest.json", dict(plan_sha256=PIN, code=code, inputs=sources[1]))
    cost = {"completed": False, "purchases_eur": 0, "external_requests": 0}
    try:
        scan(destination, *sources)
        cost["completed"] = True
    except Exception as exc:
        cost["failure"] = str(exc)
        raise
    finally:
        cost["seconds"] = round(perf_counter()-started, 3)
        write(destination/"costs.json", cost)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    run(parser.parse_args().name)
