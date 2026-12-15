"""Audit the G02 market-input clocks and frozen adapters offline. No acquisition or trial scoring."""

import argparse
import csv
from datetime import datetime, time, timedelta
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from euroenergy.planning_window_audit import ORIGINAL
from euroenergy.routing_inventory import verified
from euroenergy.sources import GB_DEMAND_2026_ID, GB_DEMAND_URL, GB_GENERATION_URL, replay_downloads
from euroenergy.terna import _months
from euroenergy.validation_archive import plan, write
from scripts.formation_calendar import DAY, UTC, WINDOWS, cells, component_calendar, iso, overlap
from scripts.formation_inputs import BASE
from scripts.formation_sources import historical_summary
from scripts.register_validation import design, registered, stamp
from scripts.verify_foundation import BENCH, require


GB_AUDIT = "5cd3a0c289a65fd4feef4632ab8fefa8c24d6bcb284af7f496bfe74267e3f866"
GB_SOURCE = "https://www.neso.energy/data-portal/historic-demand-data"
LONDON, ROME = ZoneInfo("Europe/London"), ZoneInfo("Europe/Rome")
LAG_DAYS = 21  # Published historic series lag. No promise of a specific receipt time.


def development(week, spec, baseline):
    start, stop, _, _, _, _ = historical_summary(week, spec, baseline)
    folder = BASE/ORIGINAL[week][0]/week
    comparison = verified(folder/"comparison.json", baseline["windows"][week]["comparison_sha256"])
    hashes = {k: comparison["results"][k]["sha256"] for k in ("joint", "national-eur")}

    def checked(case, file):
        raw = (folder/case/file).read_bytes()
        require(sha256(raw).hexdigest() == hashes[case][file], "Unverified development input")
        return raw.decode("utf-8-sig")

    for case in hashes:
        gb, = [r for r in csv.DictReader(StringIO(checked(case, "coverage.csv"))) if r["country"] == "GB"]
        require(gb["market_status"] == "modelled" and float(gb["native_load_minutes"]) == 30
                and gb["demand_and_generation_source"] == "NESO demand and Elexon FUELHH generation"
                and float(gb["load_observed_intervals"]) == 672 and float(gb["load_interpolated_intervals"]) == 0,
                "Unexpected Great Britain control inputs")
        require(hashes[case]["base_sources.json"] == hashes["joint"]["base_sources.json"],
                "Different source lineage between controls")
        items = json.loads(checked(case, "base_sources.json"))["sources"]
        data = {r["url"]: r for r in items if r["geography"] == "GB"}
        require(set(data) == {GB_DEMAND_URL, GB_GENERATION_URL} and
                GB_DEMAND_2026_ID in data[GB_DEMAND_URL]["parameters"]["sql"]
                and all(r["status"] == "available" and not r["missing_native_starts"] and r["native_minutes"] == 30
                        for r in data.values()), "Incomplete historical sources")
    summary = json.loads(checked("joint", "summary.json"))
    regions = [summary["zonal_reconstruction"], *summary["additional_zonal_reconstructions"]]
    require({r["registry"]["country"] for r in regions} == {"DK", "IT", "NO", "SE"}
            and all(stamp(r["registry"]["valid_from_utc"]) == start and stamp(r["registry"]["valid_to_utc"]) == stop
                    for r in regions), "Unverified historical zone registry")
    italy, = [r for r in regions if r["registry"]["country"] == "IT"]
    require(not italy["absolute_load"] and len(italy["registry"]["zones"]) == 7, "Different Italian demand basis")
    return dict(shared_gb_sources_sha256=hashes["joint"]["base_sources.json"],
                registry_valid_utc=[iso(start), iso(stop)],
                terna_total_load_months=sorted(italy["terna"]["TotalLoad"]["monthly_sources"]))


