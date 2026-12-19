"""Verify the frozen G05 development evidence and report the matched decision."""

import argparse
from math import fsum
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
import pandas as pd

from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.hydro_episodes import fingerprint
from scripts.hydro_ledger import require
from scripts.scenario_calibration import BENCH, YEARS, load, location
from scripts.scenario_comparison import compare
from scripts.scenario_prices import SEASONS
from scripts.scenario_price_states import LABELS, LOCK as STATE_LOCK, design
from scripts.scenario_review import ANALYSIS, WORK, exports, folder, freeze_inputs, identity, totals
from scripts.verify_scenario_drivers import REPORT as DRIVERS, verified


PIN = "b513195026ca6a1475735b780b5c52887323f4d6906376fe930df395685bac6a"
REPORT = BENCH/"scenario-calibration-v1.json"
ROLE = ("original", "stock")


def verify_record(plan, role, path, dispatch):
    cfg, archive, book, summary, audit, files = identity(role, dispatch, plan)
    result = load(path/"record.json")
    require(result["lock"] == PIN and result["original_files"] == files and result["native"] == audit and
            result["archive"] == archive.as_posix() and result["config"] == cfg.as_posix() and
            result["totals"] == totals(result, summary, audit, role) and result["role"] == role and
            result["exports"] == exports(path), "Different primary evidence")
    previous, first = None, pd.Timestamp(plan["start"])
    for y in range(2026, 2051):
        year = path/str(y)
        annual = load(year/"annual.json")
        require(annual == result["years"][str(y)] and pd.Timestamp(annual["first"]) == first,
                "Nonconsecutive annual files")
        stocks = pd.read_csv(year/"storage.csv", float_precision="round_trip")
        require(stocks.store.tolist() == book.names and (previous is None or
                np.allclose(stocks.opening_mwh, previous, atol=1e-5, rtol=0)), "Broken annual storage link")
        previous = stocks.closing_mwh
        first = pd.Timestamp(annual["end_exclusive"])
        require(len(pd.read_csv(year/"routes.csv")) == plan["corridors"] and
                len(pd.read_csv(year/"offers.csv")) == plan["offers"] and
                pd.read_csv(year/"areas.csv").area.tolist() == book.areas, "Missing annual assets")
    require(first == pd.Timestamp(plan["end_exclusive"]), "Wrong trajectory end")
    return result


def annual_price(anchor):
    return {k: v for k, v in anchor.items() if k != "adequacy"}


def case_report(path, record):
    native = record["native"]
    cost = load(path/"cost.json")
    require(cost["completed"] and cost["purchases_eur"] == cost["external_requests"] == 0, "Unfinished analysis")
    annual = record["years"]
    origin = load(Path(record["archive"])/"summary.json")
    return dict(archive=record["archive"], archive_files=record["original_files"], config=record["config"],
                config_sha256=native["configuration_sha256"], quarters=sum(v["quarters"] for v in annual.values()),
                stores=native["storage_units"], areas=native["areas"], audit_maxima=record["maximum"],
                weighted_offer_days=native["demand_response_budgets"]["weighted"]["checked_offer_days"],
                targets=native.get("reservoir_target_checks", {}), totals=record["totals"],
                annual={k: {field: value for field, value in v.items() if field != "anchor"} for k, v in annual.items()},
                anchors={y: annual_price(annual[str(y)]["anchor"]) for y in map(str, YEARS)},
                full_input_digest_excluding_reconstructed_floor=record["full_lookahead_except_floor_sha256"],
                results=path.as_posix(), results_sha256=_sha256(path/"record.json"), analysis_cost=cost,
                dispatch_seconds=origin["runtime_seconds"], runtime_scope=origin.get("runtime_scope", "complete run"))


def regional(output):
    zones = pd.read_csv(output/"zones.csv")
    require(len(zones) == (3*55+49)*5 and not zones.duplicated(["year", "season", "zone"]).any(),
            "Missing regional comparisons")
    regression = {}
    for year in YEARS:
        annual = zones[(zones.year == year) & (zones.season == "year")].set_index("zone")
        regression[str(year)] = dict(
            lower_mae=int((annual.change_mae < -1e-8).sum()),
            higher_mae=int((annual.change_mae > 1e-8).sum()),
            change_eur_per_mwh=annual.change_mae.to_dict(),
            over_five_percent=annual.index[(annual.original_mae > 1e-8) &
                                          (annual.stock_mae > 1.05*annual.original_mae)].tolist())
    return regression


