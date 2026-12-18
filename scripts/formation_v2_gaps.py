"""Audit the historical interpolation and production gaps without filling any of them."""

import argparse
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import numpy as np
import pandas as pd

from euroenergy.history import _series_frame
from euroenergy.routing_inventory import verified
from euroenergy.settlement_replay import _danish_frame
from euroenergy.sources import _sha256, market_folder
from euroenergy.validation_archive import write
from scripts.formation_dependencies import paths, same
from scripts.formation_development import file_digest
from scripts.formation_inputs import WEEKS, load
from scripts.formation_plan import digest
from scripts.formation_v2_plan import OUTPUT, registered
from scripts.verify_foundation import BENCH, require


ZONES = ["DK1", "DK2"]
FIELDS = {
    "Wind onshore": ["OnshoreWindLt50kW_MWh", "OnshoreWindGe50kW_MWh"],
    "Wind offshore": ["OffshoreWindLt100MW_MWh", "OffshoreWindGe100MW_MWh"],
    "Solar": ["SolarPowerLt10kW_MWh", "SolarPowerGe10Lt40kW_MWh", "SolarPowerGe40kW_MWh"],
}
STEP = pd.Timedelta(minutes=15)


def public_power(folder, manifest, country, clock, fields):
    """Check the pinned request before decoding the national time series."""
    suffix = f"/public_power/{country}.json"
    row, = [r for r in manifest if r["path"].replace(chr(92), "/").endswith(suffix)]
    start, end = [t.strftime("%Y-%m-%dT%H:%MZ") for t in (clock[0], clock[-1]+STEP)]
    path = folder / "public_power" / f"{country}.json"
    require(row["url"] == "https://api.energy-charts.info/public_power" and row["status"] == "available"
            and row["parameters"] == dict(start=start, end=end, country=country.lower())
            and _sha256(path) == row["sha256"], "Unexpected public_power request or file")
    raw = json.loads(path.read_bytes())
    columns = [r for r in raw["production_types"] if r["name"] in fields]
    data = {r["name"]: r["data"] for r in columns}
    require(len(data) == len(columns) and set(data) == set(fields), "Missing or duplicate production category")
    frame, minutes = _series_frame(raw, data, clock)
    require(minutes in (15, 30, 60) and not np.isinf(frame.to_numpy()).any(), "Invalid public_power observations")
    native = pd.to_datetime(raw["unix_seconds"], unit="s", utc=True)
    # Archives can include the endpoint. It never enters the half-open study.
    expected = pd.date_range(clock[0], clock[-1]+STEP, freq=pd.Timedelta(minutes=minutes))
    if country == "DK" and clock[0] == pd.Timestamp("2026-11-02T00:00Z"):
        expected = expected[:224]
    require(native.equals(expected), "Different raw input timeline")
    return frame, dict(sha256=row["sha256"], native_minutes=minutes,
                       local_file_time_utc=row.get("local_file_time_utc"), revision=None,
                       raw_timestamps=len(raw["unix_seconds"]))


def settlement(folder, part, clock, pinned):
    name = f"ProductionConsumptionSettlement-{part}-limit500"
    receipt = folder / f"{name}.receipt.json"
    meta = json.loads(receipt.read_bytes())
    start, end = [t.strftime("%Y-%m-%dT%H:%M") for t in (clock[0], clock[-1]+STEP)]
    expected = dict(start=[start], end=[end], timezone=["UTC"], limit=["500"])
    require(parse_qs(urlsplit(meta["url"]).query) == expected and meta["sha256"] == pinned[name]
            and _sha256(folder/f"{name}.json") == pinned[name], "Unexpected Danish settlement period or file")
    records, hashes = _danish_frame(folder, [part])
    hours = clock[::4]
    require(hashes[name] == pinned[name] and len(records) == 2*len(hours), "Wrong settlement coverage")
    grouped = {}
    for fuel, fields in FIELDS.items():
        values = records[fields]
        require(np.isfinite(values.to_numpy()).all() and values.ge(0).all().all(), "Invalid settlement MWh")
        matrix = records.assign(mwh=values.sum(axis=1)).pivot(index="utc", columns="PriceArea", values="mwh")
        require(matrix.index.equals(hours) and matrix.notna().all().all(), "Unmatched DK1 or DK2 hours")
        grouped[fuel] = matrix[ZONES]
    return grouped, dict(sha256=hashes[name], receipt_sha256=file_digest(receipt),
                         retrieved_utc=meta.get("retrieved_utc"), response_date=meta.get("date"),
                         last_modified=meta.get("last_modified"), revision=None)


