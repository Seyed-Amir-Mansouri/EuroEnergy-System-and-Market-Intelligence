"""Retrospective checks of mainland French direct RTE connections for the March replay."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import bidding_zone_eic
from euroenergy.planning_identity import FINGERPRINT, REGISTRY, read_identity
from euroenergy.rte_assets import (
    CAPACITY, RTE_OPERATOR_EIC, SITE_FIELDS, _compare_identifiers, _match_sites, _read_registry, _source_table,
)
from euroenergy.rte_lines import SNAPSHOT, terminal_voltages, verified_tables
from euroenergy.sources import _sha256, read_verified_snapshot, snapshot_source


DATES = ("2025-12-31", "2026-09-30")
START, END = "2026-03-23T00:00Z", "2026-03-30T00:00Z"
STABILITY = (
    "asset_name", "installation_municipality", "region_code", "generation_category", "technology",
    "storage_type", "source_version_on", "connected_on", "commissioned_on", *CAPACITY.values(),
)
ELIGIBLE_VOLTAGE = ("at_site_maximum", "below_maximum_code_and_name")


def _direct(rows):
    return rows.loc[rows.included_in_mainland_asset_totals & rows.operator_eic.eq(RTE_OPERATOR_EIC)
                    & rows.connection_mode.eq("direct")].copy()


def _voltage(rows, candidates, named):
    def kv(series):
        return series.str.upper().str.replace(" ", "", regex=False).str.extract(r"^([1-9]\d*)KV$")[0].astype("Int64")

    result = rows.copy()
    connection, maximum = kv(rows.declared_connection_voltage), kv(rows.catalog_site_voltage)
    keys = [(site, int(v)) if pd.notna(site) and pd.notna(v) else None
            for site, v in zip(rows.declared_site_code, connection, strict=True)]
    exact = rows.site_match_status.eq("exact_site_code")
    operating = exact & rows.catalog_site_state.eq("EN EXPLOITATION") & rows.catalog_site_type.eq("Poste de transformation")
    for field, evidence in (("candidate_line_count", candidates), ("name_checked_line_count", named)):
        result[field] = np.where(operating.fillna(False), [len(evidence.get(k, ())) for k in keys], 0)
    # Line evidence cannot override a contradiction with the published maximum.
    rules = [
        (~exact, "site_unresolved"), (~operating.fillna(False), "site_not_operating_transformer"),
        (connection.isna() | maximum.isna(), "not_comparable"),
        (connection > maximum, "above_site_maximum"), (connection == maximum, "at_site_maximum"),
        (result.name_checked_line_count.gt(0), "below_maximum_code_and_name"),
        (result.candidate_line_count.gt(0), "below_maximum_code_only"),
    ]
    result["voltage_evidence"] = np.select(
        [mask.fillna(False).to_numpy(dtype=bool) for mask, _ in rules], [name for _, name in rules],
        default="below_maximum_unconfirmed",
    )
    result["site_confidence"] = np.where(operating.fillna(False), "registry_linked", "unresolved")
    return result


def compare(first, last):
    """Retain the union of direct EICs, including exclusions and changed fields."""
    a, b = [df.set_index("asset_eic", verify_integrity=True) for df in (first, last)]
    ids = a.index.union(b.index).sort_values()
    prior, later = a.reindex(ids), b.reindex(ids)
    columns = ["declared_site_code", "declared_connection_voltage", "reported_installed_mw",
               "site_confidence", "voltage_evidence", "source_version_on"]
    result = prior[columns].add_prefix("earlier_").join(later[columns].add_prefix("later_"))
    change = pd.DataFrame({
        col: ~(prior[col].eq(later[col]).fillna(False) | (prior[col].isna() & later[col].isna()))
        for col in STABILITY
    })
    both = ids.isin(a.index) & ids.isin(b.index)
    result["changed_fields"] = [
        "|".join(change.columns[mask]) if paired else ""
        for mask, paired in zip(change.to_numpy(dtype=bool), both, strict=True)
    ]
    stable = prior.declared_site_code.eq(later.declared_site_code).fillna(False) & (
        prior.declared_connection_voltage.eq(later.declared_connection_voltage).fillna(False))
    result["same_declared_site_and_voltage"] = stable
    missing = prior[["asset_name", "installation_municipality", "generation_category", "technology",
                     "connected_on", "source_version_on", "reported_installed_mw"]].isna().any(axis=1)
    rules = [
        (~ids.isin(b.index), "earlier_only"), (~ids.isin(a.index), "later_only"),
        (~stable, "changed_or_missing_connection"),
        (prior.site_confidence.ne("registry_linked") | later.site_confidence.ne("registry_linked"), "unresolved_site"),
        (prior.invalid_capacity_fields.ne(0) | later.invalid_capacity_fields.ne(0), "invalid_capacity"),
        (change.any(axis=1), "changed_registry_fields"), (missing, "incomplete_identity_or_dates"),
        (~prior.voltage_evidence.isin(ELIGIBLE_VOLTAGE) | ~later.voltage_evidence.isin(ELIGIBLE_VOLTAGE),
         "insufficient_voltage_evidence"),
    ]
    result["march_status"] = np.select(
        [np.asarray(mask, dtype=bool) for mask, _ in rules], [label for _, label in rules],
        default="inferred_between_snapshots",
    )
    inferred = result.march_status.eq("inferred_between_snapshots")
    result["candidate_site_code"] = prior.declared_site_code.where(inferred)
    result["candidate_voltage"] = prior.declared_connection_voltage.where(inferred)
    result["connection_point_id"] = pd.NA
    result["model_bus_id"] = pd.NA
    return result.reset_index()


def _totals(frame):
    mw = frame.reported_installed_mw
    return {"assets": len(frame), "reported_installed_mw": round(float(mw.sum()), 6) if mw.notna().any() else None,
            "missing_mw": int(mw.isna().sum())}


def _coverage(rows, comparison):
    classified = rows.merge(comparison[["asset_eic", "march_status", "same_declared_site_and_voltage"]],
                            on="asset_eic", validate="one_to_one")
    inferred = classified.loc[classified.march_status.eq("inferred_between_snapshots")]
    return {
        "direct": _totals(rows),
        "exact_site_code": _totals(rows.loc[rows.site_match_status.eq("exact_site_code")]),
        "operating_site": _totals(rows.loc[rows.site_confidence.eq("registry_linked")]),
        "operating_at_maximum_or_name_checked": _totals(rows.loc[rows.voltage_evidence.isin(ELIGIBLE_VOLTAGE)]),
        "voltage_evidence": {k: _totals(v) for k, v in rows.groupby("voltage_evidence")},
        "same_declared_site_and_voltage": _totals(classified.loc[classified.same_declared_site_and_voltage]),
        "march_status": {k: _totals(v) for k, v in classified.groupby("march_status")},
        "march_candidates_by_voltage": {k: _totals(v) for k, v in inferred.groupby("voltage_evidence")},
        "march_candidate_sites": int(inferred.declared_site_code.nunique()),
    }


def _load(root):
    manifest = root / "asset-audit-manifest.json"
    spec = json.loads(manifest.read_bytes())
    entries = [snapshot_source(manifest, item, "Europe/Paris") for item in spec["registries"]]
    entries.sort(key=lambda s: s["snapshot_date"])
    site = snapshot_source(manifest, spec["sites"], "Europe/Paris")
    notice = snapshot_source(manifest, spec["renumbering"], "Europe/Paris")
    if (tuple(e["snapshot_date"] for e in entries) != DATES or site["snapshot_date"] != SNAPSHOT
            or notice["snapshot_date"] != "2026-01-30"):
        raise ValueError("Expected December and September registers, January notice and June site catalog")
    tables, sources = verified_tables(root / f"lines-{SNAPSHOT}/manifest.json")
    for item in [site, notice, *entries]:
        sources[item["file"]] = {k: item[k] for k in ("source_ref", "sha256", "snapshot_date", "available_at_utc")}

    def metadata(entry, rows):
        path = Path(entry["path"]).with_suffix("")
        data = Path(str(path) + "-metadata.json").read_bytes()
        meta = json.loads(data)
        fields = meta["metas"]["default"]
        if (not entry["source_ref"].endswith("/" + meta["dataset_id"] + "/exports/csv")
                or not fields["license"] or fields["records_count"] != len(rows)):
            raise ValueError("Inconsistent RTE source metadata")
        sources[entry["file"]].update(license=fields["license"], metadata_sha256=hashlib.sha256(data).hexdigest())
        return meta

    raw = read_verified_snapshot(site)
    sites = _source_table(raw, SITE_FIELDS)
    info = metadata(site, sites)
    if not any(f["name"] == "tension" and f["description"] == "Tension la plus élevée présente sur le site."
               for f in info["fields"]):
        raise ValueError("Check the definition of the site voltage before comparison")
    candidates, named, line_stats = terminal_voltages(tables, sites)
    identifiers, direct = [], []
    for entry in entries:
        rows = _read_registry(read_verified_snapshot(entry), entry["snapshot_date"])
        metadata(entry, rows)
        identifiers.append(rows[["asset_eic", "identity_status"]])
        linked = _voltage(_match_sites(_direct(rows), raw), candidates, named)
        linked.insert(0, "register_snapshot_date", entry["snapshot_date"])
        direct.append(linked)
    aliases, _ = _compare_identifiers(identifiers, read_verified_snapshot(notice))
    if set(aliases["operator_notice_pairs"]) - {"current_code_in_both_snapshots", "same_code_listed_in_notice"}:
        raise ValueError("RTE identifier changes require review before matching direct records")
    return direct, sources, line_stats, aliases["operator_notice_pairs"]


def run(root, output, planning_registry=REGISTRY):
    root, output = Path(root).resolve(), Path(output).resolve()
    if output.is_relative_to(root):
        raise ValueError("Write derived evidence outside the raw archive")
    identity = read_identity(planning_registry)
    planning = identity["external_graph_assumptions"]["FR"]
    direct, sources, stats, notice = _load(root)
    available = max(pd.Timestamp(entry["available_at_utc"]) for entry in sources.values()).isoformat()
    links = compare(*direct)
    links = links.assign(start_utc=START, end_exclusive_utc=END, bidding_zone_eic=bidding_zone_eic("FR"),
                         planning_area_assumption=planning, available_at_utc=available, forecast_eligible=False)
    report = {
        "schema_version": 1, "scope": "in_service_individual_mainland_direct_rte",
        "evidence": "retrospective", "start_utc": START, "end_exclusive_utc": END,
        "forecast_eligible": False, "available_at_utc": available, "availability_basis": "latest_capture",
        "bidding_zone_eic": bidding_zone_eic("FR"), "external_graph_assumption": planning,
        "planning_identity_sha256": FINGERPRINT, "sources": sources, "line_evidence": stats,
        "operator_notice_pairs": notice, "direct_eic_union": len(links),
        "coverage": {date: _coverage(rows, links) for date, rows in zip(DATES, direct, strict=True)},
        "confirmed_connection_points": int(links.connection_point_id.notna().sum()),
        "confirmed_model_buses": int(links.model_bus_id.notna().sum()),
    }
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        folder = Path(temp)
        observed = pd.concat(direct, ignore_index=True).sort_values(["register_snapshot_date", "asset_eic"])
        observed = observed.assign(available_at_utc=available, forecast_eligible=False)
        for name, frame in (("observations.csv", observed), ("march-candidates.csv", links)):
            frame.to_csv(folder / name, index=False, lineterminator="\n")
            report.setdefault("output_sha256", {})[name] = _sha256(folder / name)
        (folder / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        for name in (*report["output_sha256"], "summary.json"):
            (folder / name).replace(output / name)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--planning-registry", type=Path, default=REGISTRY)
    args = parser.parse_args()
    run(args.root, args.output, args.planning_registry)
