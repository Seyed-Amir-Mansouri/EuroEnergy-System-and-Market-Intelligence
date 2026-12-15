"""Audit the dated planning joins against frozen joint replays without rounding numerical exports."""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path

import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.planning_identity import REGISTRY, read_identity
from euroenergy.planning_windows import INDEX, INDEX_SHA, correction_digest, market_areas, partition
from euroenergy.routing_inventory import verified
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256


# Comparisons include the hashes of the original market exports and summary.
ORIGINAL = {
    "may": ("italian-independent-2026/controls-01", "2e2e0bd3eade5ef7fc7c50a633211a08e3318b88f14c50b5b39648cdfd169873"),
    "july": ("independent-2026", "89bcca0ebef74916ceead0f57111d2bc51b4178345d13f979f945f9ad46f4d70"),
    "summer_trade": ("external-independent-2026/controls-01", "ea1619e10756f684b575ea45509eb3c84d4db5ddb65667da1102f08179be9864"),
    "august": ("nordic-independent-2026/controls-01", "dd3c1ac554d44b769b0917c02b31885b6d07f2539513a75e23b30f4e2a79ac12"),
    "november": ("independent-2026", "6cc7e02c5e9ea86112760b2938875114ff2cb2162c590532f35c9dccdd5cda2d"),
}
TABLES = {"zonal_clearing": ("area",), "generation_dispatch": ("area",),
          "border_exchanges": ("origin", "destination")}
UNCHANGED = ("base_sources.json", "coverage.csv", "price_comparison.csv", "native_prices.csv",
             "grid_borders.csv", "grid_branches.csv", "grid_redispatch.csv", "price_scorecard.csv",
             "border_spread_scorecard.csv")


def labels(source, linked, key, mapping, times):
    """Check every original column, including the complete decimal strings and timestamp offsets."""
    fields = TABLES[key]
    extra = [("" if field == "area" else field+"_")+label for field in fields
             for label in ("reference_planning_node", "bidding_zone_eic")]
    seen = {t: set() for t in times}
    counts = Counter()
    with source.open(encoding="utf-8", newline="") as left, linked.open(encoding="utf-8", newline="") as right:
        original, output = csv.reader(left), csv.reader(right)
        names = next(original)
        if next(output) != names+extra or len(set(names+extra)) != len(names+extra):
            raise ValueError(f"Different or repeated fields in {key}")
        index = [names.index(c) for c in fields]
        time = names.index("utc_start")
        tag = names.index({"zonal_clearing": "area", "generation_dispatch": "offer", "border_exchanges": "border"}[key])
        for before, after in zip(original, output, strict=True):
            if (len(before) != len(names) or len(after) != len(names)+len(extra)
                    or before != after[:len(names)] or before[time] not in seen or before[tag] in seen[before[time]]):
                raise ValueError(f"Changed, duplicate or out-of-period replay row in {key}")
            seen[before[time]].add(before[tag])
            for i, column in enumerate(index):
                zone = before[column]
                pair = [mapping[zone], BIDDING_ZONE_EIC[zone]] if zone in mapping else ["", ""]
                if after[len(names)+2*i:len(names)+2*i+2] != pair:
                    raise ValueError(f"Invalid planning label in {key}")
                if zone in mapping:
                    counts[zone] += 1
    population = next(iter(seen.values()))
    if (not population or any(items != population for items in seen.values()) or set(counts) != set(mapping)
            or key == "zonal_clearing" and population != market_areas()
            or key == "border_exchanges" and len(population) != 92):
        raise ValueError(f"Incomplete replay coverage in {key}")
    return dict(rows=len(population)*len(times), labelled_endpoints=sum(counts.values()),
                labelled_by_zone=dict(sorted(counts.items())), sha256=_sha256(linked))


