"""Audit the registered component calendar and local-day spillover without requesting any data."""

import argparse
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.routing_inventory import verified
from euroenergy.validation_archive import write
from scripts.formation_reproduction import NORWAY, nomination
from scripts.register_validation import design, registered, stamp
from scripts.verify_foundation import require


WINDOWS = "98d0c671f35048703fb7f8afb09fd46fc0699ad0541db7b08f124a42346f2919"
CONTROL = "ec05fbdf2ceaf9f09e7d0fde66243a0cd1a7f09bedb8d700dd938cca2681c122"
DAY = timedelta(days=1)
STEP = timedelta(minutes=15)
UTC = timezone.utc
SWEDEN = ("SE1", "SE2", "SE3", "SE4")


def iso(t):
    return t.astimezone(UTC).isoformat().replace("+00:00", "Z")


def cells(a, b):
    require(a.tzinfo is not None and b.tzinfo is not None and a <= b and (b-a) % STEP == timedelta(0),
            "Invalid quarter boundaries")
    return (b-a)//STEP


def overlap(a, b, bounds):
    start, stop = bounds
    return cells(max(a, start), min(b, stop)) if a < stop and start < b else 0


def local_day_slices(start, stop, timezone_name, protected):
    """Report exact half-open intersections. No adjacent data is read, even for boundary days."""
    require(start.tzinfo == UTC and stop.tzinfo == UTC and cells(start, stop) == 672,
            "Expected one UTC week")
    require(not any(overlap(start, stop, bounds) for bounds in protected.values()),
            "Reserved data in calibration")
    zone = ZoneInfo(timezone_name)
    day = start.astimezone(zone).date()
    result = []
    while True:
        a = datetime.combine(day, time(), zone).astimezone(UTC)
        if a >= stop:
            break
        b = datetime.combine(day+DAY, time(), zone).astimezone(UTC)
        left, right = max(a, start), min(b, stop)
        hits = {key: n for key, bounds in protected.items() if (n := overlap(a, b, bounds))}
        result.append(dict(local_delivery_date=day.isoformat(), source_day_quarters=cells(a, b),
                           use_start_utc=iso(left), use_end_exclusive_utc=iso(right),
                           calibration_quarters=cells(left, right),
                           exclude_before=cells(a, left), exclude_after=cells(right, b),
                           reserved_quarters_in_whole_day=hits))
        day += DAY
    require(result and sum(r["calibration_quarters"] for r in result) == 672, "Calibration not complete")
    return result


def component_calendar(spec):
    registered_bounds = registered(spec)
    protected = dict(registered_bounds, sealed=tuple(map(stamp, spec["sealed_everywhere_utc"])))
    labels = {w["start_utc"]: w for w in spec["weeks"]}
    weeks = {}
    reserved = {"components": 0, "integrated": 0}
    for key, (start, stop) in sorted(registered_bounds.items()):
        if labels[key]["panel"] != "components":
            continue
        first = start-7*DAY
        slices = local_day_slices(first, start, "Europe/Oslo", protected)
        require(slices == local_day_slices(first, start, "Europe/Stockholm", protected),
                "Different local days for Norwegian and Swedish input series")
        for day in slices:
            for affected, count in day["reserved_quarters_in_whole_day"].items():
                require(affected != "sealed", "Calendar touches the sealed dates")
                reserved[labels[affected]["panel"]] += count
        weeks[key] = dict(season=labels[key]["season"], start_utc=iso(start), end_exclusive_utc=iso(stop),
                          evidence_deadline_utc=iso(stop+30*DAY+timedelta(hours=12)),
                          prior_start_utc=iso(first), prior_end_exclusive_utc=iso(start),
                          nordic_calibration_slices=slices)
    n = 672*len(weeks)
    require(n == spec["coverage"]["paired_quarters_per_panel"], "Incomplete component weeks")
    return dict(weeks=weeks, scheduled_quarters=n, reserved_overlap_exact_prior=0,
                reserved_in_whole_day_requests_per_zone=reserved,
                prior_price_cells=dict(inherited_swedish=n*len(SWEDEN), additional_norwegian=n*len(NORWAY)),
                prospective_scores=0)


