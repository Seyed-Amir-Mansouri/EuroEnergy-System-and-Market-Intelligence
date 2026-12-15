"""Acquire and verify commercial schedules and physical flows between DE-LU and SE4."""

import argparse
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import entsoe_evidence as api
from euroenergy.entsoe_schedule import API_URL, STEP, _read_direction
from euroenergy.national_periods import additional_periods, clock, periods
from euroenergy.nordic_meter_panel import _direction
from euroenergy.source_contract import VERSION
from euroenergy.sources import _sha256
from euroenergy.zonal_inputs import _capture_zonal_documents, _validation_queries


ARCHIVE = Path("raw/entsoe/de-lu-se4-2026")
LINK = ("DE-LU", "SE4")
EXISTING = {"march": "raw/entsoe/sweden-20260316-recheck-20261215",
            "august": "raw/nordic-independent/august/se-entsoe",
            "october": "raw/nordic-independent/october/se-entsoe"}


def requests_for(window):
    full = clock(window)
    return dict(_validation_queries(LINK, full[0], full[-1]+STEP))


def _header(window):
    full = clock(window)
    return {"schema_version": 1, "source": API_URL, "usage": "validation_only",
            "source_publication_history_verified": False, "terms": "https://www.entsoe.eu/data/transparency-platform/",
            "start_utc": full[0].isoformat(), "end_exclusive_utc": (full[-1]+STEP).isoformat(),
            "study": window, "unit": "MW", "areas": list(LINK)}


def acquire(output, *, routing=False, additional=False):
    from euroenergy.routing_plan import read_routing_plan

    if routing and additional:
        raise ValueError("Select one group of national comparison periods")
    windows = additional_periods() if additional else read_routing_plan()["windows"] if routing else periods()
    key = os.environ.get("ENTSOE_API_KEY")
    if not key:
        raise ValueError("Set ENTSOE_API_KEY for the directional exchange archive")
    output.mkdir(parents=True, exist_ok=False)
    for window in windows:
        queries = [(k, q) for k, q in requests_for(window).items()
                   if window not in EXISTING or q["documentType"] == "A11"]
        folder = output / window
        folder.mkdir()
        result = _capture_zonal_documents(queries, folder, {**_header(window), "files": {}}, key)
        issues = {name: v["issue"] for name, v in result["files"].items() if "issue" in v}
        print(window, len(queries), "requests", issues, flush=True)


# New meter and schedule receipts. The three reused A09 pairs must match the preceding inventory.
RECEIPTS = {
    "may": "4168be769167a62ddace21b4ba17d8840ce4c1f0c65e1932730ccf9be326e060",
    "late_november": "c9be40e0e5f7e2918ededf3a5a600f6e1ea62701d07a4334e5c778956bf4c2e0",
    "winter_trade": "9ed5409edb9052bd2482ff384f0f845976f9daf1f82a1e59960b42b7b5fcd577",
    "summer_trade": "1e6d826aaaca7586d39ca43d2b205256672d2689351d35142d1513336b723a41",
    "june": "a4038eae2c58db5aa06c55945cafabc8028ec23fdce06cf869fa97591ec9e0e7",
    "september": "7a3819a967c3408096e4b87aeffaa3ec00f3f3855024a527987e15cfedfa4ae9",
    "march": "a78b9439e171a9f98d69c12827360aa5bcba244f54bd4b78b5f62ed387e7a2e6",
    "july": "93cd64f25b79cf193673ca46618d4e881a0383522b01dbad9c658231f4dd6bdb",
    "august": "8bd713195378662c9b51b066ef4de42ddde4be07950f72a663e1d72cae6a5da6",
    "october": "f46c0ffb1b43ac749b0c1654cc68b583c4d8056a38610b77b436ba49e1837154",
    "november": "c4fcaaad4d07d067d358fbd3329b4a852a55bd371d75d41acc8f9ce4e0dfba5f",
}


