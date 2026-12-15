"""Audit March outage identities and integrate restrictions at their reported sub-quarter boundaries."""

import argparse
from collections import Counter, defaultdict
from io import BytesIO
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.entsoe_import import _archive_csv
from euroenergy.entsoe_outages import FIELDS, NOTICE, _normalize_month
from euroenergy.nordic_archive import CLOCK
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256
from euroenergy.swiss_allocation import OUTAGES, OUTAGE_SHA
from euroenergy.zone_configuration import START, ZONES, capacity_issues, check_distinct, planning_codes


BENCHMARK = Path("docs/benchmarks/source-inventory-zone-configuration-2026.json")
PRODUCTS = {"B01": "Biomass", "B03": "Fossil Coal-derived gas", "B04": "Fossil Gas",
            "B05": "Fossil Hard coal", "B06": "Fossil Oil", "B10": "Hydro Pumped Storage",
            "B11": "Hydro Run-of-river and pondage", "B12": "Hydro Water Reservoir",
            "B14": "Nuclear", "B16": "Solar", "B18": "Wind Offshore", "B19": "Wind Onshore"}
DAY = pd.Timedelta(days=1)
STEP = pd.Timedelta(minutes=15)
MODES = ("previous_midnight", "latest_in_archive", "current_flag_only")


def read_register(folder):
    expected = json.loads(BENCHMARK.read_bytes())
    proof = expected["extension"]
    latest = json.loads((folder/"verified.json").read_bytes())
    records = json.loads((folder/"records.json").read_bytes())
    opening = json.loads((folder/"snapshots.json").read_bytes())[START]
    stable = json.loads((folder/"stable.json").read_bytes())
    ratings = json.loads((folder/"reconciled.json").read_bytes())
    selected = {r["areas"][0]: r["counts"]["selected_sha256"] for r in records
                if r["dataset"] == "A95/B11" and r["series_id"] == START}
    if (expected != latest or digest(records) != expected["records_sha256"] or set(selected) != set(ZONES)
            or selected != {z: digest(values) for z, values in opening.items()}
            or any(set(table) != set(ZONES) for table in (opening, stable, ratings))
            or digest(stable) != proof["stable_sha256"] or digest(ratings) != proof["reconciled_sha256"]
            or any({k: r for k, r in area.items() if not capacity_issues(r)} != ratings[z]
                   or any(r != opening[z][k] for k, r in area.items()) for z, area in stable.items())):
        raise ValueError("Unverified register, opening panel, stable subset or usable capacity")
    check_distinct(opening)
    return opening, stable, ratings


def read_notices():
    if _sha256(OUTAGES) != OUTAGE_SHA:
        raise ValueError("Different March outage archive")
    areas = {BIDDING_ZONE_EIC[z]: z for z in ZONES}
    frame = pd.read_csv(BytesIO(_archive_csv(OUTAGES, OUTAGES.read_bytes())), sep="\t", encoding="utf-8-sig",
                        dtype="string", keep_default_na=False,
                        usecols=[*FIELDS, "AreaCode", "AreaTypeCode", "AssetType", "OldVersion"])
    source = frame.loc[frame.AreaCode.isin(areas) & frame.AreaTypeCode.eq("BZN")].copy()
    source["zone"] = source.AreaCode.map(areas)
    rows = _normalize_month(source, OUTAGES)
    if (not rows.OldVersion.isin(["true", "false"]).all() or set(rows.zone) != set(ZONES)
            or rows.segment_start_utc.lt(rows.outage_start_utc).any() or rows.segment_end_utc.gt(rows.outage_end_utc).any()
            or rows.instance_code.eq("").any()):
        raise ValueError("Malformed outage records or missing zones")
    return rows


def versions(rows):
    fixed = [*NOTICE, "asset_code", "AssetType", "zone", "production_type", "outage_type", "status",
             "published_at_utc", "outage_start_utc", "outage_end_utc", "OldVersion"]
    unique = rows[fixed].drop_duplicates().sort_values(NOTICE)
    groups = unique.groupby("instance_code")
    if (unique.duplicated(NOTICE).any() or groups.zone.nunique().gt(1).any()
            or groups.published_at_utc.diff().lt(pd.Timedelta(0)).any()
            or unique.duplicated("instance_code", keep="last").loc[unique.OldVersion.eq("false")].any()):
        raise ValueError("Conflicting outage versions, geography, flags or publication order")
    return unique


def active(rows, history, day, mode):
    if mode not in MODES:
        raise ValueError("Unknown version selection rule")
    possible = history.loc[history.published_at_utc.le(day-DAY)] if mode == "previous_midnight" else history
    last = possible.drop_duplicates("instance_code", keep="last")
    if mode == "current_flag_only":
        last = last.loc[last.OldVersion.eq("false")]
    chosen = last.loc[last.status.eq("Active"), NOTICE]
    block = rows.merge(chosen, on=NOTICE, validate="many_to_one")
    return block.loc[block.segment_start_utc.lt(day+DAY) & block.segment_end_utc.gt(day)]


def index(areas):
    out = {}
    for z, records in areas.items():
        for code, row in records.items():
            out["PRODUCTION", code] = (z, code, row)
            for unit, machine in row["units"].items():
                out["GENERATION", unit] = (z, code, machine)
    return out


def identify(row, tables):
    key = row.AssetType, row.asset_code
    if key[0] not in ("GENERATION", "PRODUCTION") or not key[1]:
        return "missing_type_or_id"
    for label, table in zip(("absent_from_register", "date_change", "unreconciled"), tables, strict=True):
        if key not in table:
            return label
        zone, _, data = table[key]
        if zone != row.zone:
            return "zone_conflict"
    if PRODUCTS.get(data["technology"]) != row.production_type:
        return "technology_conflict"
    if row.available_capacity_mw > data["capacity_mw"]+1e-6:
        return "exceeds_rating"
    return "matched"