def check_assignment(summary, identity, record, name):
    assignment = summary["planning_assignment"]
    if (assignment["replay_registry_sha256"] != INDEX_SHA or assignment["forecast_eligible"] is not False
            or assignment["replay_window"] != name or assignment["replay_evidence"] != record
            or assignment["canonical_sha256"] != digest(identity) or assignment["basis"] != identity["basis"]
            or assignment["bidding_zone_to_node"] != identity["bidding_zone_to_node"]
            or assignment["planning_phase_starts"] != [p["from_utc"] for p in identity["phases"]]
            or set(assignment["historical_reference"]) != set(record["countries"])
            or correction_digest(summary["bus_country_assignments"]) != record["country_corrections_sha256"]
            or summary["price_panel"]["source_sha256"] != record["inventory_sha256"]
            or summary["price_panel"]["plan_sha256"] != record["plan_sha256"]
            or any(pd.Timestamp(summary[k]) != pd.Timestamp(record[k]) for k in ("calibration_start", "start", "end_exclusive"))):
        raise ValueError("Different plan or retained registry evidence")
    splits = [summary["zonal_reconstruction"], *summary["additional_zonal_reconstructions"]]
    if len(splits) != 4 or {r["registry"]["country"] for r in splits} != set(record["countries"]):
        raise ValueError("Missing or repeated market partitions")
    for item in splits:
        spec = item["registry"]
        country = spec["country"]
        active = assignment["historical_reference"][country]
        expected = record["countries"][country]
        if (partition(spec, item["registry_sha256"], item["grid"], item["assignment_by_bus"]) != expected
                or active["sha256"] != expected["registry_sha256"] or active["file"] != country+".json"
                or any(active[k] != spec[k] for k in ("control_area", "capacity_calculation_region", "coupling",
                                                       "market_time_unit_minutes", "valid_from_utc", "valid_to_utc"))
                or active["bidding_zone_eic"] != {z: BIDDING_ZONE_EIC[z] for z in spec["zones"]}
                or country == "IT" and digest(item["limits"]) != record["italian_limits_sha256"]):
            raise ValueError("Wrong active grid or historical assignment")


def compare(base, linked, name, identity, record):
    location, comparison_sha = ORIGINAL[name]
    case = base/location/name
    source, replay = case/"joint", linked/name/"joint"
    comparison = verified(case/"comparison.json", comparison_sha)["results"]["joint"]
    if any(_sha256(source/k) != v for k, v in comparison["sha256"].items()):
        raise ValueError("Original market exports changed")
    old, new = [json.loads((folder/"summary.json").read_bytes()) for folder in (source, replay)]
    check_assignment(new, identity, record, name)
    if (old != {k: v for k, v in new.items() if k != "planning_assignment"} or new["replay_intervals"] != 672
            or set(new["market_areas"]) != market_areas() or new["market_corridors"] != 92):
        raise ValueError("Changed joint reconstruction or incomplete summary")
    same = {k: _sha256(source/k) for k in UNCHANGED}
    if any(_sha256(replay/k) != v for k, v in same.items()):
        raise ValueError("Different price, grid, input or scorecard evidence")
    times = pd.date_range(record["start"], record["end_exclusive"], freq="15min", inclusive="left")
    if len(times) != 672:
        raise ValueError("Incomplete independent replay")
    tables = {}
    for key in TABLES:
        tables[key] = labels(source/(key+".csv"), replay/(key+".csv"), key,
                             identity["bidding_zone_to_node"], [str(t) for t in times])
    return dict(start=record["start"], end_exclusive=record["end_exclusive"], quarters=len(times),
                original_comparison_sha256=comparison_sha, original_summary_sha256=_sha256(source/"summary.json"),
                planning_assignment_sha256=digest(new["planning_assignment"]), unchanged=same, tables=tables)


def check_repeat(first, second):
    """Compare every non-timing file, including order and checksum references in JSON."""
    outputs = set(UNCHANGED) | {k+".csv" for k in TABLES} | {
        "coverage.json", "summary.json", "border_spread_scorecard.json", "price_scorecard.json"}
    expected = outputs | {"replay_seconds.txt"}
    if first.samefile(second) or any({f.name for f in folder.iterdir()} != expected for folder in (first, second)):
        raise ValueError("Expected two complete replay directories")
    for name in sorted(outputs):
        if (first/name).samefile(second/name) or _sha256(first/name) != _sha256(second/name):
            raise ValueError(f"Unverified replay repeat for {name}")
    return len(outputs)


def run(base, linked, repeat=None):
    identity = read_identity(REGISTRY)
    index = verified(INDEX, INDEX_SHA)
    cases, totals = {}, Counter()
    for name in ORIGINAL:
        cases[name] = compare(base, linked, name, identity, index["windows"][name])
        if repeat is not None:
            print(name, check_repeat(linked/name/"joint", repeat/name/"joint"), "matched files", flush=True)
        for key, result in cases[name]["tables"].items():
            totals[key] += result["rows"]
        print(name, dict(totals), flush=True)
    return dict(schema_version=1, forecast_eligible=False, registry_sha256=INDEX_SHA,
                planning_identity_sha256=digest(identity), original_columns_equal=True, quarters=672*len(cases),
                unchanged_files=len(UNCHANGED)*len(cases), rows=dict(totals), windows=cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=Path("outputs/data-foundation"))
    parser.add_argument("--linked", type=Path, required=True)
    parser.add_argument("--repeat", type=Path, help="Require a second byte-identical set of non-timing exports")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run(args.base, args.linked, args.repeat)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")
