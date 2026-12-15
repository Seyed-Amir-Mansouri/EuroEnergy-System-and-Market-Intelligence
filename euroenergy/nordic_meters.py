"""Meter checks for the Nordic historical study, separate from both LP and JAO post-coupling data."""

import argparse
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.entsoe_schedule import API_URL, EIC, STEP, _exchange_periods
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_domain import AC
from euroenergy.settlement_replay import great_belt_observations
from euroenergy.sources import _sha256
from euroenergy.svk_meter import read_svk_meters
from euroenergy.zonal_comparison import _scores
from euroenergy.zonal_flow import _meter_and_schedule
from euroenergy.zonal_inputs import _capture_zonal_documents, _validation_queries


EXTERNAL = ("FI--NO4", "NO1--SE3", "NO3--SE2", "NO4--SE1", "NO4--SE2",
            "DE-LU--NO2", "DK1--NO2", "NL--NO2")
GB = "GB--NO2"  # Fixed outside the coupled positions, still a physical connection.
DC = {"DE-LU--NO2": "NO2--NO2_NK", "DK1--NO2": "NO2--NO2_SK", "NL--NO2": "NO2--NO2_ND"}


def _queries(include_gb=False):
    for link in EXTERNAL + ((GB,) if include_gb else ()):
        for name, query in _validation_queries(link.split("--"), CLOCK[0], CLOCK[-1] + STEP):
            if query["documentType"] == "A11":
                yield name, query


def acquire_external(folder, *, include_gb=False):
    token = os.environ.get("ENTSOE_API_KEY")
    if not token:
        raise ValueError("Set ENTSOE_API_KEY for the directional meter requests")
    folder.mkdir(parents=True, exist_ok=False)
    report = {"schema_version": 1, "source": API_URL, "usage": "validation_only",
              "source_publication_history_verified": False, "terms": "https://www.entsoe.eu/data/transparency-platform/",
              "start_utc": CLOCK[0].isoformat(), "end_exclusive_utc": (CLOCK[-1] + STEP).isoformat(),
              "unit": "MW", "files": {}}
    _capture_zonal_documents(_queries(include_gb), folder, report, token)
    return _external(folder, include_gb=include_gb)


def _external(folder, *, include_gb=False):
    receipt = json.loads((folder / "source-receipt.json").read_bytes())
    if "files" in receipt:
        expected = dict(_queries(include_gb))
        if (receipt["schema_version"] != 1 or receipt["usage"] != "validation_only"
                or receipt["unit"] != "MW" or receipt["source_publication_history_verified"] is not False
                or set(receipt["files"]) != set(expected)):
            raise ValueError("Incomplete A11 validation archive")
        records = {}
        for key, entry in receipt["files"].items():
            if ("issue" in entry or entry["request"] != expected[key] or entry["native_resolutions"] != ["PT15M"]
                    or pd.Timestamp(entry["retrieved_utc"]).tzinfo is None):
                raise ValueError(f"Unverified A11 response {key}")
            records[key + ".xml"] = entry
    else:
        records = {r["file"]: r for r in receipt["series"]}
        if len(records) != len(receipt["series"]):
            raise ValueError("Repeated legacy A11 receipt entry")
    if (receipt["source"] != API_URL
            or pd.Timestamp(receipt["start_utc"]) != CLOCK[0]
            or pd.Timestamp(receipt["end_exclusive_utc"]) != CLOCK[-1] + STEP):
        raise ValueError("Invalid A11 source or delivery dates")

    def direction(a, b):
        name = f"A11-{a}-to-{b}.xml"
        if name not in records:
            raise ValueError(f"Missing Nordic meter {name}")
        item = records[name]
        path = folder / name
        query = {"documentType": "A11", "out_Domain": EIC[a], "in_Domain": EIC[b],
                 "periodStart": "202603230000", "periodEnd": "202603300000"}
        if (item["request"] != query or item["http_status"] != 200 or item.get("reason") or "issue" in item
                or item["sha256"] != _sha256(path) or item.get("origin", a) != a or item.get("destination", b) != b
                or item.get("native_minutes", [15]) != [15] or item.get("usable_quarters", len(CLOCK)) != len(CLOCK)):
            raise ValueError(f"Unverified Nordic meter {name}")
        blocks = []
        for start, end, step, values in _exchange_periods(path.read_bytes(), a, b, "A11"):
            if step != STEP:
                raise ValueError("Expected quarter-hourly meters")
            blocks.append(pd.Series(values, index=pd.date_range(start, end, freq=step, inclusive="left")))
        series = pd.concat(blocks, verify_integrity=True).sort_index()
        if not series.index.equals(CLOCK) or not np.isfinite(series).all() or series.lt(0).any():
            raise ValueError(f"Incomplete meter {name}")
        return series

    observed = {}
    for link in EXTERNAL + ((GB,) if include_gb else ()):
        a, b = link.split("--")
        observed[link] = direction(a, b) - direction(b, a)
    return pd.DataFrame(observed)


