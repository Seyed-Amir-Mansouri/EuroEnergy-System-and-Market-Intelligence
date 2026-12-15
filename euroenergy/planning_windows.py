"""Compile dated market and bus identities from verified independent studies for replay labelling."""

import argparse
from collections import Counter
import json
from pathlib import Path

import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.grid_zones import load_grid_with_country_assignments
from euroenergy.independent_panel import select_panel
from euroenergy.italian_replay import italian_grid
from euroenergy.planning_identity import FINGERPRINT, REGISTRY, metadata, read_identity
from euroenergy.planning_registry import routes_for
from euroenergy.routing_inventory import verified
from euroenergy.source_contract import digest
from euroenergy.zonal_inputs import check_registry_portfolio, read_registry
from euroenergy.zonal_replay import _assign_grid


INDEX = Path("data/planning-replay-windows-2026.json")
INDEX_SHA = "d3b7d12e46a27941730da10cacf22454d8b142476a304209e4810f53f6d2e8d5"
AUDITS = {
    "independent-2026": ("independent-replay-assignments", "8f3468138d462d7087700491ecadfcefecb85e0f23dbf1eb98038d563732b7c6"),
    "nordic-independent-2026": ("nordic-independent-geography", "7d8a1f267b85e01b59361f5502ef77abdcd15774808085db87ba5c8c28cf5dd5"),
    "routing-independent-2026": ("routing-independent-geography", "124cc5dbe4a8d295ac5ee3e51dbb7cbd6041af52e18cb7e68cdb798bc4254271"),
    "italian-independent-2026": ("italian-independent-assignments", "445c6590e3ba0593212ae6d8b7d31a6c20ba7262ab466b78954b43c83ebbc800"),
    "external-independent-2026": ("external-independent-assignments", "55553d20d5de44f4ad743d23f6c4b69ca5b21acab0620599e07f84c4d934a755"),
}


def correction_digest(record):
    if not record or not record.get("assignments"):
        raise ValueError("Missing dated electrical country corrections")
    rows = [{k: v for k, v in row.items() if k != "path"} for row in record["assignments"]]
    return digest(dict(record, assignments=rows))


def panel_evidence(panel, first, end):
    times = pd.date_range(first, end, freq="15min", inclusive="left")
    if (len(times) != 1344 or panel.start != times[672] or not times.equals(panel.prices.index)
            or not times.equals(panel.capacities.index) or panel.prices.shape[1] != 38
            or panel.capacities.shape[1] != 16 or set(panel.prices) != set(panel.documents["prices"])
            or {"-to-".join(pair) for pair in panel.capacities} != set(panel.documents["italian-capacity"])):
        raise ValueError("Incomplete independent market clock or panel")
    return dict(plan_sha256=panel.plan_sha256, inventory_sha256=panel.inventory_sha256,
                documents_sha256=digest(panel.documents), calibration_start=first.isoformat(),
                start=panel.start.isoformat(), end_exclusive=end.isoformat())


def partition(spec, fingerprint, grid, assignments):
    """Preserve each bus's zone and evidence class separately from inferred planning identity."""
    if (not assignments or Counter(assignments.values()) != grid["buses_per_zone"]
            or set(grid["buses_per_zone"]) != set(spec["zones"])):
        raise ValueError("Unmatched active buses or zone counts")
    return dict(registry_sha256=fingerprint, registry_content_sha256=digest(spec),
                crosswalk_sha256=grid["crosswalk_sha256"], bus_assignments_sha256=digest(assignments),
                grid_evidence_sha256=digest({k: v for k, v in grid.items() if k != "crosswalk_receipt_sha256"}),
                network_buses=len(assignments), buses_per_zone=grid["buses_per_zone"])


def check_graph(identity, specs):
    for phase in identity["phases"]:
        pairs = {tuple(sorted(path.split("--"))) for path in phase["active_corridors"]}
        mapping, paths = routes_for(specs, pairs)
        if mapping != identity["bidding_zone_to_node"] or paths != identity["reference_paths"]:
            raise ValueError(f"Different planning correspondence in {phase['profile']}")


