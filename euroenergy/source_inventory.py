"""Rebuild the cross-source inventory offline from the frozen local European archives."""

import argparse
import json
from pathlib import Path

from euroenergy import entsoe_evidence
from euroenergy.development_evidence import development_clock, outages, weather
from euroenergy.planning_evidence import planning
from euroenergy.source_contract import VERSION, digest, summarize


def build(data, swedish, meters, development, weather_archive, case, hourly, output, *,
          france=None, france_independent=None, france_nuclear=None, nordic=None):
    if output.exists():
        raise FileExistsError(f"Use a new inventory output directory: {output}")
    raw = data / "raw"
    batches = entsoe_evidence.collect(data, swedish, meters)
    entsoe = [row for batch in batches.values() for row in batch]
    records = [dict(row, schema=VERSION) for row in entsoe]
    clock = development_clock()
    notices, outage_stats = outages(raw / "entsoe", development, clock)
    records.extend(notices)
    forecasts, objects, weather_stats = weather(raw / "gfs/noaa-1p00", weather_archive, clock)
    records.extend(forecasts)
    scenarios, inputs, planning_stats = planning(raw, case, hourly)
    records.extend(scenarios)
    extra = {}
    if france is not None:
        from euroenergy.french_observations import read

        _, regions, evidence = read(france)
        records.extend(regions)
        extra["french_regional"] = evidence
    if france_independent is not None:
        from euroenergy.french_inventory import collect, coverage

        regions, flows, info = collect(*france_independent)
        # Preserve the exact records from the repeated study and the original inventory prefix.
        extra["french_independent"] = dict(info, preceding_records_sha256=digest(records))
        records.extend(regions)
        records.extend(flows)
        entsoe.extend(coverage(row) for row in flows)
    if france_nuclear is not None:
        from euroenergy.french_inventory import nuclear_notices

        notices, info = nuclear_notices(raw / "entsoe", france_nuclear)
        extra["french_nuclear"] = dict(info, preceding_records_sha256=digest(records))
        records.extend(notices)
    if nordic is not None:
        from euroenergy.nordic_inventory import collect, documents

        observations, info = collect(data, nordic)
        extra["nordic_independent"] = dict(info, preceding_records_sha256=digest(records))
        entsoe.extend(documents(observations))
        records.extend(observations)
    inventory = entsoe_evidence.inventory(entsoe)
    report = {
        **summarize(records),
        **extra,
        "entsoe": {key: inventory[key] for key in ("documents", "unique_delivery_scopes", "canonical_records_sha256")},
        "development": {"start_utc": clock.utc_start.min().isoformat(),
                        "end_exclusive_utc": "2026-04-12T22:00:00+00:00", "quarters": len(clock),
                        "cutoffs": int(clock.as_of_utc.nunique()), "weather": weather_stats, "outages": outage_stats},
        "planning": planning_stats,
        "gfs_receipts_sha256": digest(objects), "planning_files_sha256": digest(inputs),
    }
    output.mkdir(parents=True, exist_ok=False)
    for name, value in (("records", records), ("gfs-receipts", objects), ("planning-files", inputs), ("inventory", report)):
        with (output / f"{name}.json").open("x", encoding="utf-8") as file:
            file.write(json.dumps(value, indent=2, allow_nan=False) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--france", type=Path, help="Include the archived 2026 French regional evidence")
    parser.add_argument("--nordic", type=Path, metavar="GEOGRAPHY",
                        help="Cross-check the August and October Nordic archives and dated grid assignments")
    parser.add_argument("--france-nuclear", type=Path, metavar="LINKS",
                        help="Verify March nuclear segments against the French W-EIC assignment directory")
    parser.add_argument("--france-independent", type=Path, nargs=4, metavar=("RTE", "CHECKS", "A11", "RETRY"),
                        help="Verify and include the independent French regional and border archives")
    for name in ("swedish", "meters", "development", "weather-archive", "case", "hourly", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    report = build(**vars(parser.parse_args()))
    print(report["records"], "evidence records", report["records_sha256"])
