"""Lock G05 analysis and build separate, independently reconciled case directories."""

import argparse
from math import fsum
from pathlib import Path
import re
from time import perf_counter

from euroenergy.scenario_audit import METRICS
from euroenergy.sources import _sha256
from euroenergy.tyndp_kpi import compare_tyndp_kpis
from euroenergy.validation_archive import write
from scripts.hydro_decision import audit_identity
from scripts.hydro_dispatch import metadata
from scripts.hydro_episodes import fingerprint
from scripts.hydro_ledger import TOL, require
from scripts.hydro_reference import control, evidence
from scripts.scenario_accounts import RENEWABLE, scan
from scripts.scenario_calibration import (
    ARCHIVE, BASE, BENCH, CASE, CONFIG, LOCK, ORIGINAL, RAW, YEARS, dispatch_files, load, location, prepare,
)
from scripts.scenario_prices import WEIGHTED, validate_score
from scripts.scenario_sources import lineage


ANALYSIS = Path("data/validation/scenario-analysis-v1.json")
WORK = BASE/"g05/analysis-v1"
DISPATCH_LOCK = "f14881b8b884ee4c9f2a3a31b0ef53742d0554b24146bb8150d378683778dab1"
BASELINE = BENCH/"hydro-reference-v1.json"


def freeze_inputs():
    require(fingerprint(LOCK) == DISPATCH_LOCK, "Wrong dispatch registration")
    plan, seal, config = prepare()
    del config
    require(seal == load(LOCK), "Scenario inputs changed")
    files = ("accounts", "review", "prices", "sources", "comparison")
    code = [Path(f"scripts/scenario_{part}.py") for part in files]
    return plan, dict(schema_version=1, dispatch=DISPATCH_LOCK, historical=fingerprint(BASELINE),
                      source_profiles=lineage(), scripts_lf_sha256={f.as_posix(): fingerprint(f) for f in code})


def folder(role, name):
    require(role in ("original", "stock") and re.fullmatch("[a-z0-9][a-z0-9-]{0,30}", name),
            "Wrong analysis role or name")
    return WORK/role/name


def identity(role, run, plan):
    _, review, _, _ = evidence()
    source, book = control(review)
    if role == "original":
        archive, config = ARCHIVE, CONFIG
        audit = load(ORIGINAL/"scenario-audit.json")
        summary = source
        files = load(LOCK)["control"]
    else:
        require(role == "stock", "Unknown scenario")
        root = location(run)
        archive, config = root/"dispatch", root/"scenario.json"
        files = dispatch_files(archive)
        receipt = load(root/"manifest.json")
        require(receipt["lock"] == DISPATCH_LOCK and receipt["configuration"] == load(LOCK)["candidate_config"]
                and files == load(root/"dispatch-receipt.json"), "Changed stock run")
        audit, summary = audit_identity(root, root, plan | {"windows": plan["days"]}, files, source, book, review)
        targets = audit["reservoir_target_checks"]
        require(set(targets) == set(plan["reservoirs"]) and
                all(x["checkpoints"] > 0 and x["penalty_eur_per_mwh"] == 30 for x in targets.values()),
                "Unverified stock preferences")
    budgets = audit["demand_response_budgets"]["weighted"]
    require(audit["configuration_sha256"] == summary["scenario_sha256"] == _sha256(config) and
            audit["archive_sha256"] == files["scenario_windows.zip"] and
            audit["index_sha256"] == files["window_index.csv"] == load(LOCK)["control"]["window_index.csv"] and
            audit["quarters"] == plan["quarters"] and audit["committed_windows"] == plan["days"]
            and all(audit[k] == plan[k] for k in ("start", "end_exclusive", "areas"))
            and audit["storage_units"] == plan["stores"] and summary["offers"] == plan["offers"]
            and summary["corridors"] == plan["corridors"] and not any(audit["market_artificial_mwh"].values())
            and all(0 <= audit[k] <= TOL for k in METRICS) and not summary["market_artificial_balance_intervals"]
            and budgets["checked_offer_days"] == 173852 and budgets["maximum_budget_excess_hours"] <= TOL,
            "Incomplete source audit")
    return config, archive, book, summary, audit, files


