"""Audit Nordic and Italian inputs and quantify Norwegian settlement differences on common quarters."""

import argparse
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import numpy as np
import pandas as pd

from euroenergy import entsoe_evidence as api
from euroenergy import routing_load, settlement, terna, zonal_inputs, zonal_retry
from euroenergy.entsoe_schedule import STEP
from euroenergy.routing_plan import GEOGRAPHY, PLAN_DIGEST, read_routing_plan
from euroenergy.settlement_replay import _danish_production
from euroenergy.sources import _sha256


def overlap(actual, settled):
    """Report differences in MW only on matched observations. Never insert settlement MW in actual demand."""
    if (not actual.index.equals(settled.index) or not actual.index.is_unique or actual.count() == 0
            or not np.isfinite(actual.dropna()).all() or not np.isfinite(settled).all()
            or actual.lt(0).any() or settled.lt(0).any()):
        raise ValueError("Invalid pair of demand clocks or values")
    diff = (settled - actual).dropna()
    return {"matched_quarters": len(diff), "a65_missing_utc": api._spans(actual.index[actual.isna()]),
            "settlement_only_quarters": int(actual.isna().sum()), "mae_mw": float(diff.abs().mean()),
            "settlement_minus_a65_mw": float(diff.mean()), "max_absolute_mw": float(diff.abs().max()),
            "a65_observed_mw_sha256": api._values_digest(actual.dropna()),
            "settlement_mw_sha256": api._values_digest(settled)}


def norway(geo, base, window, clock, consumption):
    registry = geo / "NO.json"
    folder = base / "no"
    retry = None
    if window in ("winter_trade", "summer_trade"):
        from euroenergy.external_validation_plan import norwegian_archive

        folder, retry = norwegian_archive(geo, base, window)
    elif window == "june":
        folder = base / "no-retry-1"
        retry = zonal_retry.verify(registry, base / "no", folder)
    report, fingerprint, unresolved = zonal_retry.inspect(registry, folder)
    if (unresolved or api._utc(report["start_utc"]) != clock[0]
            or api._utc(report["end_exclusive_utc"]) != clock[-1] + STEP):
        raise ValueError("Unresolved Norwegian receipt or incorrect delivery dates")
    load, production, schedules = {}, {}, {}
    for key in report["files"]:
        kind, area = key.split("-", 1)
        raw = (folder / (key+".xml")).read_bytes()
        if kind == "A65":
            series = routing_load.gaps(raw, area, clock)
            load[area] = overlap(series, consumption[area].load)
        elif kind == "A75":
            frame = zonal_inputs._actuals(raw, area, kind, clock)
            production[area] = {"quarters": len(frame), "components": list(frame),
                                "mw_sha256": api._values_digest(frame)}
        elif kind == "A09":
            values = zonal_inputs._read_direction(raw, *area.split("-to-"))
            if not values.index.equals(clock) or values.lt(0).any():
                raise ValueError("Invalid day-ahead schedule")
            schedules[area] = api._values_digest(values)
    missing = sum(item["settlement_only_quarters"] for item in load.values())
    if not missing:
        zonal_inputs.read_zonal_archive(registry, folder, clock)
    return {"receipt_sha256": fingerprint, "registry_sha256": report["registry_sha256"],
            "terms": report["terms"], "source": report["source"], "documents": len(report["files"]),
            "retry": retry, "complete": missing == 0, "missing_area_quarters": missing,
            "a65_vs_exp15": load, "a75": production, "a09_mw_sha256": schedules}


