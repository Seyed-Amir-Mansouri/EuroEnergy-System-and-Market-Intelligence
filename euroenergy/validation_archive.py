"""Receipt-only ENTSO-E commissioning archive. Never score or expose the observed values."""

import argparse
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.entsoe_schedule import API_URL
from euroenergy.prospective_prices import _download
from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256


PLAN_HASH = "923c8744a1fb72f74f35866c44777eae2a6ad082ea1ec7220064648a5a99cfd3"
ARCHIVE = Path("data/raw/prospective/validation-v1")
UTC = timezone.utc


def plan():
    root = Path("data/validation")
    p = verified(root/"capture-v1.json", PLAN_HASH)
    verified(root/"design-v1.json", p["registration_sha256"])
    if p["endpoint"] != API_URL or any(BIDDING_ZONE_EIC[k] != z["eic"] for k, z in p["zones"].items()):
        raise ValueError("Changed source identity")
    return p


def now():
    return datetime.now(UTC)


def day_bounds(delivery, zone):
    clock = ZoneInfo(zone)
    return tuple(datetime.combine(d, datetime.min.time(), clock).astimezone(UTC)
                 for d in (delivery, delivery+timedelta(days=1)))


def schedule(p, day, slot):
    trial, regular = p["commissioning"], p["operating_plan"]
    if day.isoformat() == trial["date_utc"]:
        rule = trial
        deliveries = list(map(date.fromisoformat, trial["local_delivery_dates"]))
    elif regular["start"] <= day.isoformat() <= regular["through"]:
        rule = regular
        deliveries = [day+timedelta(days=1)]
    else:
        raise ValueError("Outside registered observation dates")
    if slot not in rule["slots_utc"]:
        raise ValueError("Unknown observation slot")
    start = datetime.fromisoformat(f"{day}T{slot}:00+00:00")
    queries = {}
    for delivery in deliveries:
        for area, z in p["zones"].items():
            first, end = day_bounds(delivery, z["clock"])
            for kind in p["products"]:
                if kind == "A44" and slot == "09:00":
                    continue
                params = dict(documentType=kind, periodStart=first.strftime("%Y%m%d%H%M"),
                              periodEnd=end.strftime("%Y%m%d%H%M"))
                if kind == "A44":
                    params.update(in_Domain=z["eic"], out_Domain=z["eic"])
                else:
                    params.update(outBiddingZone_Domain=z["eic"], processType="A01")
                queries[f"{delivery}_{area}_{kind}"] = params
    return start, start+timedelta(minutes=rule["slot_minutes"]), queries


def folder(root, start):
    return root/start.strftime("%Y%m%dT%H%MZ")


def write(path, data):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(data, out, sort_keys=True, indent=2, allow_nan=False)
        out.write("\n")


def capture(root, slot):
    p = plan()
    stamp = now()
    start, stop, queries = schedule(p, stamp.date(), slot)
    if not start <= stamp < stop:
        raise ValueError("Outside the registered UTC slot")
    dest = folder(root, start)
    dest.mkdir(parents=True, exist_ok=False)
    write(dest/"schedule.json", dict(plan_sha256=PLAN_HASH, started_utc=stamp.isoformat(), requests=queries))
    receipts = {}
    for key, params in queries.items():
        path = dest/key
        path.mkdir()
        if now() >= stop:
            row = dict(issue="missed slot", parameters=params, source=API_URL)
        else:
            row = _download("entsoe", params, path)
        write(path/"receipt.json", row)
        receipts[key] = _sha256(path/"receipt.json")
        print(key, row.get("issue", row.get("status")), flush=True)
    write(dest/"close.json", dict(receipts=receipts, schedule_sha256=_sha256(dest/"schedule.json"),
                                  finished_utc=now().isoformat()))
    print("Capture receipt", _sha256(dest/"close.json"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--slot", required=True, help="Pre-registered UTC HH:MM")
    args = parser.parse_args()
    capture(args.archive, args.slot)
