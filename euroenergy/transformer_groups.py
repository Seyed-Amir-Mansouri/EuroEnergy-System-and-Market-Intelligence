"""Join the Italian screen to the March registry and test export bounds across transformer groups."""

import argparse
import json
from pathlib import Path
from shutil import copyfile

import pandas as pd

from euroenergy import physical_registry as registry
from euroenergy.italian_locations import MARCH, italian, march_records, summarize
from euroenergy.planning_identity import REGISTRY, read_identity
from euroenergy.routing_inventory import verified
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256
from euroenergy.zone_configuration import capacity_issues, planning_codes
from euroenergy.zone_configuration_sources import DATES


BASE = "3b7d43f1398257e1bc1470a96e1efe3f012a4015a5db3d7b732f1a20bd37dbe7"
ITALY = "1f99c3349555b4b87e9921d1a4bcbf2d031b7d2516bcb5be9ed2b6174577441d"
REPORTS = Path("docs/benchmarks")
LINES = "034cabeafc3f06b075409d4a61a39c83d758e6bff882c2194b3779ab72754ed5"


def unit_rows(records, links, plan, buses):
    """Expand only reconciled units. Neither a reported voltage nor a town code is a confirmed site."""
    result = []
    for plant, link in zip(records, links, strict=True):
        zone, bus = plant["zone"], link["bus_id"]
        if (link["resource_eic"] != plant["resource_eic"] or link["units"] != sorted(plant["units"])
                or link["zone"] != zone or link["planning_area"] != plan[zone] or link["zone_eic"] != plant["zone_eic"]
                or link["capacity_issues"] != capacity_issues(plant) or plant["effective_date"] > DATES[1]
                or link["operator_confirmed"] or link["dispatch_eligible"]
                or link["known_mw"] != plant["capacity_mw"] or link["voltage_kv"] != plant["voltage_kv"]):
            raise ValueError("Inconsistent Italian resource or unit evidence")
        if bus is not None and (link["capacity_issues"] or link["bus_basis"] != "geographic_candidate"
                                or buses.at[bus, "voltage"] != plant["voltage_kv"] or buses.at[bus, "area"] != zone):
            raise ValueError("Invalid Italian candidate bus or registered voltage")
        if link["capacity_issues"]:
            continue
        for key, unit in plant["units"].items():
            if key != unit["unit_eic"] or key[2] != "W":
                raise ValueError("Expected a generating unit EIC")
            result.append(dict(cohort="IT_A95", asset_id=key, asset_eic=key, id_scheme="W-EIC",
                               inventory_vintage="/".join(DATES), zone=zone, bidding_zone_eic=plant["zone_eic"],
                               planning_area=plan[zone], capacity_mw=unit["capacity_mw"], mw_basis="A95_unit",
                               site_evidence="unresolved", bus_evidence=link["bus_basis"], candidate_bus=bus,
                               march_status="consistent_A95_snapshots", voltage_evidence="A95_high_voltage_limit",
                               forecast_eligible=False, name=unit["name"], resource_eic=plant["resource_eic"],
                               technology=unit["technology"], implementation_date=plant["effective_date"],
                               control_area_eic=plant["control_area_eic"], confirmed_injection_bus=None,
                               network_boundary_bus=None, high_voltage_bus=None, operator_export_kv=None))
    return pd.DataFrame(result)


def groups(branches):
    """Use only model transformer edges, never geography or similar site names."""
    parents = {}

    def root(node):
        while node in parents:
            node = parents[node]
        return node

    for a, b in branches.loc[branches.kind.eq("transformers"), ["bus0", "bus1"]].itertuples(index=False):
        first, second = sorted([root(a), root(b)])
        if first != second:
            parents[second] = first
    return {node: root(node) for node in set(branches.bus0) | set(branches.bus1)}


def circuit_counts(branches):
    source = registry.checked(Path("data/grid/lines.csv"), LINES, quotechar="'",
                              usecols=["line_id", "bus0", "bus1", "s_nom", "circuits", "under_construction"])
    lines = branches[branches.kind.eq("lines")]
    data = source.set_index("line_id", verify_integrity=True).loc[lines.index]
    if (not data.bus0.eq(lines.bus0).all() or not data.bus1.eq(lines.bus1).all()
            or not data.s_nom.eq(lines.rating_mw).all() or not data.under_construction.eq("f").all()
            or not data.circuits.isin([1, 2, 3, 4]).all()):
        raise ValueError("Original line ratings, endpoints or circuit counts disagree")
    return data.circuits


