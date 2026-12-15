"""Reconcile retrospective physical assignments without transferring them into dispatch."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import bidding_zone_eic
from euroenergy.norwegian_spatial import _capacity_shares, _load_profiles
from euroenergy.planning_identity import FINGERPRINT, REGISTRY, read_identity
from euroenergy.rte_connections import DATES, END, START
from euroenergy.sources import _sha256


NORWAY = tuple(f"NO{i}" for i in range(1, 6))
BENCHMARKS = Path("docs/benchmarks")


def _checked(path, digest):
    if _sha256(path) != digest:
        raise ValueError(f"{path.name} differs from the archived evidence")
    return path


def _json(path):
    return json.loads(path.read_bytes())


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _totals(group):
    return {"records": len(group), "mw": round(float(group.capacity_mw.sum()), 6)}


def _summarize(rows):
    if (rows.empty or rows.asset_id.isna().any() or rows.duplicated(["cohort", "asset_id"]).any()
            or not np.isfinite(rows.capacity_mw).all() or rows.capacity_mw.lt(0).any()
            or not rows.zone.map(bidding_zone_eic).eq(rows.bidding_zone_eic).all()
            or rows.planning_area.isna().any() or rows.confirmed_injection_bus.notna().any()):
        raise ValueError("Invalid asset key, zone, power or injection claim")
    summary = {}
    for cohort, group in rows.groupby("cohort"):
        if group.mw_basis.nunique() != 1:
            raise ValueError("Do not pool different capacity measures")
        summary[cohort] = {
            "mw_basis": group.mw_basis.iloc[0], "total": _totals(group),
            **{field: {k: _totals(v) for k, v in group.groupby(field)}
               for field in ("zone", "site_evidence", "bus_evidence")},
            "with_network_boundary": _totals(group.loc[group.network_boundary_bus.notna()]),
            "with_single_geographic_candidate": _totals(group.loc[group.bus_evidence.eq("geographic_candidate")]),
        }
        if group.registry_point_count.notna().any():
            if group.registry_point_count.isna().any():
                raise ValueError("Incomplete registry point coverage within a cohort")
            for threshold, field in ((0, "with_registry_points"), (1, "with_multiple_points")):
                summary[cohort][field] = _totals(group.loc[group.registry_point_count.gt(threshold)])
    return summary


def _german_links(units, current, april, named):
    """Validate all point edges before projecting one row per unit."""
    keys = ["mastr_id", "technical_location_id", "connection_point_id"]
    for table in (current, april):
        if (table[keys].isna().any().any() or table.duplicated(["mastr_id", "connection_point_id"]).any()
                or not table.mastr_id.isin(units.mastr_id).all()):
            raise ValueError("Invalid German unit to connection point relationship")
    linked = current.merge(april, on=keys, how="outer", validate="one_to_one", indicator=True,
                           suffixes=("_current", "_april"))
    if not linked._merge.eq("both").all() or not current.planned.eq(False).all():
        raise ValueError("German registry vintages disagree or include planned points")
    mapping = named.set_index("mastr_id", verify_integrity=True)
    selected = units.set_index("mastr_id", verify_integrity=True).reindex(mapping.index)
    if (not selected.unique_unit_eic.eq(mapping.unit_eic).all()
            or not selected.net_capacity_mw.eq(mapping.registered_net_capacity_mw).all()
            or not selected.candidate_bus_ids.eq(mapping.geographic_candidate_bus).all()
            or mapping.grid_connection_bus.isna().any()
            or len(named.merge(current, on=["mastr_id", "connection_point_id"])) != len(named)):
        raise ValueError("Named German boundary does not match the unit and registered point")
    return linked.drop(columns="_merge"), mapping


def _germany(folder, evidence, buses, identity):
    inventory = _json(folder / "summary.json")
    april = _json(folder / "april-2026-connection-comparison.json")
    boundary = _json(folder / "named-substations/verification.json")
    if (inventory["grid_sha256"] != evidence["grid_sha256"] or boundary["grid_sha256"] != evidence["grid_sha256"]
            or april["nominal_snapshot_date"] != "2026-04-01" or inventory["distance_limit_km"] != 5):
        raise ValueError("German grid, archive or search radius mismatch")
    sources = inventory["sources"]
    hashes = {"plant_site_candidates.csv": inventory["output_sha256"],
              "registered_connection_points.csv": inventory["mastr_connection_coverage"]["output_sha256"]}
    if hashes != boundary["inputs_sha256"]:
        raise ValueError("German named connections refer to different source files")
    hashes["april-2026-registered-connection-points.csv"] = april["matched_table_sha256"]
    hashes["named-substations/named-grid-connection-buses.csv"] = boundary["mapping_csv_sha256"]
    plants, current, points, named = [pd.read_csv(_checked(folder / f, h)) for f, h in hashes.items()]
    units = plants.loc[plants.country_name.eq("Deutschland") & plants.registry_status.eq("InBetrieb")
                       & plants.reported_voltage_class.eq("Hoechstspannung")].copy()
    links, mapping = _german_links(units, current, points, named)
    if (not mapping.grid_connection_bus.map(buses.voltage).eq(mapping.voltage_kv).all()
            or len(units) != inventory["german_operating_transmission_units"]
            or links.mastr_id.nunique() != april["same_location_and_ehv_connection_ids"]):
        raise ValueError("German boundary voltage or unit coverage changed")
    units = units.set_index("mastr_id")
    counts = links.groupby("mastr_id").size().reindex(units.index, fill_value=0)
    candidate = units.candidate_status.eq("single_bus_candidate")
    rows = pd.DataFrame({
        "cohort": "DE_EHV", "asset_id": units.index, "asset_eic": units.unique_unit_eic,
        "id_scheme": "MaStR", "inventory_vintage": sources["bnetza"]["snapshot_date"],
        "zone": "DE-LU", "bidding_zone_eic": units.bidding_zone_eic,
        "planning_area": identity["external_graph_assumptions"]["DE-LU"], "capacity_mw": units.net_capacity_mw,
        "mw_basis": "net", "registry_point_count": counts,
        "site_evidence": np.select([units.index.isin(mapping.index), counts.gt(0)],
                                   ["corroborated_boundary", "registry_linked"], default="unresolved"),
        "site_name": mapping.station.reindex(units.index),
        "network_boundary_bus": mapping.grid_connection_bus.reindex(units.index),
        "bus_evidence": np.where(candidate, "geographic_candidate", "unresolved"),
        "candidate_bus": units.candidate_bus_ids.where(candidate),
    })
    evidence["germany"] = {
        "source_sha256": {k: v["sha256"] for k, v in sources.items()}, "files_sha256": hashes,
        "snapshot_dates": {k: v["snapshot_date"] for k, v in sources.items()},
        "available_at_utc": {k: v["available_at_utc"] for k, v in sources.items()},
        "nominal_archive_date": april["nominal_snapshot_date"], "archive_retrieved_utc": april["retrieved_utc"],
        "archive_evidence_sha256": april["historical_evidence_sha256"], "verified_utc": boundary["verified_utc"],
        "unit_point_edges": len(links), "distinct_points": int(links.connection_point_id.nunique()),
        "distinct_locations": int(links.technical_location_id.nunique()),
        "mw_overcount_if_summed_per_edge": round(float(((counts - 1).clip(lower=0) * units.net_capacity_mw).sum()), 6),
        "corroborated_boundaries_with_competing_sites": int(
            units.loc[mapping.index, "candidate_status"].eq("competing_sites").sum()),
    }
    return rows, links


def _france(folder, evidence, identity):
    benchmark = _json(BENCHMARKS / "rte-connections-2026.json")
    if _json(folder / "summary.json") != benchmark or benchmark["planning_identity_sha256"] != FINGERPRINT:
        raise ValueError("Unexpected French connection audit")
    for name, digest in benchmark["output_sha256"].items():
        _checked(folder / name, digest)
    obs = pd.read_csv(folder / "observations.csv")
    comparison = pd.read_csv(folder / "march-candidates.csv").set_index("asset_eic", verify_integrity=True)
    if (set(obs.register_snapshot_date) != set(DATES) or set(obs.asset_eic) != set(comparison.index)
            or comparison.forecast_eligible.any() or comparison.model_bus_id.notna().any()):
        raise ValueError("Unexpected French cohort or forecast eligibility")
    evidence["france"] = {"audit_canonical_sha256": _digest(benchmark),
                          "available_at_utc": benchmark["available_at_utc"], "snapshot_dates": list(DATES)}
    return pd.DataFrame({
        "cohort": "FR_DIRECT_" + obs.register_snapshot_date, "asset_id": obs.asset_eic, "asset_eic": obs.asset_eic,
        "id_scheme": "W-EIC", "inventory_vintage": obs.register_snapshot_date,
        "zone": "FR", "bidding_zone_eic": obs.bidding_zone_eic, "capacity_mw": obs.reported_installed_mw,
        "planning_area": identity["external_graph_assumptions"]["FR"], "mw_basis": "installed",
        "site_evidence": obs.site_confidence, "site_id": obs.declared_site_code.where(obs.site_confidence.eq("registry_linked")),
        "site_name": obs.catalog_site_name.where(obs.site_confidence.eq("registry_linked")),
        "bus_evidence": "unresolved", "march_status": obs.asset_eic.map(comparison.march_status),
        "voltage_evidence": obs.voltage_evidence,
    })


def _demand(sites, hourly, market, timeline):
    reports, details = {}, []
    if (not hourly.index.equals(timeline.floor("h").unique()) or not hourly.columns.equals(sites.index)
            or not np.isfinite(hourly.to_numpy()).all() or (hourly.to_numpy() < 0).any()):
        raise ValueError("Unexpected Norwegian hourly profile or site order")
    for zone, group in sites.groupby("area"):
        data = market.loc[market.area.eq(zone)].sort_values("utc_start")
        served = (data.demand_mw - data.unserved_mw).to_numpy()
        if (not pd.DatetimeIndex(data.utc_start).equals(timeline) or not np.isfinite(served).all()
                or (served < 0).any() or (data.unserved_mw < 0).any()):
            raise ValueError("Incomplete or invalid Norwegian served demand")
        # A site's MWh for a whole hour has the same numeric value as mean MW over that hour.
        values = hourly.loc[timeline.floor("h"), group.index].to_numpy()
        mapped = values.sum(axis=1)
        used = np.minimum(mapped, served)
        fraction = np.divide(used, mapped, out=np.zeros_like(used), where=mapped > 0)
        weights = values * fraction[:, None]
        if not np.allclose(weights.sum(axis=1), used, atol=1e-8, rtol=0):
            raise ValueError("Demand allocation lost energy")
        details.append(pd.DataFrame({
            "bus_id": group.index, "zone": zone, "bidding_zone_eic": bidding_zone_eic(zone),
            "planning_area": group.planning_node, "municipal_proxy_mwh": values.sum(axis=0) / 4,
            "applied_proxy_mwh": weights.sum(axis=0) / 4,
        }))
        reports[zone] = {
            "sites": len(group), "served_mwh": float(served.sum()/4), "applied_proxy_mwh": float(used.sum()/4),
            "excess_proxy_mwh": float((mapped-used).sum()/4), "fallback_mwh": float((served-used).sum()/4),
            "quarters_capped": int((mapped-served > 1e-6).sum()),
        }
    return reports, pd.concat(details, ignore_index=True)


def _norway(folder, market, evidence, buses, identity):
    benchmark = _json(BENCHMARKS / "march-2026-norwegian-spatial.json")
    if benchmark["sources"]["grid_sha256"] != evidence["grid_sha256"]:
        raise ValueError("Norwegian grid mismatch")
    for name, digest in benchmark["spatial_files_sha256"].items():
        _checked(folder / name, digest)
    sites = pd.read_csv(folder / "sites.csv").set_index("bus_id", verify_integrity=True)
    plants = pd.read_csv(folder / "hydro_plants.csv")
    _capacity_shares(plants, sites)
    plants = plants.loc[plants.capacity_mw.gt(0)]
    planning = identity["bidding_zone_to_node"]
    if (not sites.index.to_series().map(buses.voltage).eq(sites.voltage).all() or set(sites.area) != set(NORWAY)
            or not sites.area.map(planning).eq(sites.planning_node).all()
            or not plants.zone.map(planning).eq(plants.planning_node).all()):
        raise ValueError("Norwegian grid voltage or planning area mismatch")
    timeline = pd.date_range(START, END, freq="15min", inclusive="left")
    hourly = _load_profiles(folder, sites, timeline)["all"]
    file = _checked(market / "zonal_clearing.csv", benchmark["sources"]["replay_sha256"]["zonal_clearing.csv"])
    demand = pd.read_csv(file, usecols=["area", "utc_start", "demand_mw", "unserved_mw"], parse_dates=["utc_start"])
    by_zone, details = _demand(sites, hourly, demand, timeline)
    reference = benchmark["cases"]["both"]["demand"]
    for key in ("served_mwh", "applied_proxy_mwh", "excess_proxy_mwh", "quarters_capped"):
        if not np.isclose(sum(row[key] for row in by_zone.values()), reference[key], atol=1e-5, rtol=0):
            raise ValueError(f"{key} does not reproduce the spatial benchmark")
    evidence["norway"] = {
        "benchmark_canonical_sha256": _digest(benchmark), "inventory_basis": "end_2024_carried_forward",
        "station_retrieved_utc": benchmark["hydro"]["station_snapshot"]["retrieved_utc"],
        "workbook_retrieved_utc": benchmark["hydro"]["workbook_retrieved_utc"],
        "municipal_retrieved_utc": benchmark["demand"]["municipal_consumption"]["retrieved_utc"],
        "demand_basis": "hourly_municipal_proxy_capped_at_served_demand", "demand_by_zone": by_zone,
    }
    linked = ~plants.station_link.eq("unresolved")
    rows = pd.DataFrame({
        "cohort": "NO_HYDRO", "asset_id": plants.plant_id.astype(str), "zone": plants.zone,
        "id_scheme": "NVE", "inventory_vintage": "end_2024",
        "bidding_zone_eic": plants.bidding_zone_eic, "planning_area": plants.planning_node,
        "mw_basis": "positive_inventory", "capacity_mw": plants.capacity_mw, "site_evidence": plants.station_link,
        "site_id": plants.station_object_id.where(linked).astype("Int64").astype("string"),
        "site_name": plants.station_name.where(linked), "bus_evidence": plants.bus_basis,
        "candidate_bus": plants.bus_id,
    })
    return rows, details


def _french_candidates(fr, candidates, buses):
    eligible = fr.loc[fr.march_status.eq("inferred_between_snapshots")]
    labels = candidates.set_index("asset_eic", verify_integrity=True)
    if (set(eligible.asset_id) != set(labels.index) or eligible.groupby("asset_id").size().ne(2).any()
            or eligible.duplicated(["cohort", "asset_id"]).any() or labels.confirmed_injection_bus.any()
            or labels.forecast_eligible.any() or not labels.zone.eq("FR").all()
            or not labels.candidate_bus.notna().equals(labels.bus_evidence.eq("geographic_candidate"))):
        raise ValueError("Invalid French candidate scope")
    for field in ("site_id", "bidding_zone_eic"):
        if not eligible.asset_id.map(labels[field]).eq(eligible[field]).fillna(False).all():
            raise ValueError("Different French registry evidence")
    if (not np.allclose(eligible.asset_id.map(labels.installed_mw), eligible.capacity_mw, rtol=0, atol=1e-6)
            or not eligible.asset_id.map(labels.planning_assumption).eq(eligible.planning_area).fillna(False).all()):
        raise ValueError("Different French installed capacity or planning area")
    bus = labels.loc[labels.candidate_bus.notna()]
    actual = buses.reindex(bus.candidate_bus)
    if (not actual.country.eq("FR").all() or not actual.dc.eq("f").all()
            or not np.array_equal(actual.voltage.to_numpy(), bus.voltage.to_numpy())):
        raise ValueError("Incorrect French grid country or voltage")
    result = fr.copy()
    result["candidate_bus"] = fr.asset_id.map(labels.candidate_bus)
    result["bus_evidence"] = fr.asset_id.map(labels.bus_evidence).fillna("unresolved")
    return result


def _attach_french(fr, folder, buses, evidence):
    published = _json(BENCHMARKS / "march-2026-french-spatial.json")["assignments"]
    if (_json(folder / "summary.json") != published or published["geography"]["grid_sha256"] != evidence["grid_sha256"]
            or published["start_utc"] != START or published["end_exclusive_utc"] != END):
        raise ValueError("Unexpected French geographical audit")
    path = _checked(folder / "candidate-buses.csv", published["output_sha256"])
    evidence["france"]["march_geography"] = {
        "audit_canonical_sha256": _digest(published), "available_at_utc": published["available_at_utc"],
        "distinct_screened": published["screened"], "candidate_sha256": published["output_sha256"],
    }
    return _french_candidates(fr, pd.read_csv(path, dtype={"asset_eic": "string"}), buses)


def run(generation, norway, market, grid, output, planning_registry=REGISTRY, *, french_links=None):
    identity = read_identity(planning_registry)
    shared_grid = _json(BENCHMARKS / "march-2026-norwegian-spatial.json")["sources"]["grid_sha256"]
    for name, digest in shared_grid.items():
        _checked(grid / name, digest)
    buses = pd.read_csv(grid / "buses.csv").set_index("bus_id", verify_integrity=True)
    evidence = {
        "schema_version": 1, "grid_sha256": shared_grid, "planning_identity_sha256": FINGERPRINT,
        "forecast_eligible": False, "purpose": "retrospective_assignment_audit",
        "target_start_utc": START, "target_end_exclusive_utc": END,
        "confirmed_injection_buses": 0, "planning_basis": {"NO": "inferred", "DE": "external", "FR": "external"},
    }
    de, links = _germany(generation / "de-registered-connections", evidence, buses, identity)
    fr = _france(generation / "rte-connections", evidence, identity)
    if french_links is not None:
        fr = _attach_french(fr, french_links, buses, evidence)
    no, details = _norway(norway, market, evidence, buses, identity)
    assets = pd.concat([de, fr, no], ignore_index=True).sort_values(["cohort", "asset_id"])
    assets["registry_point_count"] = assets.registry_point_count.astype("Int64")
    assets["confirmed_injection_bus"] = pd.NA
    assets["forecast_eligible"] = False
    if (not assets.candidate_bus.dropna().isin(buses.index).all()
            or not assets.candidate_bus.isna().equals(assets.bus_evidence.eq("unresolved"))):
        raise ValueError("Missing or unrecognized bus candidate")
    evidence["cohorts"] = _summarize(assets)
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        folder = Path(temp)
        for name, frame in (("assignments.csv", assets), ("de-location-points.csv", links),
                            ("no-site-demand.csv", details)):
            frame.to_csv(folder / name, index=False, lineterminator="\n")
            evidence.setdefault("output_sha256", {})[name] = _sha256(folder / name)
        (folder / "summary.json").write_text(json.dumps(evidence, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        for name in (*evidence["output_sha256"], "summary.json"):
            (folder / name).replace(output / name)
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("generation", "norway", "market", "grid", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--planning-registry", type=Path, default=REGISTRY)
    parser.add_argument("--french-links", type=Path, help="Attach March municipal candidates to both register vintages")
    run(**vars(parser.parse_args()))