def hourly_comparison(national_mw, areas_mwh):
    """Only integrate MW across complete hours. A missing quarter never gets a residual."""
    clock = national_mw.index
    require(len(clock) and str(clock.tz) == "UTC" and len(clock) % 4 == 0 and clock[0] == clock[0].floor("h")
            and clock.equals(pd.date_range(clock[0], periods=len(clock), freq=STEP, tz="UTC"))
            and areas_mwh.index.equals(clock[::4]) and list(areas_mwh.columns) == ZONES,
            "Unmatched native clocks or areas")
    require(np.isfinite(areas_mwh.to_numpy()).all() and areas_mwh.ge(0).all().all()
            and np.isfinite(national_mw.dropna()).all(), "Invalid energy comparison")
    observed = national_mw.resample("h").count()
    complete, absent = observed == 4, observed == 0
    partial = ~(complete | absent)
    energy = national_mw.resample("h").sum(min_count=4)/4
    difference = areas_mwh.sum(axis=1)[complete] - energy[complete]
    return dict(complete_hours=int(complete.sum()), missing_hours=int(absent.sum()),
                partial_hours=int(partial.sum()), partial_missing_quarters=int((4-observed[partial]).sum()),
                zero_quarters=int(national_mw.eq(0).sum()), missing_quarters=int(national_mw.isna().sum()),
                settlement_mwh_missing_hours=areas_mwh[absent].sum().to_dict(),
                settlement_mwh_complete_hours=areas_mwh[complete].sum().to_dict(),
                national_mwh_complete_hours=float(energy[complete].sum()) if complete.any() else None,
                complete_bias_mwh=float(difference.mean()) if complete.any() else None,
                complete_mae_mwh=float(difference.abs().mean()) if complete.any() else None,
                missing_utc=[t.isoformat() for t in clock[national_mw.isna()]])


def trace_gaps(frames, evidence, national, joint):
    study = national.clock
    missing, demand = {}, {}
    for key, row in evidence["national_gaps"]["proxy"].items():
        country, fuel = key.split("/", 1)
        raw = frames[country].loc[study, fuel]
        gaps = raw.index[raw.isna()]
        require(len(gaps) == row["missing"] and int(raw.lt(0).sum()) == row["negative"], "Different missing cells")
        column = national.offers.index.get_loc(key)
        same(national.values["available_mw"][:, column], raw.clip(lower=0).fillna(0), "legacy proxy")
        missing[key] = [t.isoformat() for t in gaps]
    for country, count in evidence["national"]["interpolated_by_area"].items():
        raw = frames[country].Load
        gaps = study[raw.loc[study].isna()]
        left = raw.index.to_series().where(raw.notna()).ffill().loc[gaps]
        right = raw.index.to_series().where(raw.notna()).bfill().loc[gaps]
        require(len(gaps) == count and (right-left <= 13*STEP).all(), "Different load gap or missing endpoint")
        values = raw.interpolate(method="time", limit_area="inside").loc[gaps]
        for replay in (national, joint):
            areas = ZONES if replay is joint and country == "DK" else [country]
            columns = replay.areas.get_indexer(areas)
            require((columns >= 0).all(), "Unmapped demand")
            same(replay.values["demand_mw"][study.get_indexer(gaps)][:, columns].sum(axis=1), values,
                 "interpolated load")
        demand[country] = [dict(utc=t.isoformat(), left_utc=left[t].isoformat(), right_utc=right[t].isoformat())
                           for t in gaps]
    return missing, demand