def scope():
    control = verified(Path("data/independent-replay-2026.json"), CONTROL)
    targets = design()["coverage"]
    require(control["model"]["swedish_hydro"] and not control["model"]["norwegian_reservoir_price_proxy"],
            "Unexpected historic hydro settings")
    zones = control["observed_zones"]
    pairs, trade = control["internal_spreads"], control["commercial_corridors"]
    require(len(set(zones)) == len(zones) == targets["price_zones"] and set(NORWAY+SWEDEN) <= set(zones)
            and len({tuple(p) for p in pairs}) == len(pairs) == targets["domestic_spreads"]
            and len({tuple(p) for p in trade}) == len(trade) == targets["free_commercial_corridors"],
            "Unmatched historical geography")
    return dict(price_eic={z: BIDDING_ZONE_EIC[z] for z in zones}, domestic_spreads=pairs,
                commercial_corridors=trade, calibration_by_model={"national": [], "joint": list(SWEDEN),
                "candidate": list(SWEDEN+NORWAY)}, reference_sha256=CONTROL)


def check_prior_intervals(week, role, intervals):
    """Check declared metadata ahead of any access. This cannot certify the provider or grant access."""
    spec = design()
    calendar = component_calendar(spec)
    groups = scope()["calibration_by_model"]
    require(week in calendar["weeks"] and role in ("joint", "candidate"), "Not a component hydro input")
    planned = calendar["weeks"][week]
    allowed = groups[role]
    left, right = stamp(planned["prior_start_utc"]), stamp(planned["prior_end_exclusive_utc"])
    seen = {z: set() for z in allowed}
    fields = {"zone", "eic", "start_utc", "end_exclusive_utc", "native_minutes", "unit", "sequence",
              "document_type", "contract"}
    for row in intervals:
        require(set(row) == fields, "Expected interval metadata only")
        zone = row["zone"]
        require(zone in seen and row["eic"] == BIDDING_ZONE_EIC[zone] and row["unit"] == "EUR/MWh"
                and row["document_type"] == "A44" and row["contract"] == "A01"
                and row["sequence"] == "unnumbered" and row["native_minutes"] == 15,
                "Non-matching instrument, clock or zone")
        a, b = stamp(row["start_utc"]), stamp(row["end_exclusive_utc"])
        require(left <= a < b <= right and (a-left) % STEP == timedelta(0) and cells(a, b) > 0,
                "Declared interval crosses a prior boundary or is off the quarter hour")
        keys = {a+i*STEP for i in range(cells(a, b))}
        require(seen[zone].isdisjoint(keys), "Duplicate prior interval")
        seen[zone].update(keys)
    require(all(len(s) == 672 for s in seen.values()), "Missing prior coverage")
    return dict(cells=sum(map(len, seen.values())), metadata_only=True, access_authorized=False)


def analyze():
    spec = design()
    sources = verified(Path("data/validation/source-windows-v1.json"), WINDOWS)
    requirements = {s["key"]: s for s in sources["scopes"]}
    record = nomination()
    market = scope()
    calendar = component_calendar(spec)
    n = calendar["scheduled_quarters"]
    return dict(schema_version=1, use="no_access_calendar_audit", trial_eligible=False,
                registration_sha256=record["design_sha256"], source_windows_sha256=WINDOWS,
                lock_before_utc=spec["lock"]["before_utc"], candidate_configuration=record["ranking"]["configuration_sha256"],
                price_rule=requirements["price"]["eligibility"], prior_price_role_confirmed=False,
                assigned_panel="components", integrated_access=False, geography=market,
                planned_cells=dict(price=n*len(market["price_eic"]), spread=n*len(market["domestic_spreads"]),
                                   trade=n*len(market["commercial_corridors"])), **calendar)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = analyze()
    args.output.parent.mkdir(exist_ok=True, parents=True)
    write(args.output, result)
    print(result["reserved_in_whole_day_requests_per_zone"])