def integrate(day, plant, segments):
    """Integrate the tighter facility or machine constraint, including partial quarters."""
    boundaries = [day+i*STEP for i in range(97)]
    clipped = []
    for left, right, unit, cap in segments:
        a, b = max(day, left), min(day+DAY, right)
        rating = (plant if unit is None else plant["units"][unit])["capacity_mw"]
        if a >= b or not np.isfinite(cap) or not 0 <= cap <= rating+1e-6:
            raise ValueError("Invalid segment interval or MW")
        clipped.append((a, b, unit, cap))
        boundaries.extend((a, b))
    edges = sorted(set(boundaries))
    result = np.zeros((96, 3))
    for start, stop in zip(edges, edges[1:]):
        levels = {}
        for a, b, unit, cap in clipped:
            if a <= start < b:
                levels[unit] = min(cap, levels.get(unit, np.inf))
        if not levels:
            continue
        total = plant["capacity_mw"]
        facility = max(0., total-levels.pop(None, total))
        machines = sum(max(0., plant["units"][u]["capacity_mw"]-v) for u, v in levels.items())
        if machines > total+1e-6:
            raise ValueError("Machine reductions exceed the parent rating")
        q = int((start-day)//STEP)
        result[q] += np.array([max(facility, machines), facility, machines])*float((stop-start)/STEP)
    return result


def calculate(rows, history, panels, mode):
    tables = [index(area) for area in panels]
    status = defaultdict(set)
    blocks = defaultdict(list)
    partial = set()
    for day in CLOCK.normalize().unique():
        for row in active(rows, history, day, mode).itertuples():
            key = row.zone, row.AssetType, row.asset_code
            status[key].add(identify(row, tables))
            if any(t.floor("15min") != t for t in (row.segment_start_utc, row.segment_end_utc)):
                partial.add(key)
            blocks[key].append((day, row))
    # A conflict in any selected segment quarantines the asset for the entire comparison.
    grouped = defaultdict(list)
    counts, matched = Counter(), set()
    for key, reasons in status.items():
        label = next(iter(reasons)) if len(reasons) == 1 else "mixed_evidence"
        counts[label] += 1
        if label != "matched":
            continue
        zone, kind, code = key
        parent = tables[-1][kind, code][1]
        matched.add((zone, parent))
        for day, row in blocks[key]:
            grouped[day, zone, parent].append((row.segment_start_utc, row.segment_end_utc,
                                              None if kind == "PRODUCTION" else code, row.available_capacity_mw))
    output = np.zeros((len(CLOCK), len(ZONES), 3))
    for (day, zone, parent), segments in sorted(grouped.items()):
        pos = CLOCK.get_loc(day)
        output[pos:pos+96, ZONES.index(zone)] += integrate(day, panels[-1][zone][parent], segments)
    if not np.isfinite(output).all() or output.min() < 0:
        raise ValueError("Invalid outage exposure")
    avoided = output[:, :, 1]+output[:, :, 2]-output[:, :, 0]
    if avoided.min() < -1e-6:
        raise ValueError("Combined restriction exceeds the sum of its components")
    combined, facility, units = [round(float(output[:, :, i].sum()/4), 6) for i in range(3)]
    statistics = {"asset_keys": len(status), "by_evidence": dict(sorted(counts.items())),
                  "keys_with_partial_quarters": len(partial), "matched_parents": len(matched),
                  "matched_parent_mw": round(sum(panels[-1][z][k]["capacity_mw"] for z, k in sorted(matched)), 6),
                  "facility_restriction_mwh": facility, "unit_restriction_mwh": units,
                  "combined_restriction_mwh": combined, "avoided_double_count_mwh": round(float(avoided.sum()/4), 6),
                  "by_zone_mwh": dict(zip(ZONES, (output[:, :, 0].sum(axis=0)/4).round(6).tolist(), strict=True)),
                  "quarterly_sha256": digest(output.tolist())}
    return output, statistics


def run(folder, output):
    if output.exists():
        raise ValueError("Use a new archive directory")
    panels = read_register(folder)
    rows = read_notices()
    history = versions(rows)
    report = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_mapping",
              "outage_sha256": OUTAGE_SHA, "register_sha256": digest(panels[-1]), "planning_areas": planning_codes(),
              "start_utc": CLOCK[0].isoformat(), "end_exclusive_utc": (CLOCK[-1]+STEP).isoformat(),
              "quarters": len(CLOCK), "source_segments": len(rows), "versions": len(history),
              "notices": history.instance_code.nunique(),
              "only_old_versions": int(history.drop_duplicates("instance_code", keep="last").OldVersion.eq("true").sum()),
              "cases": {}}
    profiles = {}
    for mode in MODES:
        values, report["cases"][mode] = calculate(rows, history, panels, mode)
        profiles[mode] = values[:, :, 0]
    report["revision_sensitivity_mwh"] = float(abs(profiles["previous_midnight"]-profiles["latest_in_archive"]).sum()/4)
    output.mkdir(parents=True, exist_ok=False)
    for mode, array in profiles.items():
        frame = pd.DataFrame(array, columns=ZONES, index=CLOCK)
        frame.to_csv(output/(mode+".csv"), index_label="utc_start", lineterminator="\n")
    report["profile_files"] = {p.name: _sha256(p) for p in sorted(output.glob("*.csv"))}
    with (output/"verified.json").open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
