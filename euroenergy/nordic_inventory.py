"""Reproduce the two Nordic archive inventories and verify the preceding European evidence."""

import argparse
import json
from pathlib import Path

from euroenergy import entsoe_evidence as api
from euroenergy import nordic_observations as native
from euroenergy.french_inventory import coverage
from euroenergy.nordic_demand_check import compare
from euroenergy.nordic_evidence import BENCHMARKS, api_window, clocks, proof
from euroenergy.nordic_plan import NORDIC_SHA256, read_nordic_plan
from euroenergy.source_contract import digest, summarize
from euroenergy.sources import _sha256


def documents(rows):
    """Match the original Web API document schema and the French native coverage convention."""
    for row in rows:
        if row["dataset"] in api.KINDS:
            if "missing_utc" in row:
                yield coverage(row)
            else:
                yield {k: v for k, v in row.items() if k != "schema"}


def collect(data, geo):
    from scripts.prepare_independent_geography import verify_assignments

    geography = verify_assignments(data, geo, nordic=True)
    if geography != proof("nordic-independent-geography-2026"):
        raise ValueError("Frozen Nordic bus assignments changed")
    observations, windows = [], {}
    for window, span in read_nordic_plan()["windows"].items():
        base = data / "raw/nordic-independent" / window
        full, _ = clocks(span)
        rows, evidence, actuals, meters, belt = api_window(data, geo, window)
        volumes, loads = native.settlements(base, geo / window, window, full)
        flows = native.swedish_flows(base / "se-meters", window, meters)
        production, gross = native.danish(base / "energinet", window, full, belt)
        batch = rows + volumes + flows + production
        national = compare(data, window, span, actuals, loads, gross)
        assignments = geography["windows"][window]["assignments"]
        grid = {c: {**{k: item[k] for k in ("buses_per_zone", "crosswalk_sha256", "geographic_candidates",
                                          "network_buses", "unresolved")},
                    **{k: len(item[k]) for k in ("electrical_terminals", "inferred_from_domestic_connectivity",
                                                 "zero_injection_reporting_cuts")}}
                for c, item in assignments.items()}
        windows[window] = {**span, "records": summarize(batch), "entsoe": evidence, "grid": grid,
                           "national": national}
        observations.extend(batch)
    return observations, {"plan_sha256": NORDIC_SHA256, "geography_sha256": digest(geography),
                          "windows": windows, "additional": summarize(observations)}


def verify_extension(original, expanded, data, geo):
    def read(folder, name):
        return json.loads((folder / (name + ".json")).read_bytes())

    previous, current = read(original, "records"), read(expanded, "records")
    parent, report = read(original, "inventory"), read(expanded, "inventory")
    reference = read(BENCHMARKS, "source-inventory-france-nuclear-2026")
    size = len(previous)
    if (size != reference["records"] or digest(previous) != reference["records_sha256"]
            or current[:size] != previous or parent["french_nuclear"] != reference["extension"]):
        raise ValueError("Different preceding records or French nuclear evidence")
    changing = {"records", "records_sha256", "records_by_field", "entsoe"}
    if (set(report) != set(parent) | {"nordic_independent"}
            or any(report[k] != parent[k] for k in set(parent) - changing)):
        raise ValueError("Unexpected change to the original inventory")
    for folder, records in ((parent, previous), (report, current)):
        if any(folder[k] != v for k, v in summarize(records).items()):
            raise ValueError("Inventory differs from saved source records")
        delivery = api.inventory(list(documents(records)))
        if folder["entsoe"] != {key: delivery[key] for key in reference["entsoe"]}:
            raise ValueError("Changed source counts or duplicate delivery scopes")
    for name in ("gfs-receipts", "planning-files"):
        field = name.replace("-", "_") + "_sha256"
        if (_sha256(original / (name + ".json")) != _sha256(expanded / (name + ".json"))
                or digest(read(expanded, name)) != report[field] or report[field] != reference[field]):
            raise ValueError("Changed weather or planning manifest")
    rows, detail = collect(data, geo)
    extension = report["nordic_independent"]
    if current[size:] != rows or digest(extension) != digest(dict(detail, preceding_records_sha256=digest(previous))):
        raise ValueError("Nordic records or summaries differ from the offline rebuild")
    return {"schema_version": 1, **summarize(current), "unchanged_records": size, "extension": extension,
            **{k: report[k] for k in ("entsoe", "gfs_receipts_sha256", "planning_files_sha256")}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    for name in ("original", "expanded", "geo", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    result = verify_extension(args.original, args.expanded, args.data, args.geo)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(result, out, indent=2, allow_nan=False)
        out.write("\n")
    print(result["records"], result["records_sha256"])
