"""Cross-check March restrictions using one-minute parent and machine availability arrays."""

import argparse
from collections import defaultdict
import csv
from datetime import datetime, timedelta
from io import TextIOWrapper
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.zone_outage_audit import CLOCK, MODES, OUTAGES, PRODUCTS, ZONES, read_register
from euroenergy.sources import _sha256


def direct(folder, outputs):
    _, _, ratings = read_register(folder)
    keys = {}
    for z, group in ratings.items():
        for parent, r in group.items():
            keys[r["zone_eic"], "PRODUCTION", parent] = (z, parent, None, r)
            for u, machine in r["units"].items():
                keys[r["zone_eic"], "GENERATION", u] = (z, parent, u, machine)
    codes = {k[0] for k in keys}
    by_notice = defaultdict(lambda: defaultdict(list))
    with ZipFile(OUTAGES) as archive, TextIOWrapper(archive.open(OUTAGES.stem+".csv"), encoding="utf-8-sig") as file:
        for r in csv.DictReader(file, delimiter="\t"):
            if r["AreaTypeCode"] == "BZN" and r["AreaCode"] in codes:
                by_notice[r["InstanceCode"]][int(r["Version"])].append(r)
    log = json.loads((outputs/"verified.json").read_bytes())
    if log["outage_sha256"] != _sha256(OUTAGES):
        raise ValueError("Different outage archive")
    for mode in MODES:
        daily = []
        for offset in range(7):
            begin = datetime(2026, 3, 23)+timedelta(days=offset)
            end = begin+timedelta(days=1)
            latest = begin-timedelta(days=1) if mode == "previous_midnight" else datetime.max
            limits = defaultdict(dict)
            for history in by_notice.values():
                possible = [k for k, v in history.items()
                            if datetime.fromisoformat(v[0]["VersionPublicationTimestamp(UTC)"]) <= latest]
                if not possible:
                    continue
                for r in history[max(possible)]:
                    if r["Status"] != "Active" or (mode == "current_flag_only" and r["OldVersion"] != "false"):
                        continue
                    key = (r["AreaCode"], r["AssetType"], r["AssetCode"])
                    if key not in keys:
                        continue
                    zone, parent, unit, data = keys[key]
                    if PRODUCTS.get(data["technology"]) != r["ProductionType"]:
                        continue
                    a = max(begin, datetime.fromisoformat(r["StartTimeSeries(UTC)"]))
                    b = min(end, datetime.fromisoformat(r["EndTimeSeries(UTC)"]))
                    if a >= b:
                        continue
                    if a.second or b.second or a.microsecond or b.microsecond:
                        raise ValueError("Minute check requires exact minute boundaries")
                    lo, hi = int((a-begin).total_seconds()/60), int((b-begin).total_seconds()/60)
                    available = limits[zone, parent].setdefault(unit, np.full(1440, data["capacity_mw"]))
                    available[lo:hi] = np.minimum(available[lo:hi], float(r["AvailableCapacity[MW]"]))
            result = pd.DataFrame(0., index=range(1440), columns=ZONES)
            for (zone, parent), machines in limits.items():
                record = ratings[zone][parent]
                total = record["capacity_mw"]
                available = sum(machines.get(u, m["capacity_mw"]) for u, m in record["units"].items())
                result[zone] += total-np.minimum(machines.get(None, total), available)
            daily.append(result.values.reshape(96, 15, len(ZONES)).mean(axis=1))
        file = outputs/(mode+".csv")
        frame = pd.read_csv(file, index_col="utc_start", parse_dates=True)
        if (not frame.index.equals(CLOCK) or tuple(frame.columns) != ZONES
                or _sha256(file) != log["profile_files"][file.name]):
            raise ValueError("Different quarter-hour profile")
        computed = np.vstack(daily)
        np.testing.assert_allclose(frame.values, computed, rtol=0., atol=1e-7)
        np.testing.assert_allclose(computed.sum()/4, log["cases"][mode]["combined_restriction_mwh"], rtol=0., atol=1e-6)
        print(mode, computed.size, float(abs(computed-frame.values).max()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--outputs", type=Path, required=True)
    direct(**vars(parser.parse_args()))