def export_bounds(pressure, branches, circuits):
    """Compare simultaneous nameplate export with every model edge crossing the group once."""
    mapping = groups(branches)
    nodes = pd.Series(mapping).value_counts()
    sides = branches[["bus0", "bus1"]].apply(lambda s: s.map(mapping))
    outside = sides.bus0.ne(sides.bus1)
    if (outside & branches.kind.eq("transformers")).any():
        raise ValueError("Transformer grouping failed")
    candidate = pressure.assign(component=pressure.candidate_bus.map(mapping))
    if (candidate.component.isna().any() or candidate.groupby("component").cohort.nunique().gt(1).any()
            or candidate.groupby("component").zone.nunique().gt(1).any()):
        raise ValueError("Missing or mixed market geography or capacity basis")
    if (not circuits.index.equals(branches[branches.kind.eq("lines")].index)
            or not circuits.isin([1, 2, 3, 4]).all()):
        raise ValueError("Unmatched circuit inventory")
    # Only AC lines enter the single-circuit sensitivity. Leave other exits at their full ratings.
    per_circuit = branches.rating_mw.div(circuits.reindex(branches.index)).fillna(0.)
    legs = pd.concat([pd.DataFrame(dict(component=sides.loc[outside, side],
                                       mw=branches.loc[outside, "rating_mw"], circuit_mw=per_circuit[outside]))
                      for side in ("bus0", "bus1")])
    result = candidate.groupby(["component", "cohort", "zone", "mw_basis"]).agg(
        assets=("assets", "sum"), candidate_buses=("candidate_bus", "size"), candidate_mw=("candidate_mw", "sum"),
        individual_excess_mw=("all_excess_mw", "sum")).reset_index()
    result["model_buses"] = result.component.map(nodes)
    edge = legs.groupby("component").mw
    result["outgoing_edges"] = result.component.map(edge.size()).fillna(0).astype(int)
    result["outgoing_mw"] = result.component.map(edge.sum()).fillna(0.)
    result["largest_edge_mw"] = result.component.map(edge.max()).fillna(0.)
    result["remaining_mw"] = result.outgoing_mw-result.largest_edge_mw
    result["without_largest_excess_mw"] = (result.candidate_mw-result.remaining_mw).clip(lower=0.)
    result["largest_ac_circuit_mw"] = result.component.map(legs.groupby("component").circuit_mw.max()).fillna(0.)
    result["without_circuit_excess_mw"] = (result.candidate_mw-result.outgoing_mw+result.largest_ac_circuit_mw).clip(lower=0.)
    result["group_excess_mw"] = (result.candidate_mw-result.outgoing_mw).clip(lower=0.)
    result["additional_mw"] = (result.group_excess_mw-result.individual_excess_mw).clip(lower=0.)
    result["joint_lower_bound_mw"] = result[["group_excess_mw", "individual_excess_mw"]].max(axis=1)
    return result


def joint_stats(data):
    flagged = data[data.joint_lower_bound_mw.gt(1e-6)]
    reduced = data[data.without_largest_excess_mw.gt(1e-6)]
    circuit = data[data.without_circuit_excess_mw.gt(1e-6)]
    return dict(groups=len(data), multi_bus_groups=int(data.model_buses.gt(1).sum()),
                with_ac_line=int(data.largest_ac_circuit_mw.gt(0.).sum()),
                without_ac_circuit=dict(groups=len(circuit), assets=int(circuit.assets.sum()),
                                        candidate_mw=round(float(circuit.candidate_mw.sum()), 6),
                                        excess_mw=round(float(circuit.without_circuit_excess_mw.sum()), 6)),
                single_edge_groups=int(data.outgoing_edges.eq(1).sum()),
                without_largest=dict(groups=len(reduced), assets=int(reduced.assets.sum()),
                                     candidate_mw=round(float(reduced.candidate_mw.sum()), 6),
                                     excess_mw=round(float(reduced.without_largest_excess_mw.sum()), 6)),
                flagged_groups=len(flagged), affected_assets=int(flagged.assets.sum()),
                affected_mw=round(float(flagged.candidate_mw.sum()), 6),
                groups_tightened=int(data.additional_mw.gt(1e-6).sum()),
                additional_mw=round(float(data.additional_mw.sum()), 6),
                joint_lower_bound_mw=round(float(data.joint_lower_bound_mw.sum()), 6))


