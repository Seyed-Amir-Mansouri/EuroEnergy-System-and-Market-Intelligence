"""Evaluate prescribed external trade positions on the frozen winter and summer controls."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.external_trade import BORDERS, REPORTERS, compare, national, perimeter
from euroenergy.external_trade_replay import CASES, allocate, assess
from euroenergy.external_trade_verify import native_values, verify_cases
from euroenergy.external_validation_plan import PIN, external_inputs, load_evidence
from euroenergy.external_validation_sources import observations
from euroenergy.french_nuclear_replay import clear
from euroenergy.history import _series_frame
from euroenergy.italian_generation_replay import save_tables
from euroenergy.national_checks import imports_by_reporter
from euroenergy.nordic_replay import inputs, verified_archive
from euroenergy.nordic_validation import _control, _panel
from euroenergy.replay_archive import verify_replay_sources
from euroenergy.sources import _sha256, market_folder
from euroenergy.swiss_restart_replay import read_tables


def commercial(archive, reference, timeline, *, case="joint"):
    """Use only the frozen national CBET archive for retrospective positions. Never substitute A09 or A11."""
    base = json.loads((reference/case/"base_sources.json").read_bytes())
    resources = {r["source_id"]: r for r in base["sources"] if r["status"] == "available"}
    included = {r["geography"] for k, r in resources.items() if k.startswith("public_power/")} | {"GB"}
    expected = json.loads((reference/case/"summary.json").read_bytes())["market_areas"]
    actual = {a.split("-")[0] if a.startswith("IT-") else a[:2] if a[:2] in {"SE", "DK", "NO"} else a
              for a in expected}
    if actual != (included-{"DE", "LU"}) | {"DE-LU"}:
        raise ValueError("Country and market endpoints disagree")
    frames, minutes, reporters = {}, {}, {}
    for key, row in resources.items():
        if not key.startswith("cbet/"):
            continue
        name = Path(key).stem
        path = archive/key
        if (_sha256(path) != row["sha256"] or row["geography"] != name or row["unit"] != "GW"
                or row["dataset"] != "reported_net_commercial_import"
                or pd.Timestamp(row["local_file_time_utc"]) < timeline[-1]+pd.Timedelta(minutes=15)):
            raise ValueError("Unverified commercial input")
        raw = json.loads(path.read_bytes())
        columns = {s["name"]: s["data"] for s in raw["countries"]}
        frames[name], minutes[name] = _series_frame(raw, columns, timeline)
        if (len(columns) != len(raw["countries"]) or list(columns) != row["series"]
                or minutes[name] != row["native_minutes"]):
            raise ValueError("Changed trade panel or cadence")
        if name in REPORTERS:
            reporters[key] = row
    if len(reporters) != len(REPORTERS):
        raise ValueError("Missing commercial source")
    trade, rounding = imports_by_reporter(frames)
    values, records = perimeter(trade, included, minutes, timeline=timeline)
    return values, {"schema_version": 1, "plan_sha256": PIN, "usage": "historical_reconstruction",
                    "source_unit": "GW", "unit": "MW", "positive": "import_into_model", "forecast_eligible": False,
                    "publication_history_verified": False, "original_publication_utc": None,
                    "manifest_sha256": base["manifest_sha256"], "matching_reporters": reporters,
                    "largest_country_rounding_mw": max(rounding.values()), "links": records}


def prepare(data, reference, window):
    inputs_record = load_evidence(window)
    if not inputs_record["complete_load_inputs"]:
        raise ValueError("Incomplete load panel. No eligible multi-zone comparison")
    plan, loader, _ = external_inputs()
    span = plan["windows"][window]
    full = pd.date_range(span["calibration_start"], span["end_exclusive"], freq="15min", inclusive="left")
    clock = full[672:]
    prices = loader(data, full, clock[0])
    model = inputs(reference, window=window)
    archive = verified_archive(reference, data, window=window)
    comparison = json.loads((reference/"comparison.json").read_bytes())
    summary = json.loads((reference/"joint/summary.json").read_bytes())
    if (summary["market_input_manifest_sha256"] != inputs_record["national"]["manifest_sha256"]
            or summary["price_panel"]["source_sha256"] != prices.inventory_sha256
            or summary["price_panel"]["window"] != window or comparison["quarters"] != len(clock)):
        raise ValueError("Unmatched archived reference prices")
    trade, evidence = commercial(archive, reference, clock)
    header = {"schema_version": 1, "plan_sha256": PIN, "forecast_eligible": False, "window": span,
              "usage": "independent_historical_replay", "quarters": len(clock),
              "comparison_sha256": _sha256(reference/"comparison.json"), "boundary_trade": evidence,
              "areas": len(model[0].columns), "corridors": len(model[3])}
    cases = {k: CASES[k] for k in plan["design"]["market_cases"]}
    return header, cases, clock, model, trade, archive, comparison


def run(output, *, data, reference, window):
    header, cases, clock, model, trade, archive, comparison = prepare(data, reference, window)
    output.mkdir(parents=True, exist_ok=False)
    report = dict(header, cases={})
    panels = {k: allocate(trade, model[0], partners) for k, partners in cases.items()}
    for key, values in panels.items():
        print(f"Clearing {window} {key}", flush=True)
        solution, elapsed = clear(model, model[2], clock=clock, external_imports=values)
        if key == "reference":
            report["control_differences"] = _control(reference/"joint", solution)
        report["cases"][key] = {"files": save_tables(output/key, solution), "solve_seconds": elapsed,
                                "partners": list(cases[key])}
    obs = _panel(archive, reference, comparison, clock=clock)
    for key, row in report["cases"].items():
        solution = read_tables(output/key, row["files"])
        row.update(assess(solution, model, obs, panels[key], clock=clock))
    save(output/"replay.json", report)


def verify(output, *, data, reference, window, runs):
    header, cases, clock, model, trade, archive, comparison = prepare(data, reference, window)
    reports = [json.loads((f/"replay.json").read_bytes()) for f in runs]
    if any(any(r[k] != v for k, v in header.items()) for r in reports):
        raise ValueError("Unmatched market evidence or scope")
    direct = {}
    evidence = header["boundary_trade"]
    for pair in BORDERS:
        reporter, country = national(pair)
        resource = f"cbet/{reporter}.json"
        source = archive/resource
        row = evidence["matching_reporters"][resource]
        values = native_values(json.loads(source.read_bytes()), country, row["native_minutes"], clock=clock)
        if not np.array_equal(values, trade[pair].values):
            raise ValueError(f"Different commercial import on {pair}")
        direct[pair] = values
    obs = _panel(archive, reference, comparison, clock=clock)
    checked = verify_cases(*runs, reports, reference, model, obs, direct, cases, clock)
    net, sources = observations(data, window, 2)
    comparisons = compare(trade, evidence, net, sources, partial=True)
    results = {**header, "replay_sha256": [_sha256(f/"replay.json") for f in runs],
               "matching_market_exports": 3*len(cases), "native_reporters": len(evidence["matching_reporters"]),
               "native_comparisons": {k: sum(v[k]["count"] for v in comparisons.values()) for k in ("A09", "A11")},
               "commercial_vs_observations": comparisons, "cases": {}}
    for key in cases:
        results["cases"][key] = {**reports[0]["cases"][key], **checked[key]}
    results["decisions"] = market_tests(results["cases"])
    save(output, results)


def market_tests(cases):
    control, trial = cases["reference"], cases["network"]
    return {"less_unserved_energy": trial["unserved_mwh"] < control["unserved_mwh"],
            "price_guard": trial["price_eur_per_mwh"]["mae"] <= control["price_eur_per_mwh"]["mae"],
            "spread_guard": trial["spread_eur_per_mwh"]["mae"] <= control["spread_eur_per_mwh"]["mae"],
            "assistance_guard": (trial["artificial_supply_mwh"] + trial["artificial_absorption_mwh"]
                                 <= control["artificial_supply_mwh"] + control["artificial_absorption_mwh"])}


def check_sources(output, *, data, reference, window):
    """Assess native bilateral observations even when the multi-zone replay must remain unscored."""
    plan, _, _ = external_inputs()
    span = plan["windows"][window]
    clock = pd.date_range(span["start"], span["end_exclusive"], freq="15min", inclusive="left")
    start, stop = span["calibration_start"], span["end_exclusive"]
    inventory = verify_replay_sources(data, start, stop, separate_prices=True)
    control = reference/"national-eur"
    summary = json.loads((control/"summary.json").read_bytes())
    if (inventory != json.loads((control/"base_sources.json").read_bytes())
            or inventory["manifest_sha256"] != summary["market_input_manifest_sha256"]
            or summary["price_panel"]["window"] != window or summary["price_panel"]["plan_sha256"] != PIN
            or len(summary["market_areas"]) != 33 or int(summary["market_corridors"]) != 69):
        raise ValueError("Invalid national control or commercial source inventory")
    trade, evidence = commercial(market_folder(data, start, stop), reference, clock, case="national-eur")
    net, sources = observations(data, window, 2)
    comparisons = compare(trade, evidence, net, sources, partial=True)
    save(output, {"schema_version": 1, "plan_sha256": PIN, "window": span, "forecast_eligible": False,
                  "usage": "source_comparison_only", "national_control_sha256": _sha256(control/"summary.json"),
                  "commercial": evidence, "net_missing_utc": sources["net_missing_utc"],
                  "receipts": sources["receipts"], "failures": sources["failures"],
                  "directions": {k: {field: r[field] for field in ("native_minutes", "native_intervals",
                                 "normalized_mw_sha256", "missing_utc")} for k, r in sources["documents"].items()},
                  "commercial_vs_observations": comparisons})


def save(path, report):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--window", choices=("winter_trade", "summer_trade"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--runs", nargs=2, type=Path, help="Verify two completed runs instead of clearing")
    mode.add_argument("--sources", action="store_true", help="Audit bilateral sources against the national control")
    args = vars(parser.parse_args())
    if args.pop("sources"):
        args.pop("runs")
        check_sources(**args)
    elif args["runs"]:
        verify(**args)
    else:
        args.pop("runs")
        run(**args)
