"""Audit historical outage revisions without reading any day-ahead price series."""

import argparse
import json
from pathlib import Path, PureWindowsPath

import pandas as pd

from euroenergy.development_evidence import check_snapshots, development_clock
from euroenergy.entsoe_outages import (
    ARCHIVE_ITEM, FEATURES, FIELDS, NOTICE, QUARTER, _notice_snapshots, _outage_features, _read_month,
)
from euroenergy.french_independent import save
from euroenergy.french_nuclear import MONTHS, VERSION_INFO, _archive, _cutoffs
from euroenergy.outage_revision_evidence import check_profile, read_batches
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256


REFERENCE = Path("docs/benchmarks/march-2026-french-nuclear.json")
KEY = ["as_of_utc", *NOTICE, "asset_code", "segment_start_utc", "segment_end_utc", "available_capacity_mw"]


def _snapshots(clock, table):
    return _notice_snapshots(clock, table.drop_duplicates(list(FIELDS.values())))


def _missing(versions):
    return sorted(set(range(1, max(versions) + 1)) - set(versions))


def _version_table(rows):
    distinct = rows[VERSION_INFO].drop_duplicates().sort_values(NOTICE)
    if (distinct.duplicated(NOTICE).any() or distinct.groupby("instance_code").asset_code.nunique().ne(1).any()
            or not distinct.OldVersion.isin(["true", "false"]).all()
            or (distinct.OldVersion.eq("false") &
                distinct.version.ne(distinct.groupby("instance_code").version.transform("max"))).any()):
        raise ValueError("Conflicting monthly versions, identifiers or final flags")
    return distinct


def incomplete(versions):
    return {code for code, rows in versions.groupby("instance_code")
            if _missing(rows.version) or rows.OldVersion.iloc[-1] == "true"}


def reconcile(segments, selected, targets, documents, clock):
    """Retain the monthly publication field. API-only revisions have creation times only."""
    first, end = clock.utc_start.min(), clock.utc_start.max() + QUARTER
    versions = _version_table(segments)
    matched, additional, checks = 0, [], {}
    for code in sorted(targets):
        current = versions[versions.instance_code.eq(code)]
        asset = current.asset_code.iloc[0]
        known = set(map(int, current.version))
        incoming = {v: row for (k, v), row in documents.items() if k == code}
        if (not incoming or any(d["asset_code"] != asset for d in incoming.values())
                or _missing(known | set(incoming))
                or (max(incoming) > max(known)) != (current.OldVersion.iloc[-1] == "true")):
            raise ValueError("Unresolved outage numbering, obsolete latest flag or asset")
        common = set(incoming) & known
        extra = set(incoming) - known
        count = 0
        subset = segments[segments.instance_code.eq(code)]
        for revision in common:
            count += check_profile(subset[subset.version.eq(revision)], incoming[revision])
        for revision in sorted(extra):
            row = incoming[revision]
            if row["outage_start_utc"] < end and row["outage_end_utc"] > first:
                raise ValueError("Extra API revision overlaps delivery and needs a full interval reconstruction")
            additional.append(row)
        matched += len(common)
        checks[code] = {"asset": str(asset), "monthly_versions": len(current), "matched": len(common),
                        "matched_segments": count, "missing_numbers": _missing(known),
                        "highest_monthly_superseded": bool(current.OldVersion.iloc[-1] == "true"),
                        "added_by_api": sorted(extra), "highest_combined": max(known | set(incoming)),
                        "applied_monthly_segments": int(selected.instance_code.eq(code).sum())}
    return additional, {
        "targeted_notices": len(checks), "matched_versions": matched, "additional_versions": len(additional),
        "monthly_segments_checked": sum(r["matched_segments"] for r in checks.values()),
        "numbers_still_missing_in_targeted_sequences": 0, "details": checks,
    }


def creation_sensitivity(monthly, additional):
    """Only displace stale versions. Newly found deliveries must already be outside the study window."""
    result = monthly.copy()
    for doc in additional:
        # A80 has second precision. Wait for the whole second to elapse at a cutoff.
        mask = (result.instance_code.eq(doc["instance_code"]) & result.version.lt(doc["version"])
                & result.as_of_utc.ge(doc["created_utc"] + pd.Timedelta(seconds=1)))
        result = result.loc[~mask]
    return result.reset_index(drop=True)


def displaced(before, after):
    """Verify that remaining records are identical and that no active segment was added."""
    diff = before.merge(after[KEY], how="outer", on=KEY, indicator=True, validate="one_to_one")
    if diff._merge.eq("right_only").any():
        raise ValueError("Expected only the removal of superseded active segments")
    return diff.loc[diff._merge.eq("left_only")].drop(columns="_merge")


def _feature_summary(clock, snapshots, base, output, label):
    values = _outage_features(clock, snapshots)
    columns = list(FEATURES)
    delta = base[columns] - values[columns]
    if (not values[["utc_start", "as_of_utc"]].equals(clock[["utc_start", "as_of_utc"]])
            or delta.lt(0).any().any() or values[columns].lt(0).any().any()
            or values[columns[0]].lt(values[columns[1]]).any()):
        raise ValueError("Changed development clock or inconsistent unit totals")
    export = output / (label + ".csv")
    values.assign(usage="development_diagnostic", forecast_eligible=False).to_csv(export, index=False)
    return {
        "segments": len(snapshots), "units": int(snapshots.asset_code.nunique()),
        "notices": int(snapshots.instance_code.nunique()), "features_sha256": _sha256(export),
        "changed_quarters": int(delta.ne(0).any(axis=1).sum()),
        "changed_delivery_days": int(clock[delta.ne(0).any(axis=1)].as_of_utc.nunique()),
        "unit_quarters_with_notice": int(values[columns[0]].sum()),
        "unit_quarters_at_zero": int(values[columns[1]].sum()),
        "largest_unit_count_decrease": int(delta[columns[0]].max()),
        "largest_zero_count_decrease": int(delta[columns[1]].max()),
    }