def price_states(path, case):
    dest = WORK/"states"/case["role"]/path.name
    note = load(dest/"receipt.json")
    costs = load(dest/"cost.json")
    require(design() == load(STATE_LOCK) and costs["completed"] and
            note == dict(lock=fingerprint(STATE_LOCK), record=_sha256(path/"record.json"),
                         result=_sha256(dest/"states.csv"), role=case["role"]), "Different price diagnostics")
    table = pd.read_csv(dest/"states.csv", float_precision="round_trip")
    require(set(table.year) == set(YEARS) and set(table.state) == set(LABELS) and
            not table.duplicated(["year", "zone", "state"]).any(), "Unmatched price states")
    by_year = {}
    for year in YEARS:
        rows = table[table.year == year]
        a = case["years"][str(year)]["anchor"]
        require(len(rows) == a["price_zones"]*len(LABELS) and
                (rows.groupby("zone").quarters.sum() == a["quarters"]).all() and
                abs(rows.load_mwh.sum()-a["load_mwh"]) < .001 and
                abs(rows.absolute_eur.sum()/a["load_mwh"]-a["mae"]) < 1e-7, "Price loss mismatch")
        blocks = {}
        for label in ("all", "SE01", "PT00", "FI00"):
            group = rows if label == "all" else rows[rows.zone == label]
            grouped = group.groupby("state")[["quarters", "load_mwh", "absolute_eur", "signed_eur"]].sum()
            require(len(grouped) == len(LABELS) and group.load_mwh.sum() > 0, "Missing focus region")
            grouped["contribution_eur_mwh"] = grouped.absolute_eur/group.load_mwh.sum()
            blocks[label] = grouped.to_dict("index")
        by_year[str(year)] = blocks
    return dict(cost=costs, receipt=note, breakdown=by_year)


def build(analysis_name, dispatch, output):
    plan, seal = freeze_inputs()
    require(fingerprint(ANALYSIS) == PIN and load(ANALYSIS) == seal, "Different analysis code or data")
    paths = [folder(role, analysis_name) for role in ROLE]
    results = [verify_record(plan, role, path, dispatch) for role, path in zip(ROLE, paths, strict=True)]
    ledgers = {role: case_report(p, r) for role, p, r in zip(ROLE, paths, results, strict=True)}
    for path, result in zip(paths, results, strict=True):
        ledgers[result["role"]]["price_states"] = price_states(path, result)
    all_drivers = load(DRIVERS)
    driver_cost = all_drivers.pop("cost_seconds")
    require(verified() == all_drivers, "Driver evidence changed")
    comparison = compare(*paths, output)
    decision = comparison["decision"]
    selected = ledgers[decision["selected"]]
    season = {}
    for label in SEASONS:
        season[label] = {role: fsum(y["seasonal"][label]["mae"] for y in data["anchors"].values())/4
                         for role, data in ledgers.items()}
    cost = load(location(dispatch)/"cost.json")
    return dict(schema_version=1, scope="G05 conditional planning development", analysis=PIN,
                study=seal["dispatch"], driver_ledger=fingerprint(DRIVERS), driver_seconds=driver_cost,
                cases=ledgers, comparison=comparison, seasonal_mean_mae=season,
                regional_price_changes=regional(output), stock_dispatch_and_audit_cost=cost,
                delivery="complete", performance="met" if decision["price_screen_met"] else "missed",
                qualification="pending", historical_holdout_used=False, actual_2027_data_used=False,
                v04=dict(review_only=True, activated=False, dispatch=selected["archive"],
                         archive_sha256=selected["archive_files"]["scenario_windows.zip"],
                         configuration=selected["config"], configuration_sha256=selected["config_sha256"],
                         independent_evaluation_authorized=False, approved_uses=[]))


def run(name, dispatch, record, verify):
    if verify:
        require(not record and name == dispatch == "run-01", "Verify the original receipt")
        saved = load(REPORT)
        with TemporaryDirectory(dir=WORK) as tmp:
            report = build(name, dispatch, Path(tmp))
        require(report == saved == load(WORK/"pairs"/name/"scorecard.json") and
                load(WORK/"pairs"/name/"cost.json")["completed"] and
                load(WORK/"pairs"/name/"comparison.json") == report["comparison"] and
                all(_sha256(WORK/"pairs"/name/f) == sha for f, sha in report["comparison"]["exports"].items()),
                "Different paired analysis or decision")
    else:
        folder("original", name)
        require(not record or name == dispatch == "run-01", "Only the frozen pair can be recorded")
        output = WORK/"pairs"/name
        output.mkdir(parents=True, exist_ok=False)
        start = perf_counter()
        ok = False
        try:
            report = build(name, dispatch, output)
            write(output/"scorecard.json", report)
            if record:
                write(REPORT, report)
            ok = True
        finally:
            write(output/"cost.json", dict(completed=ok, seconds=round(perf_counter()-start, 3),
                                           purchases_eur=0, external_requests=0))
    print(report["comparison"]["decision"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default="run-01")
    parser.add_argument("--dispatch", default="run-01")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--record", action="store_true")
    run(**vars(parser.parse_args()))