def observations(data, window, previous):
    full = clock(window)
    batch = "capture-01" if window in periods() else "routing-01" if window in periods(routing=True) else "additional-01"
    folder = data / ARCHIVE / batch / window
    path = folder / "source-receipt.json"
    receipt = json.loads(path.read_bytes())
    queries = requests_for(window)
    expected = {k for k in queries if k.startswith("A11") or window not in EXISTING}
    if (_sha256(path) != RECEIPTS[window] or any(receipt[k] != v for k, v in _header(window).items())
            or set(receipt["files"]) != expected):
        raise ValueError(f"{window} has different Swedish and German exchange evidence")
    rows, values = [], {}
    for key, query in queries.items():
        kind, sides = key.split("-", 1)
        areas = sides.split("-to-")
        reused = key not in expected
        directory = data / EXISTING[window] if reused else folder
        manifest = directory / "source-receipt.json"
        entry = json.loads(manifest.read_bytes())["files"][key]
        raw = api._checked_xml(directory, key, query, entry)
        if kind == "A09":
            power = _read_direction(raw, *areas)
            if (not power.index.equals(full) or entry["native_resolutions"] != ["PT15M"]
                    or power.isna().any() or power.lt(0.).any()):
                raise ValueError("Invalid DE-LU and SE4 schedule")
        else:
            power = _direction(directory, key, entry, query, full)
        series = api._values_digest(power.dropna())
        if reused:
            matches = [r for r in previous if r["dataset"] == "A09" and r["areas"] == areas
                       and r["receipt_sha256"] == _sha256(manifest)]
            if (len(matches) != 1 or matches[0]["normalized_mw_sha256"] != series
                    or matches[0]["source_sha256"] != entry["sha256"]
                    or matches[0]["delivery_start_utc"] != full[0].isoformat()):
                raise ValueError("Prior A09 schedule differs from the original verified source")
        else:
            row = api.record(entry, kind, areas, full, power.dropna().index, "validation_only",
                             receipt["terms"], RECEIPTS[window])
            rows.append(dict(row, schema=VERSION, national_period=window, normalized_mw_sha256=series,
                             purpose="cross_reporter_check"))
        values[kind, *areas] = power
    a, b = LINK
    return rows, pd.DataFrame({kind: values[kind, a, b] - values[kind, b, a] for kind in ("A09", "A11")})


def compare(germany, sweden, official):
    """Report differences in MW with export from DE-LU to SE4 positive throughout."""
    if (not germany.index.equals(sweden.index) or not germany.index.equals(official.index)
            or len(official) != 1344 or list(official) != ["A09", "A11"]
            or not official.index.equals(pd.date_range(official.index[0], periods=1344, freq=STEP))
            or not np.isfinite(germany).all() or not np.isfinite(sweden).all()
            or not np.isfinite(official.A09).all() or np.isinf(official.A11).any()):
        raise ValueError("Unmatched trade, schedule and meter clocks or missing commercial values")
    quantities = official.assign(DE=germany, SE=sweden)
    result = {}
    for week, frame in (("calibration", quantities.iloc[:672]), ("evaluation", quantities.iloc[672:])):
        disagreements = (frame.DE-frame.SE).abs().gt(1e-6)
        report = {"disagreeing_quarters": int(disagreements.sum()),
                  "reported_zero_when_other_side_nonzero": {
                      key: int((frame[key].eq(0.) & disagreements).sum()) for key in ("DE", "SE")},
                  "nonzero_quarters": {k: int(frame[k].abs().gt(1e-6).sum()) for k in frame},
                  "missing_meter_utc": [t.isoformat() for t in frame.index[frame.A11.isna()]]}
        for a, b in (("DE", "SE"), ("DE", "A09"), ("SE", "A09"), ("A09", "A11"), ("DE", "A11"), ("SE", "A11")):
            error = (frame[a]-frame[b]).dropna()
            if error.empty:
                raise ValueError("No matching observations for a German and Swedish comparison")
            report[f"{a}_minus_{b}"] = {
                "quarters": len(error), "mae_mw": round(float(error.abs().mean()), 6),
                "mean_mw": round(float(error.mean()), 6), "max_absolute_mw": round(float(error.abs().max()), 6),
            }
        result[week] = report
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acquire", type=Path, required=True, metavar="NEW_DIRECTORY")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--routing", action="store_true", help="Only June and September 2026")
    group.add_argument("--additional", action="store_true", help="Italian and external trade study windows")
    args = parser.parse_args()
    acquire(args.acquire, routing=args.routing, additional=args.additional)
