"""Cross-month version and W-EIC checks for the French March nuclear development replay."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.entsoe_outages import ARCHIVE_ITEM, NOTICE, QUARTER, _notice_snapshots, _read_month, outage_unit_caps
from euroenergy.entsoe_schedule import EIC
from euroenergy.french_independent import save
from euroenergy.nordic_archive import CLOCK, END, START
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256


MONTHS = pd.date_range("2025-12-01T00:00Z", "2026-05-01T00:00Z", freq="MS")
ASSETS = Path("docs/benchmarks/march-2026-french-spatial.json")
METHODS = ("march_only", "cross_month", "final_retrospective")
VERSION_INFO = [*NOTICE, "asset_code", "production_type", "outage_type", "status", "published_at_utc",
                "outage_start_utc", "outage_end_utc", "OldVersion"]


def _assets(links):
    trusted = json.loads(ASSETS.read_bytes())["assignments"]
    table = links / "candidate-buses.csv"
    if (json.loads((links / "summary.json").read_bytes()) != trusted or _sha256(table) != trusted["output_sha256"]
            or pd.Timestamp(trusted["start_utc"]) != START or pd.Timestamp(trusted["end_exclusive_utc"]) != END):
        raise ValueError("Unverified French asset history")
    rows = pd.read_csv(table, dtype={"asset_eic": "string", "region": "string", "candidate_bus": "string"})
    cohort = rows[rows.category.eq("Nucléaire")].set_index("asset_eic", verify_integrity=True).sort_index()
    if (len(cohort) != 57 or cohort.installed_mw.sum() != 62990 or not cohort.installed_mw.gt(0.).all()
            or cohort.forecast_eligible.any() or cohort.confirmed_injection_bus.any()
            or not cohort.site_evidence.eq("registry_linked").all()
            or not cohort.candidate_bus.notna().equals(cohort.bus_evidence.eq("geographic_candidate"))):
        raise ValueError("Different French nuclear W-EIC cohort")
    return cohort, trusted["output_sha256"]


def _archive(raw):
    chunks, sources = [], {}
    for month in MONTHS:
        path = raw / "generation-outages" / f"{month:%Y_%m}_{ARCHIVE_ITEM}.zip"
        sha = _sha256(path)
        table = _read_month(path, path.read_bytes(), "FR", include_flags=True)
        chunk = table.loc[table.production_type.eq("Nuclear")].copy()
        if (_sha256(path) != sha or chunk.empty or not chunk.OldVersion.isin(["true", "false"]).all()
                or not chunk.pop("area_type").eq("BZN/CTA").all()
                or chunk.duplicated(NOTICE).any() or chunk.segment_start_utc.lt(month).any()
                or chunk.segment_end_utc.gt(month + pd.offsets.MonthBegin(1)).any()
                or chunk.segment_start_utc.lt(chunk.outage_start_utc).any()
                or chunk.segment_end_utc.gt(chunk.outage_end_utc).any()):
            raise ValueError(f"Unexpected monthly French nuclear source {path.name}")
        sources[path.name] = {"sha256": sha, "nuclear_rows": len(chunk)}
        chunks.append(chunk)
    combined = pd.concat(chunks, ignore_index=True)
    march = chunks[3]
    ids = march.instance_code.unique()
    matched = combined[combined.instance_code.isin(ids)].copy()
    overlap = combined.outage_start_utc.lt(END) & combined.outage_end_utc.gt(START)
    if not combined.loc[overlap, "instance_code"].isin(ids).all():
        raise ValueError("Notice overlaps the development week but lacks a March record")
    return march, matched, sources


def _versions(march, combined):
    versions = combined[VERSION_INFO].drop_duplicates().sort_values(NOTICE)
    by_id = versions.groupby("instance_code")
    latest = by_id.tail(1)
    if (versions.duplicated(NOTICE).any() or by_id.asset_code.nunique().ne(1).any()
            or not latest.OldVersion.eq("false").all()
            or not versions.OldVersion.eq("false").equals(versions.version.eq(by_id.version.transform("max")))):
        raise ValueError("Contradictory nuclear versions, assets or latest flags")
    march_latest = march.sort_values(NOTICE).groupby("instance_code").tail(1)
    anomalies = by_id.published_at_utc.diff().lt(pd.Timedelta(0))
    return {
        "march_instances": int(march.instance_code.nunique()), "march_versions": len(march),
        "cross_month_versions": len(versions), "additional_versions": len(versions) - len(march),
        "last_march_version_superseded": int(march_latest.OldVersion.eq("true").sum()),
        "latest_status": latest.status.value_counts().to_dict(),
        "instances_without_all_version_numbers": int((by_id.version.max() != by_id.size()).sum()),
        "publication_order_reversals": int(anomalies.sum()),
    }


def _cutoffs():
    # A fixed development convention, independent of auction and market-gate assumptions.
    return pd.DataFrame({"utc_start": CLOCK, "as_of_utc": CLOCK.floor("D") - pd.Timedelta(days=1)})


def _final(segments):
    return segments.loc[segments.OldVersion.eq("false") & segments.status.eq("Active")
                        & segments.segment_start_utc.lt(END) & segments.segment_end_utc.gt(START)].copy()


def unit_limits(clock, visible, installed):
    """Apply the most restrictive overlapping MW limit once per unit-quarter."""
    caps = outage_unit_caps(clock, visible)
    if (caps.empty or not caps.asset_code.isin(installed.index).all()
            or not np.isfinite(caps.available_capacity_mw).all() or caps.available_capacity_mw.lt(0.).any()
            or caps.available_capacity_mw.gt(caps.asset_code.map(installed) + 1e-6).any()):
        raise ValueError("Unlinked unit, impossible MW cap or empty active evidence")
    limits = caps.pivot(index="utc_start", columns="asset_code", values="available_capacity_mw")
    limits = limits.reindex(index=clock.utc_start, columns=installed.index)
    return limits, limits.fillna(installed).sum(axis=1)


def _coverage(assets, limits):
    rows = assets.loc[limits.notna().any()]
    candidate = rows[rows.candidate_bus.notna()]
    return {"units": len(rows), "installed_mw": float(rows.installed_mw.sum()), "sites": int(rows.site_id.nunique()),
            "geographic_candidates": len(candidate), "candidate_mw": float(candidate.installed_mw.sum()),
            "unit_quarters_with_notice": int(limits.notna().sum().sum()),
            "unit_quarters_at_zero": int(limits.eq(0.).sum().sum()),
            "unit_quarters_below_nameplate": int(limits.lt(assets.installed_mw, axis=1).sum().sum())}


def _verify_visibility(clock, combined, selected):
    # Independent check on version order. Latest by publication must agree at the seven actual cutoffs.
    for cutoff, delivery in clock.groupby("as_of_utc").utc_start:
        seen = combined[combined.published_at_utc.le(cutoff)].sort_values(["published_at_utc", "version"])
        current = seen.drop_duplicates("instance_code", keep="last")
        applicable = current[current.status.eq("Active") & current.outage_start_utc.lt(delivery.max() + QUARTER)
                             & current.outage_end_utc.gt(delivery.min())]
        saved = selected[selected.as_of_utc.eq(cutoff)]
        if (set(zip(applicable.instance_code, applicable.version)) != set(zip(saved.instance_code, saved.version))
                or saved.published_at_utc.gt(cutoff).any() or saved.status.ne("Active").any()):
            raise ValueError("Snapshot differs by publication order or has incomplete segments")


def prepare(raw, links, output):
    assets, asset_sha = _assets(links)
    march, combined, sources = _archive(raw)
    chronology = _versions(march, combined)
    clock = _cutoffs()
    before = _notice_snapshots(clock, march)
    prior = _notice_snapshots(clock, combined)
    _verify_visibility(clock, combined, prior)
    final = _final(combined)
    # The final comparison deliberately permits later records. Give it a distinct visibility clock.
    post_clock = clock.assign(as_of_utc=combined.published_at_utc.max())
    missing = set(combined.asset_code) - set(assets.index)
    if set(combined.loc[combined.OldVersion.eq("false") & combined.status.eq("Active"), "asset_code"]) & missing:
        raise ValueError("Unresolved current active nuclear asset")
    daily = []
    for cutoff in clock.as_of_utc.unique():
        original, revised = (d.loc[d.as_of_utc.eq(cutoff)] for d in (before, prior))
        displaced = original[~original.instance_code.isin(revised.instance_code)]
        daily.append({"cutoff_utc": cutoff.isoformat(), "month_only": len(original), "reconciled": len(revised),
                      "displaced_instances": int(displaced.instance_code.nunique()),
                      "displaced_units": int(displaced.asset_code.nunique())})
    result = {
        "schema_version": 1, "dataset": ARCHIVE_ITEM, "usage": "historical_development_only",
        "forecast_eligible": False, "original_history_verified": False, "area": "FR", "eic": EIC["FR"],
        "area_type": "BZN/CTA", "production_type": "Nuclear", "asset_type": "GENERATION", "unit": "MW",
        "native_resolution": "notice_segments", "terms": "ENTSO-E Transparency Platform file library, review reuse by product",
        "sources": sources, "source_digest": digest(sources), "assignment_sha256": asset_sha,
        "asset_count": len(assets), "installed_mw": float(assets.installed_mw.sum()),
        "operator_confirmed_buses": 0, "registered_sites": int(assets.site_id.nunique()),
        "unmatched_historical_unit_codes": len(missing), "versions": chronology, "daily": daily, "cases": {},
    }
    scenarios = {}
    for key, times, intervals in (
        ("march_only", clock, before), ("cross_month", clock, prior),
        ("final_retrospective", post_clock, final.assign(as_of_utc=combined.published_at_utc.max())),
    ):
        caps, aggregate = unit_limits(times, intervals, assets.installed_mw)
        scenarios[key] = aggregate
        file = output / (key + "-units.csv")
        caps.to_csv(file, index_label="utc_start")
        rows = output / (key + "-notices.csv")
        intervals.sort_values(["as_of_utc", *NOTICE]).to_csv(rows, index=False)
        result["cases"][key] = {
            **_coverage(assets, caps), "units_sha256": _sha256(file), "notices_sha256": _sha256(rows),
            "mean_limit_mw": float(aggregate.mean()), "min_limit_mw": float(aggregate.min()),
            "max_limit_mw": float(aggregate.max()),
        }
    totals = pd.DataFrame(scenarios)
    totals.to_csv(output / "limits.csv", index_label="utc_start")
    result["limits_sha256"] = _sha256(output / "limits.csv")
    change = totals.cross_month - totals.march_only
    result.update(changed_quarters=int(change.abs().gt(1e-6).sum()), mean_limit_correction_mw=float(change.mean()),
                  maximum_abs_limit_correction_mw=float(change.abs().max()))
    save(output / "inputs.json", result)
    return totals, result
