"""Calculate dated, technology-specific outage restrictions for the prior and replay weeks."""

import argparse
from collections import Counter, defaultdict
from datetime import date
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.italian_generation import CLOCK as FULL
from euroenergy.nordic_archive import CLOCK
from euroenergy.routing_inventory import verified
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256
from euroenergy.zone_outage_audit import (
    DAY, ZONES, active, identify, index, integrate, read_notices, read_register, versions,
)
from euroenergy.zone_outage_revisions import HASHES, additional_months


PROOF = Path("docs/benchmarks/march-2026-zone-outage-revisions.json")
PIN = "7a18f94a887dd5b835d82654707fd8e4028caa6da6023bb139a21d953465ef79"
PRIOR = FULL[:672]


def eligible(rows, history, panels, clock):
    """Treat conflicting versions in a week conservatively, without using a later week for calibration."""
    tables = [index(area) for area in panels]
    status, blocks = defaultdict(set), defaultdict(list)
    for day in clock.normalize().unique():
        daily = active(rows, history, day, "previous_midnight")
        if daily.published_at_utc.gt(day-DAY).any():
            raise ValueError("Late notice for historical cutoff")
        for r in daily.itertuples():
            key = r.zone, r.AssetType, r.asset_code
            status[key].add(identify(r, tables))
            blocks[key].append((day, r))
    groups, counts = defaultdict(list), Counter()
    for (zone, kind, code), reasons in status.items():
        label = next(iter(reasons)) if len(reasons) == 1 else "mixed_evidence"
        if label == "matched":
            parent = tables[-1][kind, code][1]
            for day, r in blocks[zone, kind, code]:
                groups[day, zone, parent].append((r.segment_start_utc, r.segment_end_utc,
                                                  None if kind == "PRODUCTION" else code, r.available_capacity_mw))
        counts[label] += 1
    return groups, dict(sorted(counts.items()))


def by_technology(rows, history, panels, clock, *, reference=None):
    if not clock.equals(PRIOR) and not clock.equals(CLOCK):
        raise ValueError("Use one complete calibration or replay week")
    groups, counts = eligible(rows, history, panels, clock)
    all_mw = np.zeros((len(clock), len(ZONES), 3))
    usable = defaultdict(lambda: np.zeros(len(clock)))
    excluded = defaultdict(float)
    for (day, zone, parent), segments in sorted(groups.items()):
        plant = panels[-1][zone][parent]
        levels = integrate(day, plant, segments)
        start = clock.get_loc(day)
        all_mw[start:start+96, ZONES.index(zone)] += levels
        if date.fromisoformat(plant["effective_date"]) >= FULL[0].date():
            excluded[zone+"/"+parent] += float(levels[:, 0].sum()/4)
            continue
        usable[zone, plant["technology"]][start:start+96] += levels[:, 0]
    if reference and (digest(all_mw.tolist()) != reference["quarterly_sha256"] or counts != reference["by_evidence"]):
        raise ValueError("Technology profile differs from the verified zonal restriction audit")
    frame = pd.DataFrame(dict(sorted(usable.items())), index=clock)
    if (frame.empty or not np.isfinite(frame).all().all() or frame.min().min() < 0
            or not np.isclose(frame.to_numpy().sum()/4+sum(excluded.values()), all_mw[:, :, 0].sum()/4,
                              rtol=0, atol=1e-5)):
        raise ValueError("Disaggregated outage profiles do not reconcile")
    return frame, {"asset_keys": counts, "excluded_late_ratings_mwh": dict(sorted(excluded.items())),
                   "quarterly_sha256": digest(all_mw.tolist()),
                   "included_mwh": float(frame.to_numpy().sum()/4),
                   "restriction_mwh": {z+"/"+k: float(frame[z, k].sum()/4) for z, k in frame}}


def limits(production, restriction):
    """Restore contemporaneous unavailable MW before estimating a gross peak."""
    if (not production.index.equals(PRIOR) or not restriction.index.equals(FULL)
            or not np.isfinite(production).all() or not np.isfinite(restriction).all()
            or min(production.min(), restriction.min()) < 0 or production.max() <= 0):
        raise ValueError("Invalid dispatchable calibration or notice interval")
    baseline = 1.1*production.max()
    gross = (1.1*production + restriction.loc[PRIOR]).max()
    corrected = (gross-restriction.loc[CLOCK]).clip(lower=0.)
    return corrected, {"prior_peak_with_margin_mw": float(baseline), "gross_peak_mw": float(gross),
                       "increase_mwh": float((corrected-baseline).clip(lower=0).sum()/4),
                       "decrease_mwh": float((baseline-corrected).clip(lower=0).sum()/4),
                       "restricted_above_gross_quarters": int((restriction.loc[CLOCK] > gross).sum())}


def build(register, output):
    proof = verified(PROOF, PIN)
    panels = read_register(register)
    if proof["months"] != HASHES or digest(panels[-1]) != proof["register_sha256"]:
        raise ValueError("Unexpected register or monthly archive hashes")
    march = read_notices()
    history = versions(additional_months(march))
    if len(history) != proof["six_month_versions"]:
        raise ValueError("Changed notice history")
    reference = proof["cases"]["six_months"]
    prior, opening = by_technology(march, history, panels, PRIOR)
    study, closing = by_technology(march, history, panels, CLOCK, reference=reference)
    # A missing technology in a week means no matched restriction for that week.
    profiles = pd.concat([prior, study]).fillna(0.).sort_index(axis=1)
    profiles.columns = [z+"/"+k for z, k in profiles]
    report = {"schema_version": 1, "forecast_eligible": False, "proof_sha256": PIN, "calibration": opening,
              "study": closing, "quarters": len(FULL), "purpose": "historical_development_only"}
    output.mkdir(parents=True, exist_ok=False)
    profiles.to_csv(output/"restrictions.csv", index_label="utc_start")
    report["profiles_sha256"] = _sha256(output/"restrictions.csv")
    (output/"profiles.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    build(**vars(parser.parse_args()))