def benchmarks(archive, config, output, role):
    native = {}
    for year in YEARS:
        path = CASE/f"official-hourly-{year}/official_hourly.npz"
        data = compare_tyndp_kpis(archive, config, RAW/"NT+_KPI_Dashboard.xlsx", year, output/str(year),
                                  hourly_reference=path, overlap_only=True, price_error_breakdown=True)
        old = load(ORIGINAL/f"tyndp-kpi-{year}/kpi.comparison.json")
        require(data["hourly_price_reference"]["reference_sha256"] == old["hourly_price_reference"]["reference_sha256"]
                and data["official_workbook_sha256"] == old["official_workbook_sha256"]
                and all(data[k] == old[k] for k in ("planning_year", "weather_scenario", "matched_quarters",
                                                    "scenario_quarters", "excluded_leap_day_quarters")),
                "Different dashboard or timestamps")
        if role == "original":
            require(data["hourly_price_reference"] == old["hourly_price_reference"] and
                    data[WEIGHTED] == old[WEIGHTED], "Cannot reproduce original anchor")
        native[year] = data
        print("Rebuilt", year, "dashboard comparison", flush=True)
    return native


def totals(record, summary, audit, role):
    years = record["years"]
    require(set(years) == set(map(str, range(2026, 2051))), "Missing annual energy ledger")
    def total(key):
        return fsum(v[key] for v in years.values())

    lost = total("unserved_mwh")
    require(abs(lost-audit["market_unserved_mwh"]) < .001 and
            abs(lost-summary["market_unserved_mwh"]) < .001, "Different shortage")
    value = fsum(total(k+"_value_eur") for k in RENEWABLE)
    volume = fsum(total(k+"_mwh") for k in RENEWABLE)
    require(abs(volume-summary["renewable_generation_mwh"]) < .001 and
            abs(value/volume-summary["renewable_capture_price_eur_per_mwh"]) < 1e-7, "Wrong capture price")
    for kind, mwh in summary["demand_response_activation_mwh"].items():
        measured = fsum(d["dispatch_by_technology_mwh"][kind] for d in years.values())
        require(abs(measured-mwh) < .001, "Different response ledger")
    require(record["maximum"]["artificial_mwh"] == 0 and
            all(abs(v-summary["end_storage_mwh"][k]) < TOL for k, v in record["end_stock"].items()),
            "Different terminal stocks or artificial energy")
    if role == "original":
        base = load(BASELINE)
        require(record["hard_sha256"] == base["hard_inputs_sha256"] and
                total("system_hours") == base["system_hours"] and abs(lost-base["unserved_mwh"]) < .001,
                "G04 incumbent does not reproduce")
        for year in YEARS:
            validate_score(years[str(year)]["anchor"], load(ORIGINAL/f"tyndp-kpi-{year}/kpi.comparison.json")[WEIGHTED])
    fields = ("demand_mwh", "generation_mwh", "response_mwh", "charge_mwh", "discharge_mwh", "system_hours",
              "shortage_hours", "solar_mwh", "wind_mwh", "solar_unused_mwh", "wind_unused_mwh",
              "direct_carbon_tonnes", "thermal_and_other_non_res_mwh")
    return dict(**{k: total(k) for k in fields}, unserved_mwh=lost, renewable_capture_eur_mwh=value/volume,
                solar_capture_eur_mwh=total("solar_value_eur")/total("solar_mwh"),
                wind_capture_eur_mwh=total("wind_value_eur")/total("wind_mwh"),
                peak_mw=max(d["peak_system_mw"] for d in years.values()))


def exports(output):
    return {p.relative_to(output).as_posix(): _sha256(p) for p in sorted(output.rglob("*"))
            if p.is_file() and p not in {output/"record.json", output/"cost.json"}}


def run(role, name, run_id):
    start = perf_counter()
    timing = dict(completed=False, external_requests=0, purchases_eur=0)
    output = folder(role, name)
    output.mkdir(parents=True, exist_ok=False)
    try:
        plan, seal = freeze_inputs()
        require(seal == load(ANALYSIS), "Unregistered analysis")
        config, archive, book, summary, audit, files = identity(role, run_id, plan)
        native = benchmarks(archive, config, output, role)
        report = scan(archive, book, metadata(), plan, native, output)
        report.update(schema_version=1, role=role, lock=fingerprint(ANALYSIS), config=config.as_posix(),
                      archive=archive.as_posix(), original_files=files, native=audit, exports=exports(output),
                      totals=totals(report, summary, audit, role))
        write(output/"record.json", report)
        print("Verified", role, _sha256(output/"record.json"), flush=True)
        timing["completed"] = True
    except Exception as exc:
        timing.update(error=str(exc), kind=type(exc).__name__)
        raise
    finally:
        timing.update(seconds=round(perf_counter()-start, 3))
        write(output/"cost.json", timing)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=["register", "original", "stock"])
    parser.add_argument("--name", default="run-01")
    parser.add_argument("--dispatch", default="run-01")
    args = parser.parse_args()
    if args.role == "register":
        write(ANALYSIS, freeze_inputs()[1])
        print("Analysis lock", fingerprint(ANALYSIS))
    else:
        run(args.role, args.name, args.dispatch)
