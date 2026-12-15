"""Independently recover the storage comparison from raw NPZ prices and unserved power."""

import argparse
import csv
from datetime import datetime, timedelta, timezone
import hashlib
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from euroenergy.sources import _sha256


REFERENCE = Path("docs/benchmarks")
CONTROL = Path("outputs/data-foundation/commodities/other-non-res/continuous-2026-2050-resumed")
SPLIT = Path("outputs/data-foundation/eraa-closed-loop/split-01")
TABLE = "window_index.csv"
DATA = "scenario_windows.zip"
DAYS = 8794
START = datetime(2026, 12, 3, 23, tzinfo=timezone.utc)
STUDIES = (180, 731, 2557, 3653, 4397, 5479, 7305)
TOLERANCE = 1e-5


def read(path):
    return json.loads(path.read_bytes())


def check_index(file, days):
    with file.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    if len(rows) != days+1 or rows[0] != ["utc_start", "intervals", "window"]:
        raise ValueError("Unexpected archive index")
    for number, (stamp, length, window) in enumerate(rows[1:]):
        if (datetime.fromisoformat(stamp) != START+timedelta(days=number)
                or length != "96" or window != str(number+1)):
            raise ValueError("Gap, duplicate or uncommitted window")


def check_archives(control, split, full, reports):
    review = read(REFERENCE/"planning-bridge-2026-2050.json")["continuous"]
    old = read(control/"summary.json")
    clock = read(split/"summary.json") if full else read(split/"checkpoint.json")["settings"]
    if (_sha256(control/"summary.json") != review["summary_sha256"] or len(set(old["areas"])) != 120
            or any(t[k] != expected for t in (old, clock) for k, expected in {
                "start": START.isoformat(), "lookahead_hours": 48, "variants": [],
                "end_exclusive": (START+timedelta(days=DAYS)).isoformat()}.items())
            or any(r["control_sha256"] != old["scenario_sha256"] or r["split_sha256"] != clock["scenario_sha256"]
                   for r in reports.values())):
        raise ValueError("Different scenario settings or area order")
    if full:
        audit = read(split.parent/"continuous-audit.json")
        if (audit["quarters"] != DAYS*96 or audit["configuration_sha256"] != clock["scenario_sha256"]
                or audit["planning_assignment"] != review["assignment"] or clock["areas"] != old["areas"]):
            raise ValueError("Missing or different complete physical audit")
        revised = {TABLE: audit["index_sha256"], DATA: audit["archive_sha256"]}
        length = DAYS
    else:
        checkpoint = read(split/"checkpoint.json")
        revised = checkpoint["sha256"]
        length = checkpoint["progress"]["solved"]
        if (revised[DATA] != "9da22a6d0bc8d08d07268745694cfd89b768e518dce28fe4bc83bbc2177dc2fd"
                or length != 7310 or checkpoint["progress"]["offset"] != length*96 or clock["use_cache"]
                or clock["planning_registry_sha256"] != review["assignment"]["canonical_sha256"]):
            raise ValueError("Different twenty-year checkpoint")
    original = {TABLE: review["index_sha256"], DATA: review["archive_sha256"]}
    for folder, hashes, n in [(control, original, DAYS), (split, revised, length)]:
        check_index(folder/TABLE, n)
        if any(_sha256(folder/key) != hashes[key] for key in (DATA, TABLE)):
            raise ValueError("Different window archive or index hash")
    return old["areas"], original, revised, length


def committed(archive, day, width):
    """Read the first 96 quarters and discard every uncommitted lookahead quarter."""
    with np.load(BytesIO(archive.read(f"windows/{day}.npz")), allow_pickle=False) as data:
        mw, prices = [np.asarray(data[key][:96], dtype=float) for key in ("unserved", "price")]
    if (mw.shape != (96, width) or prices.shape != mw.shape or not np.isfinite(prices).all()
            or not np.isfinite(mw).all() or mw.min() < -TOLERANCE):
        raise ValueError("Invalid committed price or shortage data")
    return mw, prices


