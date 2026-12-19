"""Reconcile dispatch-source receipts, emissions intensities and the two NT+ extracts."""

from contextlib import closing
from pathlib import Path, PureWindowsPath

import numpy as np
import pandas as pd

from euroenergy.eraa_bridge import THERMAL, commodity_inputs
from euroenergy.sources import _sha256
from euroenergy.tyndp_costs import CARBON, audit_tyndp_commodities
from euroenergy.tyndp_reference import _read_book
from euroenergy.tyndp_supply import _thermal_cost
from scripts.hydro_dispatch import PRICE
from scripts.hydro_ledger import require
from scripts.scenario_calibration import CASE, CONFIG, RAW, YEARS, load


CONDITIONED = Path("outputs/pilot/verification-2026-12-04/nt-plus-hourly")
BRIDGE = Path("data/raw/eraa-bridge")
SOURCE = CASE/"reference-root"
FOSSIL_AND_NUCLEAR = {fuel for fuel, plant in THERMAL.values()}


def same_series(original, benchmark):
    shared = set(original)
    added = set(benchmark)-shared
    require(shared and shared <= set(benchmark) and added and
            all(k.endswith(":other_non_res_output") for k in added) and
            all(np.array_equal(original[k], benchmark[k]) for k in shared),
            "Changed series between conditioning and scoring")
    return dict(identical_series=len(shared), extra_other_non_res_series=len(added))


def lineage():
    records = {}
    coverage = load(CONFIG.parent/"coverage.json")
    require(coverage["planning_years"] == [2026, 2028, *YEARS], "Changed planning phases")
    for item in coverage["annual_inputs"]:
        year = item["year"]
        exports = {}
        for file, digest in item["input_sha256"].items():
            relative = PureWindowsPath(file)
            require(not relative.anchor and ".." not in relative.parts and len(relative.parts) == 2,
                    "Unexpected planning file")
            exports[relative.as_posix()] = _sha256(SOURCE/relative)
            require(exports[relative.as_posix()] == digest, "Changed planning input")
        record = records[str(year)] = dict(weather=item["weather"], exports=exports)
        if year < 2030:
            raw = load(SOURCE/f"eraa-{year}/summary.json")["input_sha256"]
            names = ("ERAA_2025_Dashboard_RawData.zip",
                     "Common%20data.zip" if year == 2026 else "ERAA_2025_CommonData.zip")
            require(all(_sha256(BRIDGE/name) == raw[name] for name in names), "Changed ERAA thermal source")
            record["commodity_sources"] = {name: raw[name] for name in names}
            continue
        old = CONDITIONED/f"tyndp-hourly-{year}"
        new = CASE/f"official-hourly-{year}"
        receipt = load(old/"summary.json")
        digest = item["conditioning_from_published_outputs"]["hourly_input_sha256"]
        require(_sha256(old/"official_hourly.npz") == digest and receipt["year"] == year and
                receipt["weather_scenario"] == item["weather"].upper() and
                receipt["input_sha256"] == load(new/"summary.json")["input_sha256"], "Wrong source conditioning")
        with np.load(old/"official_hourly.npz", allow_pickle=False) as a, np.load(
                new/"official_hourly.npz", allow_pickle=False) as b:
            record["conditioning"] = dict(sha256=digest, receipt=_sha256(old/"summary.json"), **same_series(a, b))
        for filename in ("thermal_offers.csv", "other_supply_offers.csv", "summary.json"):
            name = f"tyndp-supply-{year}/{filename}"
            require(exports[name] == _sha256(CASE/name), "Wrong cost inputs")
    require(set(records) == set(map(str, coverage["planning_years"])), "Missing planning source")
    return records


def bridge(year, costs):
    """Match the original representative plant at each ERAA technology and market node."""
    raw = commodity_inputs(BRIDGE/"ERAA_2025_Dashboard_RawData.zip", year)
    prices = {k: entry["value"] for k, entry in raw.items()}
    prices["Oil shale"] = prices["Shale oil"]
    source = BRIDGE/("Common%20data.zip" if year == 2026 else "ERAA_2025_CommonData.zip")
    with closing(_read_book(source, "Common data/Common Data.xlsx")) as book:
        rows = [r for r in book["Common Data"].iter_rows(max_col=8, values_only=True)
                if isinstance(r[1], int) and isinstance(r[4], str) and "%" in r[4]]
    common = {(r[2], r[3].lower()): (float(r[5]), float(r[7])) for r in rows}
    factors = {(r[2], r[3].lower()): float(r[6]) for r in rows}
    for r in pd.read_csv(SOURCE/f"eraa-{year}/thermal_costs.csv").itertuples():
        name = f"{r.node}:{r.technology}"
        fuel, carbon, om, offer = _thermal_cost(r.node, *THERMAL[r.technology], prices, common, factors)
        require(abs(r.offer_eur_per_mwh-offer) <= 1e-8, "Different ERAA stack")
        if name in costs and costs[name] != 0:
            yield name, offer, fuel, carbon, om, carbon/prices[CARBON]


def planning(year):
    folder = CASE/f"tyndp-supply-{year}"
    co2 = load(folder/"summary.json")["co2_eur_per_tonne"]
    for row in pd.read_csv(folder/"thermal_offers.csv").itertuples():
        yield (f"{row.node}:{row.fuel}:{row.plant_type}", row.offer_eur_per_mwh, row.fuel_eur_per_mwh,
               row.carbon_eur_per_mwh, row.variable_om_eur_per_mwh, row.carbon_eur_per_mwh/co2)
    for row in pd.read_csv(folder/"other_supply_offers.csv").itertuples():
        if row.technology == "other non-RES":
            require(abs(row.emissions_t_co2_per_mwh*co2-row.carbon_eur_per_mwh) < 1e-8 and
                    abs(row.source_offer_eur_per_mwh+row.carbon_eur_per_mwh-row.offer_eur_per_mwh) < 1e-8,
                    "Other non-RES carbon mismatch")
            yield row.offer, row.offer_eur_per_mwh, None, row.carbon_eur_per_mwh, None, row.emissions_t_co2_per_mwh


def costs_by_phase(meta, output):
    audit_tyndp_commodities(RAW, output/"commodities", supply_root=CASE)
    result = {}
    for label, profile in meta["profiles"].items():
        costs = profile[PRICE]
        year = int(label)
        rows = list(planning(year) if year in YEARS else bridge(year, costs))
        ids = {r[0] for r in rows}
        require(len(ids) == len(rows) and all(abs(costs[r[0]]-r[1]) < 1e-8 and np.isfinite(r[-1]) and r[-1] >= 0
                                               for r in rows), "Different thermal offers")
        frame = pd.DataFrame(rows, columns=["offer", "cost", "fuel", "carbon", "variable_om", "tonnes_per_mwh"])
        result[year] = frame.set_index("offer", verify_integrity=True).reindex(meta["market"]["offers"])
    return result
