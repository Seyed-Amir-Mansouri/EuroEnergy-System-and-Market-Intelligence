"""Verify independent runs and reconstruct French unit ceilings without the snapshot join."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.entsoe_schedule import EIC
from euroenergy.french_independent import save
from euroenergy.french_nuclear import METHODS, QUARTER, _archive, _assets, _cutoffs
from euroenergy.french_nuclear_replay import CASES, PROOF, REFERENCE, TABLES, audit, capacity, inputs, score, verified_archive
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_validation import _control, _panel
from euroenergy.source_contract import source, summarize
from euroenergy.sources import _sha256


def reconstruct(clock, segments, installed, *, final=False):
    """Select one visible version before testing overlap, then apply unit limits by array slicing."""
    caps = np.full((len(clock), len(installed)), np.nan)
    active, overrides = [], 0
    events = segments.sort_values(["version", "segment_start_utc"])
    for cutoff, block in clock.groupby("as_of_utc"):
        delivery = pd.DatetimeIndex(block.utc_start)
        start, stop = delivery.min(), delivery.max() + QUARTER
        if final:
            selected = events.loc[events.OldVersion.eq("false")]
        else:
            eligible = events.loc[events.published_at_utc.le(cutoff)]
            latest = eligible.groupby("instance_code").version.transform("max")
            selected = eligible.loc[eligible.version.eq(latest)]
        visible = selected.loc[selected.status.eq("Active") & selected.segment_start_utc.lt(stop)
                               & selected.segment_end_utc.gt(start)]
        for row in visible.itertuples(index=False):
            if row.asset_code not in installed or not 0 <= row.available_capacity_mw <= installed[row.asset_code]:
                raise ValueError("Unexpected unit or output above registered nameplate")
            pos = installed.index.get_loc(row.asset_code)
            indices = clock.utc_start.searchsorted([max(row.segment_start_utc, start), min(row.segment_end_utc, stop)])
            left, right = indices
            if left and clock.utc_start.iloc[left-1] + QUARTER > max(row.segment_start_utc, start):
                left -= 1
            old = caps[left:right, pos]
            overrides += int(np.isfinite(old).sum())
            caps[left:right, pos] = np.fmin(old, row.available_capacity_mw)
            active.append((cutoff, start, stop, row))
    applied = np.where(np.isnan(caps), installed.values[None, :], caps)
    return caps, applied.sum(axis=1), active, overrides


def notice_record(event, evidence):
    cutoff, start, stop, row = event
    return source(
        "outage_available_capacity", evidence["dataset"], "historical_reconstruction", ["FR"],
        evidence["sources"][row.source_file]["sha256"], evidence["terms"],
        native_minutes=None, cutoff_utc=cutoff.isoformat(), availability_basis="version_publication",
        version_published_utc=row.published_at_utc.isoformat(), available_at_utc=None,
        instance_code=row.instance_code, asset_code=row.asset_code, eic=[EIC["FR"]], revision=int(row.version),
        delivery_start_utc=max(row.segment_start_utc, start).isoformat(),
        delivery_end_exclusive_utc=min(row.segment_end_utc, stop).isoformat(),
        segment_start_utc=row.segment_start_utc.isoformat(), segment_end_utc=row.segment_end_utc.isoformat(),
        available_capacity_mw=float(row.available_capacity_mw), production_type=row.production_type,
        asset_type=evidence["asset_type"], area_type=evidence["area_type"],
        revision_archive_sha256=evidence["source_digest"], assignment_sha256=evidence["assignment_sha256"],
    )


def _read(folder):
    report = json.loads((folder / "summary.json").read_bytes())
    proof = report["inputs"]
    if (report["forecast_eligible"] is not False or proof["forecast_eligible"] is not False
            or set(report["cases"]) != set(CASES) or proof != json.loads((folder / "inputs.json").read_bytes())
            or proof["limits_sha256"] != _sha256(folder / "limits.csv")):
        raise ValueError("Unexpected nuclear replay scope")
    times = {}
    for key in METHODS:
        for field in ("units", "notices"):
            if _sha256(folder / f"{key}-{field}.csv") != proof["cases"][key][field + "_sha256"]:
                raise ValueError("Changed outage files")
    for case, data in report["cases"].items():
        times[case] = data.pop("seconds")
        if not np.isfinite(times[case]) or times[case] <= 0 or set(data["files"]) != set(TABLES):
            raise ValueError("Invalid execution time or incomplete market exports")
        for field, expected in data["files"].items():
            if _sha256(folder / case / (field + ".csv")) != expected:
                raise ValueError("Changed market files")
    return report, times


def _check(actual, expected):
    if isinstance(expected, dict):
        if set(actual) != set(expected):
            raise ValueError("Missing or unexpected nuclear metrics")
        for key in expected:
            _check(actual[key], expected[key])
    elif not np.isclose(actual, expected, rtol=0., atol=1e-6):
        raise ValueError("Recomputed nuclear scores disagree")


def run(first, second, data, reference, links, output):
    if first.samefile(second) or output.exists():
        raise ValueError("Use two distinct runs and a fresh verification folder")
    report, times = _read(first)
    repeated, other_times = _read(second)
    if (report != repeated or report["march_comparison_sha256"] != _sha256(reference / "comparison.json")
            or report["march_comparison_sha256"] != json.loads(PROOF.read_bytes())["march_comparison_sha256"]):
        raise ValueError("Different nuclear runs or European market")
    evidence = report["inputs"]
    assets, sha = _assets(links)
    march, combined, files = _archive(data / "raw/entsoe")
    if files != evidence["sources"] or sha != evidence["assignment_sha256"]:
        raise ValueError("Different unit or notice evidence")
    limits = pd.read_csv(first / "limits.csv", parse_dates=["utc_start"]).set_index("utc_start", verify_integrity=True)
    records, checks = [], {}
    for key in METHODS:
        caps, aggregate, active, overlaps = reconstruct(
            _cutoffs(), march if key == "march_only" else combined, assets.installed_mw,
            final=key == "final_retrospective",
        )
        stored = pd.read_csv(first / (key + "-units.csv"), parse_dates=["utc_start"]).set_index("utc_start")
        if (not limits.index.equals(CLOCK) or not stored.index.equals(CLOCK) or list(stored) != list(assets.index)
                or not np.allclose(stored.values, caps, rtol=0., atol=1e-6, equal_nan=True)
                or not np.allclose(limits[key], aggregate, rtol=0., atol=1e-6)):
            raise ValueError("Independent French unit reconstruction failed")
        checks[key] = {"unit_quarters_checked": caps.size, "overlapping_unit_quarters": overlaps}
        if key == "cross_month":
            records = [notice_record(event, evidence) for event in active]
    market = inputs(reference)
    archive = verified_archive(reference, data)
    observations = _panel(archive, reference, json.loads((reference / "comparison.json").read_bytes()))
    for case in CASES:
        tables = {}
        for name in TABLES:
            frame = pd.read_csv(first / case / (name + ".csv"), parse_dates=["utc_start"], float_precision="round_trip")
            tables[name] = frame if name == "balance" else frame.set_index("utc_start", verify_integrity=True)
        available = market[2] if case == "reference" else capacity(market[2], limits[case])
        if case == "reference":
            _check(_control(reference / "joint", tables), report["control_differences"])
        values = {**audit(tables, market, available), **score(tables, market[1], observations, available)}
        _check(values, {k: v for k, v in report["cases"][case].items() if k != "files"})
    report.update(verified_unit_arrays=checks, seconds=[times, other_times], identical_files_and_scores=True,
                  historical_notice_inventory=summarize(records))
    output.mkdir(parents=True, exist_ok=False)
    save(output / "notice-evidence.json", records)
    save(output / "verified.json", report)
    print("Verified", len(records), "eligible retrospective segments and four paired March market runs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    for key in ("first", "second", "links", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    run(**vars(parser.parse_args()))
