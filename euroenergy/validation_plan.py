"""Audit the fixed historical comparison design without opening any market observations."""

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from euroenergy.grid_zones import AVAILABLE, COUNTRY_OVERRIDE, END, START, _read_electrical_assignments
from euroenergy.zonal_inputs import check_registry_portfolio, read_registry


PLAN_SHA256 = "ec05fbdf2ceaf9f09e7d0fde66243a0cd1a7f09bedb8d700dd938cca2681c122"


def read_plan(path):
    raw = Path(path).read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != PLAN_SHA256:
        raise ValueError("Comparison design differs from the frozen 2026 plan")
    return json.loads(raw)


def _windows(plan):
    for name, window in plan["windows"].items():
        first, start, end = [pd.Timestamp(window[k]) for k in ("calibration_start", "start", "end_exclusive")]
        yield name, first, start, end


def check_geography(plan, registries, country_assignments, *, plan_sha256=PLAN_SHA256):
    """Select non-overlapping registry vintages for each prescribed calibration and study interval."""
    required = plan["cases"][plan["reference"]]["splits"]
    records = [read_registry(path) for path in registries]
    if any(item["country"] not in required for item, _ in records):
        raise ValueError("Unexpected country in independent market registry set")
    assignments = Path(country_assignments)
    raw = assignments.read_bytes()
    buses = _read_electrical_assignments(assignments, raw)
    settings = plan["model"]
    if COUNTRY_OVERRIDE not in buses:
        raise ValueError("Expected electrical country corrections")
    windows = {}
    for name, first, start, end in _windows(plan):
        eligible = [(s, digest) for s, digest in records if
                    pd.Timestamp(s["valid_from_utc"]) < end and pd.Timestamp(s["valid_to_utc"]) > first]
        check_registry_portfolio([spec for spec, _ in eligible], first, end)
        active = {s["country"]: digest for s, digest in eligible}
        missing = sorted(set(required) - active.keys())
        selected = buses.loc[buses[START].le(first) & buses[END].ge(end) & buses[AVAILABLE].le(first)
                             & buses[COUNTRY_OVERRIDE].notna()]
        corrections = dict(zip(selected.bus_id, selected[COUNTRY_OVERRIDE], strict=True))
        correction_ok = (corrections == settings["country_corrections"]
                         and selected.grid_buses_sha256.eq(settings["grid_buses_sha256"]).all())
        windows[name] = {
            **plan["windows"][name], "expected_quarters": int((end-start)/pd.Timedelta(minutes=15)),
            "registry_sha256": active, "missing_registries": missing, "corrections_in_window": bool(correction_ok),
            "dated_metadata_complete": bool(not missing and correction_ok),
        }
    return {
        "schema_version": 1, "plan_sha256": plan_sha256, "country_manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "scope": "Registry and assignment metadata only. No observation, meter, crosswalk or outcome files opened.",
        "windows": windows,
    }


def check_cases(plan, folders, summaries):
    """Reject substituted dates, changed model choices or missing controls before comparing exports."""
    window = check_settings(plan, folders, summaries)
    for folder, run in zip(folders, summaries, strict=True):
        if len(run["market_areas"]) != plan["cases"][folder.name]["areas"]:
            raise ValueError(f"{folder.name} differs from the frozen historical configuration")
    return window


def check_settings(plan, folders, summaries):
    """Check all settings except coverage. Only check_cases qualifies a frozen comparison."""
    names = [folder.name for folder in folders]
    if names[0] != plan["reference"] or set(names) != set(plan["cases"]) or len(set(names)) != len(names):
        raise ValueError("Supply all frozen configurations with the full geography reference first")
    first = summaries[0]
    dates = {key: pd.Timestamp(first[key]) for key in ("calibration_start", "start", "end_exclusive")}
    windows = [name for name, a, b, c in _windows(plan) if (a, b, c) == tuple(dates.values())]
    if len(windows) != 1:
        raise ValueError("Use the exact frozen calibration and replay weeks")
    frozen = plan["model"]
    for name, run in zip(names, summaries, strict=True):
        case = plan["cases"][name]
        entries = ([run["zonal_reconstruction"]] if "zonal_reconstruction" in run else [])
        entries += run.get("additional_zonal_reconstructions", [])
        specs = [entry["registry"] for entry in entries]
        check_registry_portfolio(specs, dates["calibration_start"], dates["end_exclusive"])
        corrections = run["bus_country_assignments"]
        buses = {row["bus_id"]: row["country_override"] for row in corrections["assignments"]}
        for row in corrections["assignments"]:
            if (not pd.Timestamp(row[START]) <= dates["calibration_start"] < dates["end_exclusive"] <= pd.Timestamp(row[END])
                    or pd.Timestamp(row[AVAILABLE]) > dates["calibration_start"]):
                raise ValueError("Electrical correction is outside its evidence window")
        if (any(pd.Timestamp(run[key]) != value for key, value in dates.items())
                or pd.Timestamp(run["input_archive_end_exclusive"]) != dates["end_exclusive"]
                or run["replay_intervals"] != 672
                or pd.Timestamp(run["grid_interval"]) != dates["start"] + pd.Timedelta(
                    hours=frozen["grid_snapshot_hours_after_start"])
                or any(run[key] != frozen[key] for key in ("offer_case", "offer_assumptions", "transfer_case"))
                or any(run.get(key) for key in ("hvdc_ratings_sha256", "flow_based_domain", "alegro_route_limits",
                                                "day_ahead_exchange_overrides"))
                or corrections["grid_buses_sha256"] != frozen["grid_buses_sha256"]
                or buses != frozen["country_corrections"] or len(buses) != len(corrections["assignments"])
                or [spec["country"] for spec in specs] != case["splits"]):
            raise ValueError(f"{name} differs from the frozen historical configuration")
        for entry in entries:
            country = entry["registry"]["country"]
            has_reservoir_price = "reservoir_calibration_median_eur_per_mwh" in entry
            if country == "NO" and has_reservoir_price != frozen["norwegian_reservoir_price_proxy"]:
                raise ValueError("Unexpected Norwegian reservoir price sensitivity")
            if country in ("SE", "DK") and entry["settlement_demand"] != frozen["settlement_demand"]:
                raise ValueError("Unexpected Nordic settlement demand option")
            if country == "DK" and not entry.get("energinet_sha256"):
                raise ValueError("Danish allocation requires Energinet production")
            if country == "SE" and (
                entry["transfer_proxy"]["forward_reverse_mw"] != frozen["swedish_transfer"]
                or set(entry["reservoir_calibration_median_eur_per_mwh"]) != set(entry["registry"]["zones"])
            ):
                raise ValueError("Changed Swedish transfer or hydro assumptions")
            if country == "IT":
                absolute = case["italian_load"] == "MarketLoad"
                wanted = {"MarketLoad" if absolute else "TotalLoad", frozen["italian_allocation"]}
                if entry["absolute_load"] != absolute or set(entry["terna"]) != wanted:
                    raise ValueError("Changed Italian demand or allocation assumptions")
    return windows[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--registries", nargs="+", required=True)
    parser.add_argument("--country-assignments", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = check_geography(read_plan(args.plan), args.registries, args.country_assignments)
    encoded = json.dumps(report, indent=2, allow_nan=False) + "\n"
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8") as file:
        file.write(encoded)
    print(json.dumps({key: value["dated_metadata_complete"] for key, value in report["windows"].items()}))