def audit_week(key, window, evidence):
    national, joint = (load(key, role) for role in ("national-eur", "joint"))
    require(national.clock.equals(joint.clock) and national.fingerprint == joint.fingerprint ==
            window["comparison_sha256"], "Control clocks or hashes differ")
    clock = pd.date_range(window["calibration_start"], window["end_exclusive"], freq=STEP,
                          inclusive="left", tz="UTC")
    require(len(clock) == 1344 and clock[672:].equals(joint.clock), "Unregistered replay clock")
    root = Path("data")
    folder = market_folder(root, *(t.strftime("%Y-%m-%dT%H:%MZ") for t in (clock[0], clock[-1]+STEP)))
    path = folder / "sources.json"
    require(_sha256(path) == window["manifest_sha256"], "Different historical source manifest")
    manifest = json.loads(path.read_bytes())
    requested = {"DK": set(FIELDS)}
    for entry in evidence["national_gaps"]["proxy"]:
        country, fuel = entry.split("/", 1)
        requested.setdefault(country, set()).add(fuel)
    for country in evidence["national"]["interpolated_by_area"]:
        requested.setdefault(country, set()).add("Load")
    frames, files = {}, {}
    for country, fields in requested.items():
        frames[country], files[country] = public_power(folder, manifest, country, clock, fields)
    require(files["DK"]["native_minutes"] == 15, "Danish national clock changed")
    gaps, demand = trace_gaps(frames, evidence, national, joint)
    areas = [joint.summary["zonal_reconstruction"], *joint.summary["additional_zonal_reconstructions"]]
    registry, = [row for row in areas if row["registry"]["country"] == "DK"]
    periods = {}
    for part, times in (("calibration", clock[:672]), ("week", clock[672:])):
        hourly, receipt = settlement(paths(root, key)[2], part, times, registry["energinet_sha256"])
        checks = {}
        for fuel, energy in hourly.items():
            raw = frames["DK"].loc[times, fuel]
            summary = hourly_comparison(raw, energy)
            if part == "week":
                previous = evidence["danish_missing_hour_comparison"][fuel]
                if key == "november":
                    require(raw.isna().all() and previous["whole_missing_hours"] == 0, "Different November exception")
                else:
                    require(summary["missing_hours"] == previous["whole_missing_hours"] and
                            summary["partial_missing_quarters"] == previous["partial_hour_missing_quarters"] and
                            abs(sum(summary["settlement_mwh_missing_hours"].values())-previous["reported_mwh"]) <= 1e-6,
                            "Danish missing-hour evidence changed")
                expected = energy.sum(axis=1) if key == "november" else raw.fillna(0).resample("h").sum()/4
                columns = joint.areas.get_indexer(ZONES)
                require((columns >= 0).all(), "Missing Danish price area")
                modeled = joint.aggregate("available_mw", [fuel])[:, columns]
                proxy = pd.DataFrame(modeled, index=times, columns=ZONES).resample("h").sum()/4
                same(proxy.sum(axis=1), expected, "Danish historical proxy energy")
                complete = raw.notna().resample("h").sum() == 4
                summary["allocated_proxy_mae_mwh_complete_hours"] = (
                    (proxy[complete]-energy[complete]).abs().mean().to_dict() if complete.any() else None)
            checks[fuel] = summary
        periods[part] = dict(receipt=receipt, categories=checks)
    return dict(public_power=files, settlement=periods, november_hourly_proxy=key == "november",
                missing_proxy_utc=gaps, interpolated_demand=demand)


def report():
    plan, proof = registered()
    audit = verified(BENCH/"formation-dependencies-v1.json", plan["evidence"]["dependencies"])
    weeks = {k: audit_week(k, proof["windows"][k], audit["weeks"][k]) for k in WEEKS}
    counts = {k: sum(len(v) for row in weeks.values() for v in row[k].values())
              for k in ("missing_proxy_utc", "interpolated_demand")}
    require(counts == {"missing_proxy_utc": 729, "interpolated_demand": 41}, "Historical gaps differ")
    return dict(schema_version=2, use="historical_input_audit_only", trial_access=False,
                plan_sha256=proof["plan_sha256"], code_sha256=file_digest(Path(__file__)), categories=FIELDS,
                public_power_unit="MW per historical archive convention, unmarked in DK payload",
                settlement_unit="MWh per hour by price area, excluding separately reported self-consumption",
                bias="DK1 plus DK2 settlement minus public_power integrated over four observed quarters",
                interpretation="Allocated zonal proxies already use settlement shares. No independent zonal meter test.",
                rights="Local historical audit only. Commercial and redistribution rights unverified.",
                repairs={"dk_generation": "excluded: hourly only, unmatched coverage and unverified revisions",
                         "demand": "excluded: interpolation endpoints only, original native loads unverified"},
                counts=counts, weeks=weeks)


def summarize(result):
    """Keep gap timestamps and detailed provider metadata private."""
    rows = {}
    for key, week in result["weeks"].items():
        checks = week["settlement"]["week"]["categories"]
        rows[key] = dict(
            missing_production_cells=sum(map(len, week["missing_proxy_utc"].values())),
            interpolated_load_cells=sum(map(len, week["interpolated_demand"].values())),
            november_hourly_proxy=week["november_hourly_proxy"],
            raw_danish_comparison={fuel: {k: v for k, v in row.items() if k != "missing_utc"}
                                   for fuel, row in checks.items()})
    return dict(schema_version=2, use=result["use"], trial_access=False, plan_sha256=result["plan_sha256"],
                code_sha256=result["code_sha256"], detail_sha256=digest(result), repairs=result["repairs"],
                interpretation=result["interpretation"], bias=result["bias"], weeks=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    require(args.output.parent.resolve() == OUTPUT.resolve() and not args.output.exists(), "Use a fresh v2 folder")
    args.output.mkdir()
    result = report()
    write(args.output/"details.json", result)
    write(args.output/"summary.json", summarize(result))
    print(result["counts"], digest(result), file_digest(args.output/"summary.json"))
