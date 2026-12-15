"""Independently compare two country reports with the original DE-LU to SE4 A09 and A11 documents."""

import argparse
from datetime import datetime
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree


DOMAINS = {"DE-LU": "10Y1001A1001A82H", "SE4": "10Y1001A1001A47J"}


def read_country(path, partner, start):
    raw = json.loads(path.read_bytes(), parse_float=Decimal)
    values, = (c["data"] for c in raw["countries"] if c["name"] == partner)
    # Energy-Charts includes the requested end instant. ENTSO-E periods exclude it.
    if len(values) != 1345 or raw["unix_seconds"] != [int(start.timestamp())+900*i for i in range(1345)]:
        raise ValueError("Invalid national clock or length")
    return [Decimal(v)*1000 for v in values[:-1]]


def gross(root, kind, a, b, start, stop):
    series, = root.findall("{*}TimeSeries")
    block, = series.findall("{*}Period")
    if (root.findtext("{*}type") != kind or series.findtext("{*}curveType") != "A03"
            or series.findtext("{*}quantity_Measure_Unit.name") != "MAW"
            or series.findtext("{*}out_Domain.mRID") != DOMAINS[a]
            or series.findtext("{*}in_Domain.mRID") != DOMAINS[b]
            or kind == "A09" and series.findtext("{*}contract_MarketAgreement.type") != "A01"
            or block.findtext("{*}resolution") != "PT15M"
            or datetime.fromisoformat(block.findtext("{*}timeInterval/{*}start")) != start
            or datetime.fromisoformat(block.findtext("{*}timeInterval/{*}end")) != stop):
        raise ValueError("Unexpected product or directed period")
    points = {}
    for entry in block.findall("{*}Point"):
        position = int(entry.findtext("{*}position"))
        value = Decimal(entry.findtext("{*}quantity"))
        if position in points or not 1 <= position <= 1344 or not value.is_finite() or value < 0:
            raise ValueError("Invalid change point")
        points[position] = value
    if 1 not in points:
        raise ValueError("Missing starting value")
    values = []
    for position in range(1, 1345):
        if position in points:
            current = points[position]
        values.append(current)
    return values


def compare(data, inventory):
    summary = json.loads((inventory/"verified.json").read_bytes())
    totals = {"quarters": 0, "disagreements": 0, "swedish_zero": 0, "german_zero": 0}
    errors = {}
    for name, result in summary["extension"]["windows"].items():
        bounds = [result[k] for k in ("calibration_start", "end_exclusive")]
        start, stop = map(datetime.fromisoformat, bounds)
        markets = data/"market"/"_".join(bounds).replace(":", "")/"cbet"
        observed = {"DE": [-v for v in read_country(markets/"DE.json", "Sweden", start)],
                    "SE": read_country(markets/"SE.json", "Germany", start)}
        folder = data/"raw/entsoe/de-lu-se4-2026/additional-01"/name
        for kind in ("A09", "A11"):
            def values(a, b):
                root = ElementTree.parse(folder/f"{kind}-{a}-to-{b}.xml").getroot()
                return gross(root, kind, a, b, start, stop)
            observed[kind] = [x-y for x, y in zip(values("DE-LU", "SE4"), values("SE4", "DE-LU"), strict=True)]
        for label, offset in (("calibration", 0), ("evaluation", 672)):
            report = result["commercial"]["de_lu_se4"][label]
            times = range(offset, offset+672)
            different = [t for t in times if observed["DE"][t] != observed["SE"][t]]
            if len(different) != report["disagreeing_quarters"] or report["missing_meter_utc"]:
                raise ValueError("Different reciprocal coverage")
            totals["quarters"] += len(times)
            totals["disagreements"] += len(different)
            for country, key in (("SE", "swedish_zero"), ("DE", "german_zero")):
                count = sum(observed[country][t] == 0 for t in different)
                if count != report["reported_zero_when_other_side_nonzero"][country]:
                    raise ValueError("Different zero-value reporter")
                totals[key] += count
            for key, statistics in report.items():
                if "_minus_" not in key:
                    continue
                a, b = key.split("_minus_")
                diff = [observed[a][t]-observed[b][t] for t in times]
                absolute = sum(map(abs, diff))
                expected = dict(mae_mw=absolute/672, mean_mw=sum(diff)/672, max_absolute_mw=max(map(abs, diff)))
                if statistics["quarters"] != 672 or any(
                        abs(val-Decimal(str(statistics[k]))) > Decimal("0.00000051") for k, val in expected.items()):
                    raise ValueError("Different transfer statistics")
                errors[key] = errors.get(key, 0)+absolute
    if totals["quarters"] != 5376 or len(errors) != 6:
        raise ValueError("Incomplete independent comparison")
    return dict(schema_version=1, usage="source_comparison_only", forecast_eligible=False,
                inventory_sha256=hashlib.sha256((inventory/"verified.json").read_bytes()).hexdigest(),
                **totals, mae_mw={k: float(v/totals["quarters"]) for k, v in errors.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = compare(args.data, args.inventory)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")
    print(report["quarters"], report["disagreements"])
