"""Append signed commercial inputs and complete validation documents for the March perimeter."""

import argparse
from functools import lru_cache
from pathlib import Path

from euroenergy import entsoe_evidence as api
from euroenergy.external_trade import BORDERS, compare, national, validation
from euroenergy.external_trade_replay import prepare
from euroenergy.external_trade_verify import direct_imports
from euroenergy.national_inventory import append_inventory
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE
from euroenergy.routing_inventory import verified, verified_parent
from euroenergy.source_contract import VERSION, digest, source, summarize


PARENT = Path("docs/benchmarks/source-inventory-italian-independent-2026.json")
PARENT_SHA = "ef64d487720e785b2e147af11c9b54959b62b58836277d340d40f2d2f4f08c76"
MARKET = Path("docs/benchmarks/march-2026-external-trade.json")
MARKET_SHA = "2fee38b0c3af890417c67ebce4338035f9957435a18e476b92b6c9b17fa0f94c"
PURPOSE = "external_trade_comparison"


def trade_series(pair, evidence):
    reporter, partner = national(pair)
    name = "cbet/"+reporter+".json"
    item, link = evidence["matching_reporters"][name], evidence["links"]["--".join(pair)]
    minutes = item["native_minutes"]
    if (item["geography"] != reporter or link["partner"] != partner or link["reporter"] != reporter
            or minutes != link["native_minutes"] or minutes not in (15, 60) or item["unit"] != "GW"
            or item["status"] != "available" or item["missing_native_starts"] or item["series_with_null_values"]
            or api._utc(item["local_file_time_utc"]) < CLOCK[-1]+api.STEP or evidence["forecast_eligible"]):
        raise ValueError("Unverified external net import source")
    return source("external_net_import", "Energy-Charts/cbet", "historical_reconstruction", pair,
                  item["sha256"], item["reuse"], purpose=PURPOSE, market_sha256=MARKET_SHA, source_id=name,
                  receipt_sha256=evidence["repeat_receipt_sha256"], prior_manifest_sha256=evidence["manifest_sha256"],
                  availability_basis="local_file_only", available_at_utc=None, local_file_time_utc=item["local_file_time_utc"],
                  native_unit="GW", multiplier=1000, positive="import_into_first_area", provider=item["url"],
                  parameters=item["parameters"], reporting_countries=[reporter, partner], native_minutes=minutes,
                  delivery_start_utc=CLOCK[0].isoformat(), delivery_end_exclusive_utc=(CLOCK[-1]+api.STEP).isoformat(),
                  native_intervals=len(CLOCK)*15//minutes, covered_quarters=len(CLOCK),
                  normalized_quarter_mw_sha256=link["normalized_mw_sha256"])


def delivery(key, item, terms):
    kind, endpoints = key.split("-", 1)
    areas = endpoints.split("-to-")
    if item["missing_utc"]:
        raise ValueError("Incomplete gross direction stays in the gap report")
    row = api.record(item, kind, areas, CLOCK, CLOCK, "validation_only", terms, item["receipt_sha256"])
    query = item["request"]
    if (row["native_intervals"] != item["native_intervals"] or row["native_minutes"] != item["native_minutes"]
            or [query["out_Domain"], query["in_Domain"]] != row["eic"] or query["documentType"] != kind
            or kind == "A09" and query.get("contract_MarketAgreement.Type") != "A01"
            or query["periodStart"] != "202603230000" or query["periodEnd"] != "202603300000"):
        raise ValueError("Unexpected commercial process, directional clock or area")
    return dict(row, schema=VERSION, purpose=PURPOSE, market_sha256=MARKET_SHA, request=query,
                normalized_mw_sha256=item["normalized_mw_sha256"])


@lru_cache(maxsize=1)
def _expected():
    report = verified(MARKET, MARKET_SHA)
    docs = report["validation_sources"]
    rows = [trade_series(p, report["boundary_trade"]) for p in BORDERS]
    rows.extend(delivery(k, v, docs["terms"]) for k, v in docs["documents"].items() if not v["missing_utc"])
    return {(r["dataset"], tuple(r["areas"])): digest(r) for r in rows}


def validate(row):
    if digest(row) != _expected().get((row["dataset"], tuple(row["areas"]))):
        raise ValueError("Changed external trade evidence, sign, endpoint or permitted use")


def collect(data, reference, previous):
    expected = verified(MARKET, MARKET_SHA)
    proof, _, _, trade, evidence = prepare(reference, data)
    net, docs = validation(data, 2)
    if (proof != expected["march_comparison_sha256"] or evidence != expected["boundary_trade"]
            or docs != expected["validation_sources"]
            or compare(trade, evidence, net, docs) != expected["commercial_vs_observations"]):
        raise ValueError("Mismatch with the March commercial or validation archive")
    native = direct_imports(data, evidence, trade)
    prior = {tuple(r["areas"]): r for r in previous if r["field"] == "country_bilateral_import"
             and r["national_period"] == "march"}
    series = []
    for pair, values in native.items():
        row = trade_series(pair, evidence)
        before = prior[national(pair)]
        if (row["source_sha256"] != before["source_sha256"] or before["receipt_sha256"] != evidence["manifest_sha256"]
                or row["native_minutes"] != before["native_minutes"]
                or row["normalized_quarter_mw_sha256"] != api._values_digest(values)):
            raise ValueError("Mismatch with the preceding national series")
        series.append(row)
    complete, gaps = [], {}
    for key, item in docs["documents"].items():
        if item["missing_utc"]:
            gaps[key] = {"missing_utc": item["missing_utc"], "native_intervals": item["native_intervals"],
                         "source_sha256": item["sha256"], "receipt_sha256": item["receipt_sha256"]}
        else:
            complete.append(delivery(key, item, docs["terms"]))
    if (len(series) != 11 or len(complete) != 42 or set(gaps) != {"A09-BG-to-TR", "A09-TR-to-BG"}
            or len(_expected()) != len(series)+len(complete)):
        raise ValueError("Changed external coverage")
    coverage = api.inventory(complete)
    for group in coverage["by_dataset"].values():
        counts = group["source_cadences_minutes"]
        group["source_cadences_minutes"] = {str(minutes): n for minutes, n in counts.items()}
    return series+complete, {"schema_version": 1, "market_sha256": MARKET_SHA, "forecast_eligible": False,
                             "commercial": summarize(series), "commercial_native_intervals":
                             sum(r["native_intervals"] for r in series), "delivery": coverage,
                             "excluded_directions": gaps, "recovered_on_retry": docs["failures"]}


def build(data, original, output, reference=REFERENCE):
    previous, base = verified_parent(original, verified(PARENT, PARENT_SHA), "italian_independent")
    rows, evidence = collect(data, reference, previous)
    return append_inventory(original, output, previous, base, rows, evidence, "external_trade")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--original", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    result = build(**vars(parser.parse_args()))
    print(result["records"], result["records_sha256"])
