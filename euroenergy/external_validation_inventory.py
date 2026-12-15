"""Audit independent January and July Web API evidence at the original cadence and direction."""

import argparse
from functools import lru_cache
import json
from pathlib import Path

import pandas as pd

from euroenergy import entsoe_evidence as api
from euroenergy import external_validation_load as italian
from euroenergy.external_validation_plan import (
    BENCHMARKS, COVERAGE_SHA, LOAD_DIGESTS, PIN, STUDY, external_inputs, load_evidence, norwegian_archive,
)
from euroenergy.external_validation_sources import observations
from euroenergy.independent_panel import RIGHTS
from euroenergy.national_inventory import append_inventory
from euroenergy.nordic_panel import PRODUCTS
from euroenergy.routing_inventory import verified, verified_parent
from euroenergy.source_contract import VERSION, digest, summarize
from euroenergy.sources import _sha256


PARENT = "142be9f82b00755735d2be2218920d10ddd8a868fca848a2e989dd7f4554cc84"
BILATERAL = {
    "winter_trade": "219f501377dea1df9bb5069f0a799f75f8ae540544d45304506344997bc2da6f",
    "summer_trade": "10f98a9b5372ee9ff747925bf372f8e2afa91102fa163cdec813cd747da5db4a",
}
INDEX = BENCHMARKS/"external-independent-documents-2026.json"
INDEX_SHA = "d62abae1a2ef50b13baae334791544a51bfe9d968b744405c4a234461afa8ee4"


def panel_rows(panel):
    rows = []
    for group, (kind, _) in PRODUCTS.items():
        for key, entry in panel.documents[group].items():
            areas = key.split("-to-")
            values = panel.prices[key] if kind == "A44" else panel.capacities[tuple(areas)]
            clock = values.index
            source = dict(entry, native_resolutions=[entry["resolution"]])
            row = api.record(source, kind, areas, clock, clock, "validation_only", RIGHTS, entry["receipt_sha256"])
            if (entry["out_domain"] != row["eic"][0] or entry["in_domain"] != row["eic"][-1]
                    or row["sequence"] != ("1" if key in ("DE-LU", "AT") else "unnumbered")
                    or len(values) != 1344 or row["native_minutes"] != 15):
                raise ValueError("Invalid panel endpoints, auction sequence or cadence")
            rows.append(dict(row, panel_sha256=panel.inventory_sha256, normalized_values_sha256=api._values_digest(values)))
    return rows


def norwegian_rows(data, window, expected):
    geo = data/"local"/STUDY/window
    registry = geo/"NO.json"
    folder, history = norwegian_archive(geo, data/"raw/nordic-independent"/window, window)
    actuals, _, rows = api.market(registry, folder)
    if (history != expected["retry"] or not expected["complete"] or _sha256(registry) != expected["registry_sha256"]
            or len(rows) != expected["documents"]):
        raise ValueError("Different Norwegian registry, coverage or retry chain")
    for row in rows:
        kind, zone = row["dataset"], row["areas"][0]
        if kind == "A65":
            want = expected["a65_vs_exp15"][zone]["a65_observed_mw_sha256"]
            row["normalized_mw_sha256"] = api._values_digest(actuals[zone].load)
        elif kind == "A75":
            info = expected["a75"][zone]
            row["components"] = info["components"]
            want = info["mw_sha256"]
            row["normalized_mw_sha256"] = api._values_digest(actuals[zone][row["components"]])
        else:
            want = expected["a09_mw_sha256"]["-to-".join(row["areas"])]
        if row["normalized_mw_sha256"] != want or row["receipt_sha256"] != expected["receipt_sha256"]:
            raise ValueError("Changed Norwegian observations or final receipt")
        row.update(registry_sha256=expected["registry_sha256"], retry_history_sha256=digest(history))
    return rows


def direction(key, entry, terms, clock):
    """Missing native measurements must stay absent from both gross and net coverage."""
    kind, endpoints = key.split("-", 1)
    times = clock
    for start, stop in entry["missing_utc"]:
        times = times[(times < api._utc(start)) | (times >= api._utc(stop))]
    row = api.record(entry, kind, endpoints.split("-to-"), clock, times, "validation_only", terms,
                     entry["receipt_sha256"])
    query = entry["request"]
    if (kind not in ("A09", "A11") or query["documentType"] != kind
            or query["periodStart"] != clock[0].strftime("%Y%m%d%H%M")
            or query["periodEnd"] != (clock[-1]+api.STEP).strftime("%Y%m%d%H%M")
            or [query["out_Domain"], query["in_Domain"]] != row["eic"]
            or kind == "A09" and query.get("contract_MarketAgreement.Type") != "A01"
            or entry["missing_utc"] != row["gaps_utc"] or entry["native_intervals"] != row["native_intervals"]
            or entry["native_minutes"] != row["native_minutes"]):
        raise ValueError("Different exchange direction, cadence, contract or gaps")
    return dict(row, request=query, normalized_mw_sha256=entry["normalized_mw_sha256"])