def measurements(data, evidence):
    root = Path(data) / "raw"
    external = root / "entsoe/norway-external-physical-march-2026"
    norway = root / "entsoe/no5-no2-20260323-20260330"
    sweden = root / "svk/physical-20260323-20260330"
    denmark = root / "energinet/march-2026-physical-exchange"
    meters = _external(external)
    meters["NO2--NO5"] = -_meter_and_schedule(norway, "NO5", "NO2", CLOCK)[0]
    svk = read_svk_meters(sweden, CLOCK)
    if set(svk) != {"SE1--SE2", "SE2--SE3", "SE3--SE4"} or svk.count().eq(0).any():
        raise ValueError("Missing Swedish cut observations")
    hourly, dk_hashes = great_belt_observations(denmark, CLOCK)
    evidence.update({folder.name: _sha256(folder / "source-receipt.json") for folder in (external, norway, sweden)})
    evidence.update(dk_hashes)
    return meters.join(svk), hourly


def cuts(projected):
    # JAO monitors the AC path and both ends of SouthWest Link separately.
    flows = projected[list(AC)].copy()
    flows["SE3--SE4"] += projected["SE3--SE3_SWL"]
    for border, terminal in DC.items():
        flows[border] = -projected[terminal]
    flows["DK1--DK2"] = projected["DK1--DK1_SB"]
    return flows


def compare_meters(meters, hourly, cases):
    result = {}
    for label, flows in cases.items():
        if not flows.index.equals(meters.index) or not np.isfinite(flows.to_numpy()).all():
            raise ValueError("Complete, aligned projections required")
        records = {k: _scores(meters[k].dropna(), flows.loc[meters[k].notna(), k]) for k in meters}
        observed = meters.stack()
        ac = meters[[k for k in meters if k in AC]].stack()
        fitted = flows[meters.columns].stack()
        series = flows["DK1--DK2"].resample("h").mean()
        result[label] = {"all_quarterly": _scores(observed, fitted.reindex(observed.index)),
                         "ac_cuts_including_parallel_swl": _scores(ac, fitted.reindex(ac.index)),
                         "by_cut": records, "great_belt_hourly": {k: _scores(hourly[k], series) for k in hourly}}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--acquire", action="store_true")
    parser.add_argument("--include-gb", action="store_true", help="Include both GB–NO2 physical directions")
    parser.add_argument("--compare-with", type=Path, help="Compare signed MW against an earlier capture")
    args = parser.parse_args()
    observed = (acquire_external if args.acquire else _external)(args.output, include_gb=args.include_gb)
    print(len(observed), "quarters on", len(observed.columns), "metered cuts")
    if args.compare_with:
        delta = (observed - _external(args.compare_with, include_gb=args.include_gb)).abs()
        print(int((delta > 1e-6).sum().sum()), "changed observations, maximum difference (MW)", delta.max().max())