def germany(raw, development, documents, files, output):
    clock = development_clock()
    if (len(clock) != 9788 or clock.utc_start.max() + QUARTER != pd.Timestamp("2026-04-12T22:00Z")
            or clock.as_of_utc.nunique() != 102):
        raise ValueError("Use the development window only")
    parts = []
    for month in MONTHS:
        path = raw / "generation-outages" / f"{month:%Y_%m}_{ARCHIVE_ITEM}.zip"
        table = _read_month(path, path.read_bytes(), "DE-LU", include_flags=True)
        if _sha256(path) != files[path.name]["sha256"] or not table.pop("area_type").eq("BZN").all():
            raise ValueError("Different monthly source or DE-LU geography")
        parts.append(table)
    proof = json.loads((development / "development_metrics.json").read_bytes())["generation_outages"]
    original = {PureWindowsPath(row["path"]).name: row["sha256"] for row in proof["inputs"]}
    if original != {p.source_file.iloc[0]: files[p.source_file.iloc[0]]["sha256"] for p in parts[:-1]}:
        raise ValueError("Different five-file development history")
    prior = _snapshots(clock, pd.concat(parts[:-1], ignore_index=True))
    saved = development / "generation_outage_snapshots.csv"
    check_snapshots(pd.read_csv(saved, dtype={"instance_code": "string"}), prior.drop(columns="OldVersion"))
    full = pd.concat(parts, ignore_index=True)
    six = _snapshots(clock, full)
    removed = displaced(prior, six)
    versions = _version_table(full)
    applied = set(prior.instance_code) | set(six.instance_code)
    unresolved = incomplete(versions[versions.instance_code.isin(applied)])
    targets = unresolved | set(removed.instance_code)
    extra, history = reconcile(full, six, targets, documents, clock)
    sensitivity = creation_sensitivity(six, extra)
    skipped = displaced(six, sensitivity)
    baseline = _outage_features(clock, prior)
    report = {
        "usage": "development_diagnostic", "forecast_eligible": False, "quarters": len(clock),
        "start_utc": clock.utc_start.min().isoformat(),
        "end_exclusive_utc": (clock.utc_start.max()+QUARTER).isoformat(),
        "daily_cutoffs": int(clock.as_of_utc.nunique()), "original_snapshots_sha256": _sha256(saved),
        "numbering_or_latest_flag_issues_in_applied_histories": len(unresolved),
        "monthly_notices_in_six_files": int(versions.instance_code.nunique()),
        "other_untested_incomplete_notices": len(incomplete(versions) - targets),
        "monthly_displacements": removed.instance_code.value_counts().to_dict(),
        "creation_sensitivity_displacements": skipped.instance_code.value_counts().to_dict(),
        "revision_evidence": history, "cases": {},
    }
    for name, selected in (("original", prior), ("six_months", six), ("creation_time_sensitivity", sensitivity)):
        if selected.published_at_utc.gt(selected.as_of_utc).any():
            raise ValueError("Late notice in monthly selection")
        report["cases"][name] = _feature_summary(clock, selected, baseline, output, name)
    six[KEY + ["published_at_utc", "source_file"]].sort_values(KEY).to_csv(output / "six-month-snapshots.csv", index=False)
    report["six_month_snapshots_sha256"] = _sha256(output / "six-month-snapshots.csv")
    return report


def run(data, archive, development, output):
    if output.exists():
        raise ValueError("Choose a fresh diagnostic directory")
    raw = data / "raw/entsoe"
    docs, receipts, totals = read_batches(archive)
    _, matched, files = _archive(raw)
    proof = json.loads(REFERENCE.read_bytes())["inputs"]
    if files != proof["sources"] or digest(files) != proof["source_digest"]:
        raise ValueError("Changed outage files")
    clock = _cutoffs()
    prior = _snapshots(clock, matched)
    targets = incomplete(_version_table(matched))
    extra, french = reconcile(matched, prior, targets, docs, clock)
    if (len(prior) != sum(day["reconciled"] for day in proof["daily"])
            or not displaced(prior, creation_sensitivity(prior, extra)).empty):
        raise ValueError("Additional A80 records change the March French replay")
    french["changed_march_segments"] = 0
    output.mkdir(parents=True, exist_ok=False)
    de = germany(raw, development, docs, files, output)
    covered = set(french["details"]) | set(de["revision_evidence"]["details"])
    if (covered != {code for code, _ in docs} or totals["distinct_versions"] != sum(
            batch["matched_versions"] + batch["additional_versions"] for batch in (french, de["revision_evidence"]))):
        raise ValueError("Incomplete A80 scope")
    report = {
        "schema_version": 1, "forecast_eligible": False, "original_availability_verified": False,
        "monthly_source_digest": digest(files), "monthly_files": list(files), "archive": totals,
        "usage": "historical_development_only", "terms": "Check ENTSO-E reuse rights by product.",
        "french_nuclear": french, "de_lu": de,
    }
    save(output / "receipts.json", receipts)
    save(output / "audit.json", report)
    print(totals["distinct_versions"], "A80 versions", de["cases"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--development", type=Path, default=Path("outputs/pilot/de-lu-walk-forward"))
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