def run(original, locations, stable, output):
    base = verified(REPORTS/"march-2026-physical-registry.json", BASE)
    result = verified(REPORTS/"italian-locations-2026.json", ITALY)
    files = base["exports"]
    if (verified(original/"verified.json", BASE) != base or verified(locations/"report.json", ITALY) != result
            or any(_sha256(original/name) != item["sha256"] for name, item in files.items())):
        raise ValueError("Unverified source cohorts")
    links = json.loads((locations/"assignments.json").read_bytes())
    data = march_records(stable)
    if summarize(links) != result["coverage"] or digest(data) != result["stable_sha256"]:
        raise ValueError("Changed Italian assignments")
    source = registry.REFERENCE/"joint"
    buses = registry.checked(source/"grid_redispatch.csv", registry.BUSES, index_col="bus_id")
    branches = registry.checked(source/"grid_branches.csv", registry.GRID_HASH, index_col="branch")
    italy = unit_rows(italian(data), links, planning_codes(), buses)
    plan = read_identity(REGISTRY)
    rows = registry.geography(italy, buses, plan["bidding_zone_to_node"], registry.START, registry.END)
    # Preserve the four-country exports byte for byte as a prefix, including source decimal strings.
    output.mkdir(exist_ok=False, parents=True)
    file = output/"assets.csv"
    copyfile(original/file.name, file)
    columns = pd.read_csv(file, nrows=0).columns
    if not set(rows.columns).issubset(columns):
        raise ValueError("Unrecognized assignment fields")
    rows.sort_values("asset_id").reindex(columns=columns).to_csv(file, mode="a", index=False, header=False,
                                                                 lineterminator="\n")
    combined = pd.read_csv(file, dtype={"asset_id": str}, float_precision="round_trip")
    all_areas = plan["external_graph_assumptions"] | plan["bidding_zone_to_node"]
    check = registry.geography(combined, buses, all_areas, registry.START, registry.END)
    if not check.planning_basis.equals(combined.planning_basis) or not check.candidate_kv.equals(combined.candidate_kv):
        raise ValueError("Planning evidence or voltage changed in the merged register")
    pressure = registry.screen(combined, branches)
    circuits = circuit_counts(branches)
    bounds = export_bounds(pressure, branches, circuits)
    cohorts = registry.coverage(combined, pressure)
    if (any(cohorts[k] != v for k, v in base["cohorts"].items()) or combined.dispatch_eligible.any()
            or cohorts["IT_A95"]["mapped"]["mw"] != result["coverage"]["candidates"]["reconciled_mw"]
            or cohorts["IT_A95"]["population"]["mw"] != result["coverage"]["registered"]["reconciled_mw"]
            or int(bounds.assets.sum()) != combined.candidate_bus.count()):
        raise ValueError("Inconsistent candidate totals or change to a previous cohort")
    report = dict(schema=registry.SCHEMA, forecast_eligible=False, dispatch_eligible=False,
                  purpose="retrospective_assignment_audit", stress="remove_largest_outgoing_model_branch_per_group",
                  circuit_sensitivity="remove_largest_equal_share_ac_circuit_per_group", lines_sha256=LINES,
                  line_counts_by_circuits=circuits.value_counts().sort_index().to_dict(),
                  study_start_utc=base["study_start_utc"], study_end_exclusive_utc=base["study_end_exclusive_utc"],
                  four_country_sha256=BASE, italian_sha256=ITALY, asset_records=len(combined),
                  candidate_assignments=int(combined.candidate_bus.count()), distinct_candidate_buses=len(pressure),
                  confirmed_injection_buses=0, cohorts=cohorts, demand=base["demand"],
                  transformer_groups={k: joint_stats(g) for k, g in bounds.groupby("cohort")},
                  exports={"assets.csv": dict(sha256=_sha256(file), rows=len(combined))})
    for name, frame in (("candidate-buses.csv", pressure), ("transformer-groups.csv", bounds)):
        frame.to_csv(output/name, index=False, lineterminator="\n")
        report["exports"][name] = dict(sha256=_sha256(output/name), rows=len(frame))
    with (output/"verified.json").open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, sort_keys=True, indent=2, allow_nan=False)
        out.write("\n")
    print(report["transformer_groups"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("original", "locations", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--stable", type=Path, default=MARCH)
    run(**vars(parser.parse_args()))