def calendar_week(start, stop, deadline, integrated):
    require(stop-start == 7*DAY and start.tzinfo == stop.tzinfo == UTC, "One UTC week required")
    # Look only at the declared request list. The legacy adapter does not invoke a transport here.
    historical = replay_downloads(Path("data"), iso(start-7*DAY), iso(stop))
    require(not any(item.url in {GB_DEMAND_URL, GB_GENERATION_URL} for item in historical),
            "Recheck the GB adapter before drawing a conclusion")
    clock = pd.date_range(start, stop, inclusive="left", freq="15min")
    try:
        _months(clock)
    except ValueError as exc:
        require(str(exc) == "Study falls outside the available 2026 Terna delivery months",
                "Unexpected Terna validation failure")
    else:
        raise ValueError("Recheck Terna support")
    first = start.astimezone(LONDON).date()
    last = (stop-timedelta(minutes=30)).astimezone(LONDON).date()
    lag_date = last+LAG_DAYS*DAY
    # Hypothetical one-day buffer, never a new collection rule.
    example = datetime.combine(lag_date+DAY, time(12), UTC)
    month = start.astimezone(ROME).date().replace(day=1)
    next_month = (month+32*DAY).replace(day=1)
    left, right = [datetime.combine(d, time(), ROME).astimezone(UTC) for d in (month, next_month)]
    require(left <= start < stop <= right, "Unexpected multi-month component week")
    hits = {key: n for key, bounds in integrated.items() if (n := overlap(left, right, bounds))}
    return dict(gb_first_settlement_date=first.isoformat(), gb_last_settlement_date=last.isoformat(),
                gb_native_half_hours=cells(start, stop)//2,
                last_settlement_date_plus_21=lag_date.isoformat(), illustrative_d22_noon_utc=iso(example),
                days_from_example_to_evidence_deadline=(deadline-example).days,
                terna_month=month.isoformat()[:7], reserved_integrated_quarters_in_full_month=hits)


def analyze():
    spec = design()
    windows = verified(Path("data/validation/source-windows-v1.json"), WINDOWS)
    market, = [x for x in windows["scopes"] if x["key"] == "market_inputs"]
    require(market["checkpoints_utc"] == "D+1 and D+7 12:00", "Recheck GB source lag")
    baseline = verified(BENCH/"validation-baseline-v1.json", spec["baseline_sha256"])
    past = {w: development(w, spec, baseline) for w in ORIGINAL}
    comparison = verified(BENCH/"gb-late-november-demand-2026.json", GB_AUDIT)
    require(comparison["substitutions"] == 0, "Unexpected GB substitution")
    registered_weeks = registered(spec)
    integrated = {row["start_utc"]: registered_weeks[row["start_utc"]] for row in spec["weeks"]
                  if row["panel"] == "integrated"}
    weeks = {key: calendar_week(*registered_weeks[key], stamp(row["evidence_deadline_utc"]), integrated)
             for key, row in component_calendar(spec)["weeks"].items()}
    require(len({w["terna_month"] for w in weeks.values()}) == len(weeks),
            "Repeated component month requires deduplication")
    return dict(schema_version=1, mode="historical_metadata_and_calendar_only", trial_access=False,
                replacement_approved=False, d22_checkpoint_registered=False, source_windows_sha256=WINDOWS,
                design_sha256=plan()["registration_sha256"], development=past, weeks=weeks,
                british_controls=dict(source=GB_SOURCE, resource_2026=GB_DEMAND_2026_ID, lag_days=LAG_DAYS,
                    registered_checkpoints_utc=market["checkpoints_utc"], legacy_gb_downloads_2027=0,
                    component_demand_half_hours=sum(w["gb_native_half_hours"] for w in weeks.values()),
                    november_evidence_sha256=GB_AUDIT, observed_overlap=comparison["observed_neso_half_hours"],
                    indo_vs_nd_mae_mw=comparison["mae_mw"]),
                italian_joint=dict(legacy_months_2027=0, full_month_integrated_quarters_per_zone=sum(
                    sum(w["reserved_integrated_quarters_in_full_month"].values()) for w in weeks.values())))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = analyze()
    args.output.parent.mkdir(exist_ok=True, parents=True)
    write(args.output, result)
    print(result["british_controls"], result["italian_joint"])