def border_rows(data, window, span, clock):
    season = window.split("_")[0]
    audit = verified(BENCHMARKS/f"external-independent-{season}-bilateral-2026.json", BILATERAL[window])
    _, source = observations(data, window, 2)
    if (audit["window"] != span or audit["plan_sha256"] != PIN or audit["forecast_eligible"]
            or any(audit[k] != source[k] for k in ("receipts", "net_missing_utc", "failures"))
            or set(audit["directions"]) != set(source["documents"])):
        raise ValueError("Changed bilateral source records")
    rows = []
    for key, doc in source["documents"].items():
        if any(doc[k] != v for k, v in audit["directions"][key].items()):
            raise ValueError("Changed gross flow measurements")
        rows.append(direction(key, doc, source["terms"], clock))
    return rows


def italian_rows(data, expected):
    proof = italian.audit(data, 1)
    if proof != expected or proof["complete_terna_total_load"] or proof["imputed_cells"]:
        raise ValueError("Changed Italian corroboration or use")
    clock, tasks, _ = italian.requests()
    rows = []
    for key, query in tasks.items():
        entry = proof["documents"][key]
        if entry["missing_utc"] or entry["quarters"] != len(clock) or entry["request"] != query:
            raise ValueError("Changed Italian A65 delivery")
        row = api.record(entry, "A65", [key[4:]], clock, clock, "validation_only", proof["terms"],
                         entry["receipt_sha256"])
        rows.append(dict(row, request=query, purpose="terna_coverage_check"))
    return rows


def collect(data):
    plan, load, _ = external_inputs()
    rows = []
    for window, span in plan["windows"].items():
        clock = pd.date_range(span["calibration_start"], span["end_exclusive"], freq=api.STEP, inclusive="left")
        panel = load(data, clock, pd.Timestamp(span["start"]))
        expected = load_evidence(window)["zonal"]
        groups = {"panel": panel_rows(panel), "norway": norwegian_rows(data, window, expected["norway"]),
                  "borders": border_rows(data, window, span, clock[672:])}
        counts = {"panel": 54, "norway": 38, "borders": 56}
        if window == "winter_trade":
            groups["italy"] = italian_rows(data, expected["terna_diagnostic"])
            counts["italy"] = 7
        if {name: len(group) for name, group in groups.items()} != counts:
            raise ValueError("Changed independent archive coverage")
        for name, group in groups.items():
            first = clock[672] if name == "borders" else clock[0]
            for r in group:
                start, stop = api._utc(r["delivery_start_utc"]), api._utc(r["delivery_end_exclusive_utc"])
                api.validate_delivery(r, start, stop)
                if (api._utc(r["retrieved_utc"]) < stop or r["forecast_eligible"]
                        or stop != clock[-1]+api.STEP or start != first):
                    raise ValueError("Unexpected capture or delivery period")
                rows.append(dict(r, schema=VERSION, plan_sha256=PIN, external_period=window))
    return rows


def scope(row):
    return "/".join([row["external_period"], row["dataset"], *row["areas"]])


def fingerprints(rows):
    index = {scope(row): digest(row) for row in rows}
    if len(index) != len(rows):
        raise ValueError("Repeated external study document")
    return dict(schema_version=1, plan_sha256=PIN, documents=index)


@lru_cache(maxsize=1)
def approved():
    return verified(INDEX, INDEX_SHA)["documents"]


def validate(row):
    if row.get("external_period") not in BILATERAL or digest(row) != approved().get(scope(row)):
        raise ValueError("Changed independent exchange evidence or intended use")


def build(data, original, output):
    parent = verified(BENCHMARKS/"source-inventory-french-units-2026.json", PARENT)
    previous, base = verified_parent(original, parent, "french_units")
    rows = collect(data)
    if fingerprints(rows)["documents"] != approved():
        raise ValueError("Missing or altered independent documents")
    delivery = api.inventory(rows)
    for group in delivery["by_dataset"].values():
        counts = group["source_cadences_minutes"]
        group["source_cadences_minutes"] = {str(m): v for m, v in counts.items()}
    evidence = dict(schema_version=1, plan_sha256=PIN, panel_sha256=COVERAGE_SHA, forecast_eligible=False,
                    index_sha256=INDEX_SHA, inputs_sha256=LOAD_DIGESTS, bilateral_sha256=BILATERAL, delivery=delivery,
                    gaps_utc={scope(r): r["gaps_utc"] for r in rows if r["missing_quarters"]},
                    periods={k: summarize([r for r in rows if r["external_period"] == k]) for k in BILATERAL})
    return append_inventory(original, output, previous, base, rows, evidence, "external_independent")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--original", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--document-index", action="store_true")
    args = parser.parse_args()
    if args.document_index:
        index = fingerprints(collect(args.data))
        with args.output.open("x", encoding="utf-8", newline="\n") as out:
            json.dump(index, out, sort_keys=True, indent=2, allow_nan=False)
            out.write("\n")
        print(len(index["documents"]), _sha256(args.output))
    elif not args.original:
        parser.error("Provide --original to extend the existing source inventory")
    else:
        result = build(args.data, args.original, args.output)
        print(result["records"], result["records_sha256"])