def daily(left, right):
    power, prices = (np.stack(pair) for pair in zip(left, right, strict=True))
    width = power.shape[-1]
    by_hour = power.reshape(2, 24, 4, width)
    affected = (by_hour > TOLERANCE).sum(axis=2)
    total = power.sum(axis=-1)
    hourly = total.reshape(2, 24, 4)
    delta = (total[1]-total[0])/4
    price_delta = prices[1]-prices[0]
    return dict(mwh=power.sum(axis=1)/4, duration_h=(affected.sum(axis=1)/4),
                hours_touched=(affected > 0).sum(axis=1), partial_hours=((affected > 0) & (affected < 4)).sum(axis=1),
                system_hours=(total > TOLERANCE).sum(axis=1)/4,
                system_partial_hours=((hourly.max(axis=2) > TOLERANCE) & (hourly.min(axis=2) <= TOLERANCE)).sum(axis=1),
                peak_mw=total.max(axis=1), hourly_peak_mw=hourly.mean(axis=2).max(axis=1),
                quarter_price_mae=np.abs(price_delta).mean(axis=0),
                hourly_price_mae=np.abs(price_delta.reshape(24, 4, width).mean(axis=1)).mean(axis=0),
                higher=int((delta > TOLERANCE).sum()), lower=int((delta < -TOLERANCE).sum()))


def compare_prefix(metrics, areas, n, benchmark):
    if (benchmark["quarters"] != n*96 or benchmark["areas"] != len(areas)
            or benchmark["start"] != START.isoformat() or benchmark["complete_horizon"] != (n == DAYS)
            or benchmark["end_exclusive"] != (START+timedelta(days=n)).isoformat()):
        raise ValueError("Mismatched study window")
    rows = benchmark["areas_with_unserved_energy"]
    if not set(rows).issubset(areas):
        raise ValueError("Unknown planning area")
    errors = []
    for i, key in enumerate(("control", "split")):
        actual = metrics["mwh"][:n, i].sum(axis=0)
        duration = metrics["duration_h"][:n, i].sum(axis=0)
        expected = [rows[a][key+"_mwh"] if a in rows else 0. for a in areas]
        expected_hours = [rows[a][key+"_hours"] if a in rows else 0. for a in areas]
        errors.extend(np.abs(actual-expected))
        errors.append(abs(actual.sum()-benchmark[key]["unserved_mwh"]))
        if not np.array_equal(duration, expected_hours):
            raise ValueError(f"Different regional shortage duration in {key}, day {n}")
    price = metrics["quarter_price_mae"][:n].mean(axis=0)
    key = "mean_absolute_price_change_eur_per_mwh"
    errors_price = [abs(price.mean()-benchmark[key])]
    errors_price.extend(abs(price[i]-rows[a][key]) for i, a in enumerate(areas) if a in rows)
    if (not np.isfinite(errors+errors_price).all() or max(errors) > .00051 or max(errors_price) > .00000051):
        raise ValueError(f"Different shortage or price comparison through day {n}")
    return dict(days=n, maximum_mwh_error=round(float(max(errors)), 9),
                maximum_price_difference_error=round(float(max(errors_price)), 10), area_durations_identical=True)


