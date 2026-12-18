"""Generate the registered G02 v2 historical inputs. This module never clears a market."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.replay_integrity import _observations
from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256, market_folder
from euroenergy.zonal_inputs import read_zonal_archive
from euroenergy.zonal_replay import FUELS
from scripts.formation_alternatives import baseload_quantities, gas_bids
from scripts.formation_commodities import COMMON, gas, technology, windows
from scripts.formation_dependencies import paths
from scripts.formation_development import signature
from scripts.formation_inputs import BASE, WEEKS, load
from scripts.formation_panel import measurements
from scripts.formation_plan import registered as original_plan
from scripts.formation_reproduction import historical_inputs
from scripts.formation_v2_plan import ORIGINAL
from scripts.verify_foundation import require


THERMAL = ("Fossil gas", "Fossil hard coal")
LIGNITE = "Fossil brown coal / lignite"
FIELDS = ("price", "available_mw", "demand_mw", "lower_mw", "upper_mw")
# No equivalent native replacements or licensed coal history were admitted.
EXCLUDED = {
    "dk_generation": "No verified equivalent area-quarter generation. Settlement is hourly.",
    "demand": "No original replacements for all interpolated national loads.",
    "coal": "No permitted historical API 2 ARA daily assessment series and paired ECB fixings.",
    "gas_coal": "Missing coal leg. Gas is separately diagnostic.",
}
GAS_CASES = ("gas", "gas_no_carbon", "gas_old")


def reference_coal(root):
    from openpyxl import load_workbook

    book = root/"tyndp-2026/PEMMDB_CommonData.xlsx"
    require(_sha256(book) == COMMON, "Wrong TYNDP assumptions")
    with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
        rows = wb["Common Data"].iter_rows(min_row=9, max_row=35, max_col=8, values_only=True)
        row, = [r for r in rows if r[2:4] == ("Hard coal", "old 2")]
    efficiency, emission, variable = map(float, row[5:8])
    require((efficiency, emission, variable) == (.40, 94., 3.3), "Changed coal reference")
    return dict(efficiency_ncv=efficiency, kg_co2_per_net_gj=emission, vom_reference_eur_per_mwh=variable)


def fuel_cost(fuel_ncv, allowance, tech):
    efficiency = tech["efficiency_ncv"]
    factor, vom = tech["kg_co2_per_net_gj"], tech["vom_reference_eur_per_mwh"]
    require(0 < efficiency <= 1 and factor > 0 and allowance >= 0 and
            np.isfinite([fuel_ncv, allowance, factor, vom]).all(), "Invalid thermal inputs")
    return (fuel_ncv + allowance*.0036*factor)/efficiency + vom


def thermal(week, costs, coal):
    """Report a thermal break-even threshold only. No unobserved coal bid is generated."""
    bid = original_plan()["alternatives"]["gas_single"]
    row = costs["weeks"][week]
    events = list(row["carbon_auctions"].values())
    require(len(events) == row["auction_count"] > 0 and
            all(r["tonnes"] > 0 and r["contract"] == "T3PA" for r in events), "Invalid auction set")
    carbon = sum(r["tonnes"]*r["price_eur_per_tco2"] for r in events)/sum(r["tonnes"] for r in events)
    fuel = float(np.mean(list(row["gas"]["index_eur_per_mwh"].values())))/bid["ncv_to_gcv"]
    now, old = (costs["technology"][k] for k in ("CCGT present 1", "CCGT old 2"))
    require((now["efficiency_ncv"], old["efficiency_ncv"]) == (.56, .48) and
            old == dict(now, efficiency_ncv=.48), "Older CCGT must change efficiency alone")
    prices = dict(gas=fuel_cost(fuel, carbon, now), gas_no_carbon=fuel_cost(fuel, 0., now),
                  gas_old=fuel_cost(fuel, carbon, old))
    require(abs(prices["gas"]-gas_bids(bid, costs, week)[0][1]) < 1e-10, "Historical SRMC mismatch")
    threshold = ((prices["gas"]-coal["vom_reference_eur_per_mwh"])*coal["efficiency_ncv"]
                 - carbon*.0036*coal["kg_co2_per_net_gj"])
    require(abs(fuel_cost(threshold, carbon, coal)-prices["gas"]) < 1e-10, "Coal parity failed")
    return dict(bid_eur_per_mwh=prices, gas_eur_per_mwh_ncv=fuel, allowance_eur_per_tonne=carbon,
                coal_parity_eur_per_mwh_ncv=threshold, coal_parity_eur_per_tonne=threshold*6.978)


def cost_inputs(plan, root=Path("data/raw")):
    """Use only the original filtered local extract and exact gas receipts, never annual prices."""
    costs = verified(ORIGINAL/"commodities-02.json", plan["evidence"]["cost_extract"])
    require(costs["use"] == "local_historical_input_audit_only" and not costs["forecast_eligible"]
            and not costs["trial_eligible"] and set(costs["weeks"]) == set(WEEKS)
            and costs["technology_source_sha256"] == COMMON and costs["technology"] == technology(root),
            "Wrong scope or thermal reference")
    coal = reference_coal(root)
    records = {}
    for key, days in windows().items():
        row = costs["weeks"][key]
        dates = list(map(str, days))
        events = row["carbon_auctions"]
        require(row["gas"] == gas(root, key, days) and dates == sorted(row["gas"]["index_eur_per_mwh"])
                and dates == sorted([*events, *row["carbon_dates_without_event"]])
                and all(v["time_as_reported"][:10] == d for d, v in events.items()),
                "Unmatched fuel date, gas receipt or auction")
        records[key] = dict(gas_days=dates, gas_capture_utc=row["gas"]["captured_utc"],
                            gas_receipt=row["gas"]["receipt_sha256"], auction_dates=sorted(events),
                            no_auction=row["carbon_dates_without_event"], missing_coal_weekdays=dates[:5],
                            **thermal(key, costs, coal))
    return dict(weeks=records, coal=coal, gas=costs["technology"], rights=costs["rights"],
                cost_extract_sha256=plan["evidence"]["cost_extract"], eex_source_sha256=costs["eex_source_sha256"],
                eex_receipt_sha256=costs["eex_receipt_sha256"], technology_sha256=COMMON,
                forecast_eligible=False, trial_eligible=False, observed_coal=False)


def historical_prior(joint, root):
    """Read only the seven calibration days in the already verified G01 archive."""
    before = joint.clock-pd.Timedelta(days=7)
    require(before[0] == pd.Timestamp(joint.summary["calibration_start"]) and len(before) == 672,
            "Unmatched offer history")
    first, end = [t.strftime("%Y-%m-%dT%H:%MZ") for t in (before[0], joint.clock[-1]+pd.Timedelta(minutes=15))]
    archive = market_folder(root, first, end)
    require(_sha256(archive/"sources.json") == joint.summary["market_input_manifest_sha256"],
            "Unmatched prior manifest")
    fuels = [*THERMAL, LIGNITE, *original_plan()["alternatives"]["baseload"]["fuels"]]
    countries = set(joint.offers.loc[joint.offers.fuel.isin(fuels), "country"])
    prior = _observations(archive, countries, before)
    # Norway has zonal B04/B05 peaks instead of a split national peak.
    registry, archives, _ = paths(root, joint.week)
    source = joint.summary["zonal_reconstruction"]
    require(source["registry"]["country"] == "NO" and _sha256(registry["NO"]) == source["registry_sha256"]
            and _sha256(archives["NO"]/"source-receipt.json") == source["source_receipt_sha256"],
            "Unexpected NO registration")
    norway, _, _ = read_zonal_archive(registry["NO"], archives["NO"], before)
    require(prior.index.equals(before) and all(f.index.equals(before) for f in norway.values()), "Wrong prior")
    return prior, norway


def verify_peaks(joint, prior, norway):
    """Verify every existing thermal profile, including partial calibration histories."""
    selected = joint.offers.fuel.isin(THERMAL)
    records = {}
    for (country, fuel), offers in joint.offers[selected].groupby(["country", "fuel"]):
        def check(name, group, history):
            values = joint.values["available_mw"][:, joint.offers.index.get_indexer(group.index)].sum(axis=1)
            peak = float(history.max())
            require(len(history) == 672 and history.index.equals(joint.clock-pd.Timedelta(days=7))
                    and np.isfinite(peak) and peak > 0 and np.allclose(values, 1.1*peak, rtol=0, atol=1e-6),
                    f"Unverified capacity proxy {name}")
            records[name] = dict(peak_mw=peak, quarters_missing=int(history.isna().sum()), offers=len(group))

        if country == "NO":
            for label, offer in offers.iterrows():
                code = label.split("/")[1]
                require(FUELS[code] == fuel, "Mismatched Norwegian fuel")
                check(label, offers.loc[[label]], norway[offer.area][code])
        else:
            check(f"{country}/{fuel}", offers, prior[country, fuel])
    require(sum(v["offers"] for v in records.values()) == selected.sum() > 0, "Empty or unmatched thermal group")
    return records


def split_tranche(inputs, prior):
    rule = original_plan()["alternatives"]["baseload"]
    spec = dict(rule, fuels=[*rule["fuels"], LIGNITE])
    capacity = inputs.values["available_mw"]
    require(prior.index.equals(inputs.clock-pd.Timedelta(days=7)) and len(prior) == 672,
            "Non-prior tranche history")
    quantities, skipped = baseload_quantities(inputs.offers, capacity, prior, spec)
    chosen = np.flatnonzero(quantities.max(axis=0) > 0)
    require(len(chosen) > 0 and (capacity >= quantities).all() and (quantities >= 0).all(), "Invalid tranche")
    extra = inputs.offers.iloc[chosen].copy()
    extra.index = extra.index + "/g02-v2-low"
    offers = pd.concat([inputs.offers, extra], verify_integrity=True)
    residual = capacity-quantities
    require(np.allclose(residual+quantities, capacity, atol=1e-8, rtol=0), "Capacity changed in split")
    prices = np.column_stack((inputs.values["price"], np.full((len(capacity), len(chosen)), float(spec["price"]))))
    tables = dict(inputs.values, price=prices, available_mw=np.column_stack((residual, quantities[:, chosen])))
    return replace(inputs, offers=offers, values=tables), dict(skipped=skipped, segments=len(chosen),
                                                              tranche_mwh=float(quantities.sum()/4))


def westbound(inputs):
    k = inputs.links.index.get_loc("DK1--DK2")
    link = inputs.links.iloc[k]
    lower = inputs.values["lower_mw"].copy()
    require((link.origin, link.destination) == ("DK1", "DK2") and not link.fixed_trade
            and (lower[:, k] == -180).all() and (inputs.values["upper_mw"][:, k] == 180).all(),
            "Invalid directional link")
    lower[:, k] = -600.
    return replace(inputs, values=dict(inputs.values, lower_mw=lower))


def without_outputs(replay):
    return replace(replay, values={k: replay.values[k] for k in FIELDS}, actual=None, simulated=None)


def make_cases(joint, prior, reservoir, thermal_inputs, plan):
    base = without_outputs(joint)
    cases = {"reservoir": reservoir}
    for key in ("low_tranche", "reservoir_low"):
        origin = reservoir if "reservoir" in plan["experiments"][key] else base
        cases[key], note = split_tranche(origin, prior)
    cases.update(westbound=westbound(base), reservoir_westbound=westbound(reservoir))
    available = base.values["available_mw"].copy()
    available[:, base.offers.fuel.isin(THERMAL).to_numpy()] /= 1.1
    cases["peak_only"] = replace(base, values=dict(base.values, available_mw=available))
    eligible = original_plan()["alternatives"]["gas_single"]["countries"]
    gas = base.offers.fuel.eq("Fossil gas") & base.offers.country.isin(eligible)
    require(gas.any(), "No gas offers")
    for case in GAS_CASES:
        price = base.values["price"].copy()
        price[:, gas.to_numpy()] = thermal_inputs["bid_eur_per_mwh"][case]
        cases[case] = replace(base, values=dict(base.values, price=price))
    require(set(cases) == set(plan["experiments"])-set(EXCLUDED), "Unregistered case or case missing")
    for case, candidate in cases.items():
        fixed = base.links.fixed_trade.to_numpy()
        require(candidate.actual is None and candidate.simulated is None and set(candidate.values) == set(FIELDS)
                and np.array_equal(candidate.values["demand_mw"], base.values["demand_mw"])
                and np.array_equal(candidate.values["upper_mw"], base.values["upper_mw"])
                and np.array_equal(candidate.values["lower_mw"][:, fixed], base.values["lower_mw"][:, fixed])
                and all(np.isfinite(v).all() for v in candidate.values.values()), f"Unpaired inputs for {case}")
    return cases, dict(gas_offers=int(gas.sum()), low_tranche=note)


def assemble(key, plan, proof, costs, original, root=Path("data")):
    require(key in WEEKS, "Unregistered week")
    national, joint = (load(key, role) for role in ("national-eur", "joint"))
    row = proof["windows"][key]
    require(national.clock.equals(joint.clock) and national.fingerprint == joint.fingerprint == row["comparison_sha256"]
            and joint.summary["market_input_manifest_sha256"] == row["manifest_sha256"]
            and np.array_equal(national.actual, joint.actual) and np.array_equal(national.clean, joint.clean),
            "Unpaired control panel")
    obs = measurements(joint, root, BASE)
    prior, norway = historical_prior(joint, root)
    peaks = verify_peaks(joint, prior, norway)
    reservoir, lineage = historical_inputs(joint, BASE)
    cases, notes = make_cases(joint, prior, reservoir, costs["weeks"][key], plan)
    models = dict(national=national, joint=joint, **cases)
    fingerprints = {role: signature(r) for role, r in models.items()}
    for role, old in {"national": "national-eur", "joint": "joint", "reservoir": "water_median",
                      "gas": "gas_single"}.items():
        require(fingerprints[role] == original[key][old]["input_sha256"], f"Different {role} inputs")
    return models, obs, dict(input_sha256=fingerprints, thermal_peaks=peaks, prior_hydro=lineage, **notes)
