"""Join dated asset evidence to the March replay and screen candidate connections without changing dispatch."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.balkan_grid import GRID_HASH
from euroenergy.bidding_zones import BIDDING_ZONE_EIC, check_zone_delivery_window
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE
from euroenergy.planning_identity import FINGERPRINT, REGISTRY, read_identity
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256


SCHEMA = "euroenergy.assignment/1"
ASSETS = "5693addb9afa8d093c31d45f80a5b0770e5fc3992a1e0a0da6d687001503d01a"
SWISS = "faa9cc22b9371fa78035e5f6a976cfb5e964ac426521f2b25074bc6338f539b6"
MARCH = "39cded3ef5c4bfb60c486729b6ce29379c6a9af83f10dec4d035b36e2352d8d3"
BUSES = "2cca0d91ec789fc9cabeae57fa27d1f94bb27e84a45e3e1d35837c6384b47434"
START, END = CLOCK[0], CLOCK[-1]+pd.Timedelta(minutes=15)


def checked(path, expected, **kwargs):
    if _sha256(path) != expected:
        raise ValueError(f"Different physical evidence {path.name}")
    return pd.read_csv(path, **kwargs)


def inputs(folder, swiss, reference, grid):
    base = json.loads((folder/"summary.json").read_bytes())
    ch = json.loads((swiss/"verified.json").read_bytes())
    if (digest(base) != ASSETS or digest(ch) != SWISS or _sha256(reference/"comparison.json") != MARCH
            or base["planning_identity_sha256"] != FINGERPRINT or ch["planning_identity_sha256"] != FINGERPRINT
            or base["grid_sha256"]["buses.csv"] != ch["grid_buses_sha256"]
            or pd.Timestamp(base["target_start_utc"]) != START or pd.Timestamp(base["target_end_exclusive_utc"]) != END):
        raise ValueError("Unmatched physical assignment sources, planning areas or dates")
    for name, sha in base["grid_sha256"].items():
        if _sha256(grid/name) != sha:
            raise ValueError("Different source grid")
    prior = {name: checked(folder/name, sha, dtype={"asset_id": str, "site_id": str})
             for name, sha in base["output_sha256"].items()}
    captures = {name: checked(swiss/name, sha) for name, sha in ch["files"].items()}
    joint = reference/"joint"
    hashes = json.loads((reference/"comparison.json").read_bytes())["results"]["joint"]["sha256"]
    buses = checked(joint/"grid_redispatch.csv", BUSES, index_col="bus_id")
    branches = checked(joint/"grid_branches.csv", GRID_HASH, index_col="branch")
    market = checked(joint/"zonal_clearing.csv", hashes["zonal_clearing.csv"], parse_dates=["utc_start"])
    if (not buses.index.is_unique or not branches.index.is_unique or buses.area.isna().any()
            or any(not pd.to_datetime(t.utc_start, utc=True).eq(CLOCK[48]).all() for t in (buses, branches))
            or any(not branches["bus"+i].map(buses.area).equals(branches["area"+i]) for i in ("0", "1"))):
        raise ValueError("Unmatched grid branches, buses or date")
    return base, prior, captures, buses, branches, market


def france(snapshots):
    """Use only the intersection supported by both French registries and consistent site evidence."""
    stable = snapshots.loc[snapshots.march_status.eq("inferred_between_snapshots")].copy()
    if (stable.empty or stable.asset_id.isna().any() or stable.duplicated(["asset_id", "inventory_vintage"]).any()
            or set(stable.inventory_vintage) != {"2025-12-31", "2026-09-30"}
            or not stable.groupby("asset_id").size().eq(2).all()
            or snapshots.loc[~snapshots.index.isin(stable.index), "candidate_bus"].notna().any()):
        raise ValueError("Incomplete French snapshot pair")
    cols = ["zone", "bidding_zone_eic", "planning_area", "capacity_mw", "mw_basis", "site_id", "asset_eic",
            "site_evidence", "bus_evidence", "candidate_bus", "site_name", "voltage_evidence"]
    if stable.groupby("asset_id")[cols].nunique(dropna=False).gt(1).any().any():
        raise ValueError("Conflicting French identities, sites, voltages or capacities")
    chosen = stable.drop_duplicates("asset_id")
    return chosen.assign(cohort="FR_DIRECT", inventory_vintage="2025-12-31/2026-09-30")


def germany(units, points):
    if (points.duplicated(["mastr_id", "connection_point_id"]).any() or not points.mastr_id.isin(units.asset_id).all()
            or not points.same_id_in_retrospective_register.eq(True).all()
            or points.groupby("mastr_id").control_area.nunique().gt(1).any()):
        raise ValueError("Inconsistent German point or control area")
    counts = points.groupby("mastr_id").size()
    if not units.asset_id.map(counts).fillna(0.).eq(units.registry_point_count).all():
        raise ValueError("German unit-to-point coverage changed")
    controls = points.groupby("mastr_id").control_area.first()
    return units.assign(march_status="later_register_only", control_area_name=units.asset_id.map(controls))


def switzerland(tables):
    units, resources, links = (tables[k+".csv"] for k in ("units", "resources", "assignments"))
    if (not units.asset_id.is_unique or not resources.resource_eic.is_unique or not links.asset_id.is_unique
            or not units.resource_eic.isin(resources.resource_eic).all() or not links.asset_id.isin(units.asset_id).all()
            or not links.zone.eq("CH").all() or not links.planning_area.eq("CH00").all()
            or not links.zone_eic.eq(BIDDING_ZONE_EIC["CH"]).all() or links.confirmed_injection_bus.notna().any()
            or links.forecast_eligible.any()):
        raise ValueError("Invalid Swiss source identities or eligibility")
    parents = resources.set_index("resource_eic")
    by_parent = units.groupby("resource_eic").capacity_mw.agg(["size", "sum"]).reindex(parents.index, fill_value=0)
    if (not np.allclose(by_parent["sum"], parents.listed_mw, rtol=0, atol=1e-6)
            or not by_parent["size"].eq(parents.listed_units).all()
            or not units.technology.eq(units.resource_eic.map(parents.technology)).all()
            or not parents.zone_eic.eq(BIDDING_ZONE_EIC["CH"]).all()
            or pd.to_datetime(parents.implementation_date, utc=True).gt(START).any()):
        raise ValueError("Invalid Swiss resource and unit reconciliation")
    keys = ["asset_id", "resource_eic", "capacity_mw", "technology"]
    placement = ["site_id", "site", "candidate_bus", "high_voltage_bus", "operator_export_kv", "bus_evidence"]
    merged = units.merge(links[keys+placement], on=keys, how="left", validate="one_to_one").rename(columns={"site": "site_name"})
    if merged.candidate_bus.count() != len(links):
        raise ValueError("Swiss assignment lacks a matching unit")
    return merged.assign(cohort="CH_A95", asset_eic=merged.asset_id, id_scheme="W-EIC",
                         inventory_vintage="2026-01-01/2026-03-23/2026-03-30", zone="CH", planning_area="CH00",
                         implementation_date=merged.resource_eic.map(parents.implementation_date),
                         control_area_eic=merged.resource_eic.map(parents.control_area_eic),
                         bidding_zone_eic=BIDDING_ZONE_EIC["CH"], mw_basis="A95_unit",
                         site_evidence=np.where(merged.site_id.notna(), "registry_linked", "unresolved"),
                         bus_evidence=merged.bus_evidence.fillna("unresolved"), forecast_eligible=False,
                         march_status="consistent_A95_snapshots")


def geography(rows, buses, plan, start, end):
    if (start != START or end != END or rows.empty or rows.asset_id.isna().any()
            or rows.duplicated(["cohort", "asset_id"]).any() or rows.forecast_eligible.ne(False).any()
            or rows.confirmed_injection_bus.notna().any() or rows.capacity_mw.lt(0.).any()
            or not np.isfinite(rows.capacity_mw).all() or rows.groupby("cohort").mw_basis.nunique().ne(1).any()
            or not rows.zone.map(BIDDING_ZONE_EIC).eq(rows.bidding_zone_eic).all()
            or not rows.zone.map(plan).eq(rows.planning_area).all()
            or not rows.candidate_bus.isna().equals(rows.bus_evidence.eq("unresolved"))):
        raise ValueError("Invalid asset, study dates, market identity, units or evidence")
    for code in rows.bidding_zone_eic.unique():
        check_zone_delivery_window(code, start, end)
    for field in ("candidate_bus", "network_boundary_bus", "high_voltage_bus"):
        assigned = rows.loc[rows[field].notna()]
        if not assigned[field].map(buses.area).eq(assigned.zone).all():
            raise ValueError(f"{field} and market area disagree")
    voltage = rows.candidate_bus.map(buses.voltage)
    if (rows.operator_export_kv.notna() & rows.operator_export_kv.ne(voltage)).any():
        raise ValueError("Candidate disagrees with reported export voltage")
    return rows.assign(candidate_kv=voltage, study_start_utc=start.isoformat(), study_end_exclusive_utc=end.isoformat(),
                       schema=SCHEMA, dispatch_eligible=False, planning_basis=np.where(
                           rows.cohort.isin(["NO_HYDRO", "IT_A95"]), "inferred", "external_assumption"))


def screen(rows, branches):
    """Sum incident ratings once per endpoint. This is a necessary bound, never a dispatch limit."""
    if (not branches.index.is_unique or branches.bus0.eq(branches.bus1).any() or branches.rating_mw.le(0).any()
            or not np.isfinite(branches.rating_mw).all()):
        raise ValueError("Invalid crossing or branch rating")
    model = rows.loc[rows.candidate_bus.notna()]
    if model.groupby("candidate_bus").cohort.nunique().gt(1).any():
        raise ValueError("Cannot combine capacity measures at a shared bus")
    candidates = model.groupby(["candidate_bus", "cohort", "zone", "candidate_kv", "mw_basis"]).agg(
        assets=("asset_id", "size"), candidate_mw=("capacity_mw", "sum")).reset_index()
    legs = pd.concat([branches[["bus"+i, "kind", "rating_mw"]].rename(columns={"bus"+i: "bus"})
                      for i in ("0", "1")], ignore_index=True)
    total = legs.groupby("bus").rating_mw.sum()
    transformers = legs[legs.kind.eq("transformers")].groupby("bus").rating_mw.sum()
    candidates["all_incident_mw"] = candidates.candidate_bus.map(total)
    candidates["transformers_mw"] = candidates.candidate_bus.map(transformers).fillna(0.)
    candidates["other_incident_mw"] = candidates.all_incident_mw - candidates.transformers_mw
    if candidates.all_incident_mw.isna().any() or candidates.assets.sum() != len(model):
        raise ValueError("Missing or repeated grid connection")
    for prefix in ("other", "all"):
        candidates[prefix+"_excess_mw"] = (candidates.candidate_mw-candidates[prefix+"_incident_mw"]).clip(lower=0.)
    return candidates


def demand_coverage(sites, buses, market, plan, expected):
    if (not sites.bus_id.is_unique or not sites.bus_id.map(buses.area).eq(sites.zone).all()
            or set(sites.zone) != set(expected) or not sites.zone.map(plan).eq(sites.planning_area).all()
            or not sites.zone.map(BIDDING_ZONE_EIC).eq(sites.bidding_zone_eic).all()
            or not np.isfinite(sites[["applied_proxy_mwh", "municipal_proxy_mwh"]]).all().all()
            or sites.applied_proxy_mwh.lt(0.).any() or sites.applied_proxy_mwh.gt(sites.municipal_proxy_mwh+1e-6).any()):
        raise ValueError("Invalid demand site, geography or energy")
    result = {}
    for zone, group in sites.groupby("zone"):
        balanced = market.loc[market.area.eq(zone)].set_index("utc_start", verify_integrity=True)
        if not balanced.index.equals(CLOCK) or not np.isfinite(balanced[["demand_mw", "unserved_mw"]]).all().all():
            raise ValueError("Different market coverage")
        served = float((balanced.demand_mw-balanced.unserved_mw).sum()/4)
        applied = float(group.applied_proxy_mwh.sum())
        stats = {"served_mwh": served, "applied_proxy_mwh": applied, "fallback_mwh": served-applied,
                 "sites": len(group), "excess_proxy_mwh": float(group.municipal_proxy_mwh.sum()-applied)}
        if (served <= 0. or served < applied-1e-6 or
                any(abs(v-expected[zone][k]) > 1e-5 for k, v in stats.items())):
            raise ValueError("Proxy energy and 47-area served demand disagree")
        result[zone] = {**stats, "applied_share": applied/served}
    return result


def totals(rows):
    return {"records": len(rows), "mw": round(float(rows.capacity_mw.sum()), 6)}


def coverage(rows, pressure):
    output = {}
    for cohort, group in rows.groupby("cohort"):
        local = pressure.loc[pressure.cohort.eq(cohort)]
        assigned = group.loc[group.candidate_bus.notna()]
        locations = assigned.candidate_bus.nunique()
        if locations != len(local) or abs(assigned.capacity_mw.sum()-local.candidate_mw.sum()) > 1e-6:
            raise ValueError("Candidate bus accounting changed")
        record = {"mw_basis": group.mw_basis.iloc[0], "population": totals(group), "mapped": totals(assigned),
                  "distinct_buses": locations, "candidate_count_share": len(assigned)/len(group),
                  "candidate_mw_share": float(assigned.capacity_mw.sum()/group.capacity_mw.sum()),
                  "network_boundary": totals(group[group.network_boundary_bus.notna()]),
                  "documented_export_voltage": totals(group[group.operator_export_kv.notna()])}
        for field in ("site_evidence", "bus_evidence", "march_status", "zone", "control_area_name"):
            record[field] = {k: totals(v) for k, v in group.groupby(field)}
        for scope in ("all", "other"):
            column = scope+"_excess_mw"
            focus = local.loc[local[column].gt(1e-6)]
            record[scope+"_incident_screen"] = {"buses": len(focus), "assets": int(focus.assets.sum()),
                                               "capacity_mw": round(float(focus.candidate_mw.sum()), 6),
                                               "excess_mw": round(float(focus[column].sum()), 6)}
        output[cohort] = record
    return output


def run(folder, swiss, output, reference=REFERENCE, grid=Path("data/grid")):
    base, prior, captures, buses, branches, market = inputs(folder, swiss, reference, grid)
    identity = read_identity(REGISTRY)
    plan = identity["external_graph_assumptions"] | identity["bidding_zone_to_node"]
    original = prior["assignments.csv"]
    points = prior["de-location-points.csv"]
    fr = original.loc[original.zone.eq("FR")]
    no = original.loc[original.cohort.eq("NO_HYDRO")].assign(march_status="end_2024_carried_forward")
    merged = pd.concat([germany(original[original.cohort.eq("DE_EHV")], points), france(fr), no,
                        switzerland(captures)], ignore_index=True)
    rows = geography(merged, buses, plan, START, END).sort_values(["cohort", "asset_id"])
    if (len(rows) != 2687 or rows.candidate_bus.count() != 548
            or set(rows.bus_evidence) != {"unresolved", "geographic_candidate", "inferred_station_voltage"}):
        raise ValueError("Changed March cohort or candidate scope")
    pressure = screen(rows, branches)
    sites = prior["no-site-demand.csv"]
    demand = demand_coverage(sites, buses, market, plan, base["norway"]["demand_by_zone"])
    report = {"schema": SCHEMA, "purpose": "retrospective_assignment_audit", "forecast_eligible": False,
              "dispatch_eligible": False, "study_start_utc": START.isoformat(), "study_end_exclusive_utc": END.isoformat(),
              "input_digests": {"germany_france_norway": ASSETS, "switzerland": SWISS, "market": MARCH,
                                "buses": BUSES, "branches": GRID_HASH, "planning": FINGERPRINT},
              "source_rows": len(original)+len(captures["units.csv"]), "french_snapshot_rows": len(fr),
              "french_snapshot_ids": fr.asset_id.nunique(), "french_paired_ids": int(rows.zone.eq("FR").sum()),
              "german_point_edges": len(points), "german_points": points.connection_point_id.nunique(),
              "swiss_resources": len(captures["resources.csv"]),
              "asset_records": len(rows), "candidate_assignments": int(rows.candidate_bus.count()),
              "distinct_candidate_buses": len(pressure), "confirmed_injection_buses": 0,
              "cohorts": coverage(rows, pressure), "demand": demand, "exports": {}}
    output.mkdir(parents=True, exist_ok=False)
    for name, frame in (("assets", rows), ("candidate-buses", pressure), ("german-points", points),
                        ("swiss-resources", captures["resources.csv"]), ("norwegian-demand", sites)):
        path = output/(name+".csv")
        frame.to_csv(path, index=False, lineterminator="\n")
        report["exports"][path.name] = {"sha256": _sha256(path), "rows": len(frame)}
    with (output/"verified.json").open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("folder", "swiss", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    run(**vars(parser.parse_args()))