def describe(metrics, first, stop, areas, regional=False):
    segment = {k: v[first:stop] for k, v in metrics.items()}
    if not 0 <= first < stop <= len(metrics["higher"]):
        raise ValueError("Invalid annual time slice")
    quarter = segment["quarter_price_mae"].mean(axis=0)
    hourly = segment["hourly_price_mae"].mean(axis=0)
    if np.any(hourly > quarter+1e-8):
        raise ValueError("Averaging prices before taking differences cannot increase MAE")
    result = dict(start=(START+timedelta(days=first)).isoformat(), end_exclusive=(START+timedelta(days=stop)).isoformat(),
                  quarters=(stop-first)*96, higher_system_shortage_quarters=int(segment["higher"].sum()),
                  lower_system_shortage_quarters=int(segment["lower"].sum()),
                  quarter_price_difference_eur_per_mwh=round(float(quarter.mean()), 6),
                  hourly_price_difference_eur_per_mwh=round(float(hourly.mean()), 6))
    for j, key in enumerate(("control", "split")):
        result[key] = dict(unserved_mwh=round(float(segment["mwh"][:, j].sum()), 3),
                           system_duration_h=float(segment["system_hours"][:, j].sum()),
                           system_partial_hours=int(segment["system_partial_hours"][:, j].sum()),
                           peak_shortfall_mw=round(float(segment["peak_mw"][:, j].max()), 3),
                           peak_hourly_shortfall_mw=round(float(segment["hourly_peak_mw"][:, j].max()), 3),
                           affected_area_hours=int(segment["hours_touched"][:, j].sum()),
                           partially_affected_area_hours=int(segment["partial_hours"][:, j].sum()),
                           duration_area_hours=float(segment["duration_h"][:, j].sum()))
    result["unserved_change_mwh"] = round(float(np.diff(segment["mwh"], axis=1).sum()), 3)
    if regional:
        data = {}
        for i, area in enumerate(areas):
            row = dict(quarter_price_difference_eur_per_mwh=round(float(quarter[i]), 6),
                       hourly_price_difference_eur_per_mwh=round(float(hourly[i]), 6))
            for j, key in enumerate(("control", "split")):
                row[key] = {name: round(float(segment[name][:, j, i].sum()), 3)
                            for name in ("mwh", "duration_h", "hours_touched", "partial_hours")}
            data[area] = row
        result["regions"] = data
    return result


def annual(metrics, areas):
    days = len(metrics["higher"])
    boundaries = [0]
    while True:
        year = START.year+len(boundaries)
        next_year = (datetime(year, 1, 1, tzinfo=timezone.utc)-timedelta(hours=1)-START).days
        boundaries.append(min(next_year, days))
        if next_year >= days:
            break
    periods = [describe(metrics, first, stop, areas) for first, stop in zip(boundaries, boundaries[1:])]
    full = describe(metrics, 0, days, areas, regional=True)
    for k in ("control", "split"):
        if (sum(p[k]["system_duration_h"] for p in periods) != full[k]["system_duration_h"]
                or abs(sum(p[k]["unserved_mwh"] for p in periods)-full[k]["unserved_mwh"]) > .001*len(periods)):
            raise ValueError("Annual comparison changed the horizon totals")
    return full, periods


def audit(control, split, complete_report=None):
    files = {d: REFERENCE/f"closed-loop-first-{d}-days.json" for d in STUDIES}
    full = complete_report is not None
    if full:
        files[DAYS] = complete_report
    reports = {n: read(file) for n, file in files.items()}
    areas, old, updated, split_days = check_archives(control, split, full, reports)
    results = []
    with ZipFile(control/DATA) as a, ZipFile(split/DATA) as b:
        for archive, n in [(a, DAYS), (b, split_days)]:
            if archive.namelist() != [f"windows/{day}.npz" for day in range(1, n+1)]:
                raise ValueError("Invalid, repeated or missing archives")
        for day in range(1, max(files)+1):
            results.append(daily(committed(a, day, len(areas)), committed(b, day, len(areas))))
            if day in files:
                print(day, flush=True)
    metrics = {k: np.stack([r[k] for r in results]) for k in results[0]}
    checks = [dict(compare_prefix(metrics, areas, n, r), benchmark_sha256=hashlib.sha256(
        files[n].read_bytes().replace(b"\r\n", b"\n")).hexdigest()) for n, r in reports.items()]
    combined, annual_results = annual(metrics, areas)
    return dict(schema_version=1, complete_horizon=full, study="storage_split_archive_comparison",
                control_files=old, split_files=updated, prices_are_scenario_differences=True,
                calendar="January boundary at 23:00 UTC on 31 December", committed_quarters_per_window=96,
                positive_mw_threshold=TOLERANCE, system_change_mwh_threshold=TOLERANCE,
                prefix_checks=checks, all_days=combined, annual=annual_results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control", type=Path, default=CONTROL)
    parser.add_argument("--split", type=Path, default=SPLIT/"checkpoint-7305")
    parser.add_argument("--complete-report", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.control, args.split, args.complete_report)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(result, out, sort_keys=True, indent=2, allow_nan=False)
        out.write("\n")
    print(result["all_days"]["quarters"], "committed quarters verified")