def danish(folder, clock):
    volumes, hashes = _danish_production(folder, clock)
    sources = {}
    for name in hashes:
        row = json.loads((folder / (name+".receipt.json")).read_bytes())
        start = clock[0] if "-calibration-" in name else clock[672]
        stop = start + 672*STEP
        expected = {"start": [start.strftime("%Y-%m-%dT%H:%M")], "end": [stop.strftime("%Y-%m-%dT%H:%M")],
                    "timezone": ["UTC"], "limit": ["500"]}
        if row["records"] != 336 or parse_qs(urlsplit(row["url"]).query) != expected:
            raise ValueError("Unexpected Energinet request or record count")
        api._utc(row["retrieved_utc"])
        sources[name] = row
    return {"product": "ProductionConsumptionSettlement", "sources": sources, "native_minutes": 60,
            "use": "Generation allocation shares by technology from hourly MWh",
            "normalized_sha256": {k: api._values_digest(v) for k, v in volumes.items()}}


def nordic_inputs(root, window, span, *, geography=GEOGRAPHY):
    clock = pd.date_range(span["calibration_start"], span["end_exclusive"], freq=STEP, inclusive="left")
    geo = root / "local" / geography / window
    base = root / "raw/nordic-independent" / window
    zones, sources = {}, {}
    for country, folder in (("SE", "se"), ("DK", "dk"), ("NO", "no-esett")):
        actuals, source = settlement.read_settlement(geo / (country+".json"), base / folder, clock)
        zones[country] = actuals
        sources[country] = {k: v for k, v in source.items() if k != "registry"}
        sources[country]["columns"] = {area: list(frame) for area, frame in actuals.items()}
        sources[country]["mw_sha256"] = {area: api._values_digest(frame) for area, frame in actuals.items()}
    return {"window": span, "quarters": len(clock),
            "esett": {"source": settlement.API, "terms": "https://opendata.esett.com/", "native_minutes": 15,
                      "use": {"NO": "corroboration only", "SE": "consumption shares and production",
                              "DK": "consumption shares only"}, "countries": sources},
            "energinet": danish(base / "energinet", clock),
            "norway": norway(geo, base, window, clock, zones["NO"])}


def inputs(root, window, span, acquire_italy=False, *, geography=GEOGRAPHY):
    info = nordic_inputs(root, window, span, geography=geography)
    clock = pd.date_range(span["calibration_start"], span["end_exclusive"], freq=STEP, inclusive="left")
    geo = root/"local"/geography/window
    italy = root / "raw/terna"
    if acquire_italy:
        for month in terna._months(clock):
            terna.acquire(italy, month, datasets=["TotalLoad"])
    demand, source = terna.demand(italy, clock)
    registry = geo / "IT.json"
    spec = json.loads(registry.read_bytes())
    if (spec["valid_from_utc"], spec["valid_to_utc"]) != (span["calibration_start"], span["end_exclusive"]):
        raise ValueError("Incorrect Italian registry validity")
    shares, capacity = terna.allocation(italy, spec, "GenerationPlants")
    if set(shares.index) != set(demand) or not np.allclose(shares.sum(), 1, atol=1e-12, rtol=0):
        raise ValueError("Invalid Italian allocation")
    return {**{k: v for k, v in info.items() if k != "norway"},
            "terna": {"registry_sha256": _sha256(registry), "TotalLoad": source, "native_minutes": 15,
                      "zones": list(demand), "mw_sha256": api._values_digest(demand),
                      "national_tolerance_mw": 0.01, "GenerationPlants_2024_allocation_proxy": capacity},
            "norway": info["norway"]}


def run(root, output, acquire_italy=False):
    results = {key: inputs(root, key, span, acquire_italy)
               for key, span in read_routing_plan()["windows"].items()}
    report = {"schema_version": 1, "plan_sha256": PLAN_DIGEST, "forecast_eligible": False,
              "source_publication_history_verified": False, "windows": results}
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")
    for key, row in results.items():
        flags = row["norway"]["a65_vs_exp15"]
        print(key, row["norway"]["missing_area_quarters"], "missing A65 observations",
              {k: round(v["mae_mw"], 3) for k, v in flags.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--acquire-italy", action="store_true")
    run(**vars(parser.parse_args()))