def compile_window(data, directory, name, audit, identity):
    window = audit["windows"][name]
    first, start, end = [pd.Timestamp(window[k]) for k in ("calibration_start", "start", "end_exclusive")]
    times = pd.date_range(first, end, freq="15min", inclusive="left")
    if (not window["dated_metadata_complete"] or window["role"] != "independent"
            or window["missing_registries"] or not window["corrections_in_window"]):
        raise ValueError("Unverified independent geography")
    selected, loader = select_panel(times, start)
    if selected != name:
        raise ValueError("Unmatched frozen period")
    panel = loader(data, times, start)
    result = panel_evidence(panel, first, end)
    grid, correction = load_grid_with_country_assignments(data/"grid", directory/"country-assignments.csv", first, end)
    if (correction["manifest_sha256"] != audit["country_manifest_sha256"]
            or panel.plan_sha256 != audit["plan_sha256"] or panel.window != name):
        raise ValueError("Unexpected country correction, plan or market window")
    specs, countries, used = [], {}, set()
    for country, reference in identity["historical_reference"].items():
        folder = directory/name
        spec, fingerprint = read_registry(folder/(country+".json"))
        if (spec["country"] != country or window["registry_sha256"][country] != fingerprint
                or spec["study_window"] != name or spec["plan_sha256"] != panel.plan_sha256
                or spec["archive_sha256"] != panel.inventory_sha256 or spec["usage"] != "retrospective_reconstruction"
                or pd.Timestamp(spec["valid_from_utc"]) != first or pd.Timestamp(spec["valid_to_utc"]) != end
                or any(spec[k] != reference[k] for k in ("control_area", "capacity_calculation_region",
                                                         "market_time_unit_minutes", "coupling"))):
            raise ValueError("Registry vintage, partition or market rules changed")
        for zone in spec["zones"]:
            meta = panel.documents["prices"][zone]
            code = BIDDING_ZONE_EIC[zone]
            if (meta["resolution"] != "PT15M" or meta["period_quarters"] != len(times)
                    or meta["in_domain"] != code or meta["out_domain"] != code
                    or spec["bidding_zone_evidence"][zone] != {"eic": code, "a44_sha256": meta["sha256"]}):
                raise ValueError("Different bidding area or market time unit")
        if country == "IT":
            _, evidence = panel.limits(times[672:], spec)
            result["italian_limits_sha256"] = digest(evidence)
        assign = italian_grid if country == "IT" else _assign_grid
        grid, proof = assign(grid, data/"grid", folder/(country+"-grid"), spec, first, end)
        buses = grid.buses.loc[grid.buses.country.eq(country), "area"].to_dict()
        expected = window["assignments"][country]
        cuts = {k: v for k, v in proof.get("zero_injection_cut_sides", {}).items() if k in buses}
        if (used.intersection(buses) or expected["network_buses"] != len(buses) or expected["unresolved"]
                or expected["geographic_candidates"] != proof["geographic_buses"]
                or expected["zero_injection_reporting_cuts"] != cuts
                or any(expected[k] != proof[k] for k in ("buses_per_zone", "crosswalk_sha256",
                                                         "electrical_terminals", "inferred_from_domestic_connectivity"))):
            raise ValueError("Different bus, terminal or crosswalk evidence")
        specs.append(spec)
        used.update(buses)
        countries[country] = partition(spec, fingerprint, proof, buses)
    check_registry_portfolio(specs, first, end)
    check_graph(identity, specs)
    return dict(result, country_corrections_sha256=correction_digest(correction),
                countries=countries, network_buses=len(used))


def build(data):
    identity = read_identity(data/REGISTRY.name)
    windows = {}
    for folder, (name, sha) in AUDITS.items():
        report = verified(Path("docs/benchmarks")/(name+"-2026.json"), sha)
        for key in report["windows"]:
            if key in windows:
                raise ValueError("Repeated study name")
            result = compile_window(data, data/"local"/folder, key, report, identity)
            windows[key] = dict(result, assignment_audit_sha256=sha)
            print(key, result["network_buses"], flush=True)
    windows = dict(sorted(windows.items(), key=lambda item: item[1]["start"]))
    if len(windows) != 9:
        raise ValueError("Incomplete geography inventory")
    return dict(schema_version=1, forecast_eligible=False, planning_identity_sha256=FINGERPRINT,
                basis="Retrospective market and grid identities. Replay eligibility is assessed separately.",
                planning_phases=[p["profile"] for p in identity["phases"]],
                reference_paths_sha256=digest(identity["reference_paths"]), windows=windows)


def market_areas():
    coverage = verified(Path("docs/benchmarks/march-2026-verified-coverage.json"),
                        "70f769f4532c0de5490996af7b4436034905d2c7c4e3f648cff5c00c13f7da4f")
    areas = {r["area"] for c in coverage["countries_and_territories"].values()
             for r in c["markets"] if r["scope"] == "modelled"}
    if len(areas) != coverage["market_areas"]:
        raise ValueError("Incomplete reference area inventory")
    return areas


def bind(identity, splits, first, end, panel, corrections, areas):
    """Match the exact source panel, active assignments and prevalidated six-phase correspondence."""
    index = verified(INDEX, INDEX_SHA)
    if set(areas) != market_areas():
        raise ValueError("The dated planning comparison requires the full reference market geography")
    expected = index["windows"].get(panel.window)
    if (not expected or index["planning_identity_sha256"] != digest(identity) or index["forecast_eligible"]
            or any(expected[k] != v for k, v in panel_evidence(panel, first, end).items())
            or correction_digest(corrections) != expected["country_corrections_sha256"]):
        raise ValueError("Unverified dated study, market panel or country correction")
    historical = {}
    for entry in splits:
        spec = entry["registry"]
        country = spec["country"]
        actual = partition(spec, entry["registry_sha256"], entry["grid"], entry["assignment_by_bus"])
        if (country in historical or actual != expected["countries"].get(country)
                or country == "IT" and digest(entry.get("limits")) != expected["italian_limits_sha256"]):
            raise ValueError("Different historical registry, bus assignment or commercial limit evidence")
        historical[country] = {k: spec[k] for k in ("control_area", "capacity_calculation_region", "coupling",
                                                   "market_time_unit_minutes", "valid_from_utc", "valid_to_utc")}
        historical[country].update(file=country+".json", sha256=entry["registry_sha256"],
                                   bidding_zone_eic={z: BIDDING_ZONE_EIC[z] for z in spec["zones"]})
    if set(historical) != set(expected["countries"]):
        raise ValueError("Incomplete active market partition")
    return dict(metadata(identity), historical_reference=historical, replay_window=panel.window,
                replay_registry_sha256=INDEX_SHA, replay_evidence=expected, forecast_eligible=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    record = build(args.data)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(record, out, indent=2, allow_nan=False)
        out.write("\n")
