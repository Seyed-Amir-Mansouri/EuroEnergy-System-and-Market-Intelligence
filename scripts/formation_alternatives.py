"""Implement the registered historical offer and transfer alternatives, with no price fitting."""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.planning_window_audit import ORIGINAL
from euroenergy.replay_integrity import _observations
from euroenergy.sources import _sha256, market_folder
from euroenergy.zonal_inputs import read_zonal_archive
from scripts.formation_inputs import BASE, WEEKS
from scripts.formation_plan import registered
from scripts.register_validation import design
from scripts.validation_controls import development_window
from scripts.verify_foundation import require


NO_REGISTRIES = {"may": "italian", "summer_trade": "external", "august": "nordic"}
NO_FOLDERS = {"august": "no-retry-1", "summer_trade": "no-retry-2"}


def prior_inputs(joint, archive, root=Path("data"), base=BASE):
    """Call after verification of the full G01 base sources by formation_panel.measurements."""
    r = joint
    require(r.week in WEEKS and r.case == "joint" and r.fingerprint == archive.comparison_sha256,
            "Wrong historical case")
    first, last = development_window(r.summary["calibration_start"], r.summary["start"], design())
    clock = pd.date_range(first, last, freq="15min", inclusive="left", name="utc_start")
    require(len(clock) == 672 and last == r.clock[0], "Calibration overlaps replay or has wrong length")
    window = r.week
    if window == "march":
        file = base/"market-geography/audited-march-2026/joint/native_prices.csv"
        registry = root/"norway-market-march-2026.json"
        folder = root/"raw/entsoe/norway-20260316-20260330"
    else:
        file = base/ORIGINAL[window][0]/window/"joint/native_prices.csv"
        suffix = NO_REGISTRIES.get(window)
        source = (suffix+"-" if suffix else "")+"independent-2026"
        registry = root/"local"/source/window/"NO.json"
        folder = root/"raw/nordic-independent"/window/NO_FOLDERS.get(window, "no")
    require(_sha256(file) == r.comparison["results"]["joint"]["sha256"]["native_prices.csv"],
            "Changed calibration prices")
    prices = pd.read_csv(file, parse_dates=["utc_start", "utc_end"])
    zones = [f"NO{i}" for i in range(1, 6)]
    chosen = prices.loc[prices.area.isin(zones) & prices.utc_start.isin(clock)]
    require(len(chosen) == 672*5 and (chosen.utc_end-chosen.utc_start).eq(pd.Timedelta(minutes=15)).all()
            and chosen.unit.eq("EUR/MWh").all() and chosen.native_minutes.eq(15).all(),
            "Invalid water value reference")
    prior = chosen.pivot(index="utc_start", columns="area", values="value").loc[clock, zones]
    require(np.isfinite(prior).all().all(), "Missing prior prices")
    reconstruction = r.summary["zonal_reconstruction"]
    require(_sha256(registry) == reconstruction["registry_sha256"]
            and _sha256(folder/"source-receipt.json") == reconstruction["source_receipt_sha256"],
            "Different hydro calibration archive")
    actual, _, evidence = read_zonal_archive(registry, folder, clock)
    require(set(actual) == set(zones) and all(evidence[k] == reconstruction[k]
            for k in ("registry_sha256", "source_receipt_sha256")), "Different Norwegian reconstruction")
    hydro = pd.DataFrame({z: actual[z].B12 for z in zones}, index=clock)
    countries = set(r.offers.loc[r.offers.fuel.isin(registered()["alternatives"]["baseload"]["fuels"]), "country"])
    market = market_folder(root, first.strftime("%Y-%m-%dT%H:%MZ"),
                           (last+pd.Timedelta(days=7)).strftime("%Y-%m-%dT%H:%MZ"))
    generation = _observations(market, countries, clock)
    require(prior.index.equals(clock) and hydro.index.equals(clock) and generation.index.equals(clock),
            "Calibration periods differ")
    return prior, hydro, generation


def reservoir_curve(production, prices, capacity, config):
    require(np.isfinite(production).all() and np.isfinite(prices).all() and min(production) >= 0
            and max(production) <= capacity and len(production) == len(prices), "Invalid reservoir history")
    edges = [0., *np.quantile(production, config["mw_quantiles"]), capacity]
    bids = np.quantile(prices, config["price_quantiles"])
    bids[0] = min(config["first_ceiling"], bids[0])
    return [(float(q), float(p)) for q, p in zip(np.diff(edges), bids, strict=True) if q > 0]


def gas_bids(config, inputs, week):
    row = inputs["weeks"][week]
    days = list(row["gas"]["index_eur_per_mwh"].values())
    events = list(row["carbon_auctions"].values())
    require(len(days) == 6 and len(events) == row["auction_count"] > 0 and
            all(e["tonnes"] > 0 for e in events), "Missing gas or auction observations")
    fuel = float(np.mean(days))/config["ncv_to_gcv"]
    carbon = sum(e["tonnes"]*e["price_eur_per_tco2"] for e in events)/sum(e["tonnes"] for e in events)
    bids = []
    for tech in config["technologies"]:
        item = inputs["technology"][tech]
        cost = (fuel+carbon*.0036*item["kg_co2_per_net_gj"])/item["efficiency_ncv"]
        bids.append(cost+item["vom_reference_eur_per_mwh"])
    require(np.isfinite(bids).all() and min(config["shares"]) > 0
            and abs(sum(config["shares"])-1) < 1e-12, "Invalid thermal curve")
    return list(zip(config["shares"], bids, strict=True))


def baseload_quantities(offers, capacity, history, config):
    """Allocate the lagged national lower decile across the corresponding offers each quarter."""
    result = np.zeros_like(capacity)
    skipped = []
    chosen = offers.fuel.isin(config["fuels"])
    for key, group in offers.loc[chosen].groupby(["country", "fuel"]):
        if key not in history or not np.isfinite(history[key]).all() or history[key].min() < 0:
            skipped.append("/".join(key))
            continue
        target = history[key].quantile(config["quantile"])
        columns = offers.index.get_indexer(group.index)
        total = capacity[:, columns].sum(axis=1)
        ratio = np.divide(target, total, out=np.zeros_like(total), where=total > 0)
        result[:, columns] = capacity[:, columns]*np.minimum(1, ratio[:, None])
    return result, skipped


def change(joint, names, prior, commodities):
    plan = registered()
    require(joint.case == "joint" and joint.week in WEEKS and names in plan["experiments"] and names,
            "Unregistered development experiment")
    specs = plan["alternatives"]
    r, v = joint, joint.values
    lower, upper = v["lower_mw"].copy(), v["upper_mw"].copy()
    capacities, prices = v["available_mw"].copy(), v["price"].copy()
    note = {"configuration_sha256": plan["configuration_sha256"]["+".join(names)]}
    extra = []
    history, hydro, earlier = prior
    for name in names:
        spec = specs[name]
        if name == "belt":
            k = r.links.index.get_loc(spec["link"])
            require(not r.links.iloc[k].fixed_trade and (lower[:, k] == -spec["old_mw"]).all()
                    and (upper[:, k] == spec["old_mw"]).all(), "Unexpected transfer proxy")
            lower[:, k], upper[:, k] = -spec["new_mw"], spec["new_mw"]
        elif name == "renewable":
            columns = r.offers.fuel.isin(spec["fuels"]).to_numpy()
            capacities[:, columns] *= spec["factor"]
            note["additional_availability_mwh"] = float((capacities-v["available_mw"]).sum()/4)
        elif name == "baseload":
            quantities, missing = baseload_quantities(r.offers, capacities, earlier, spec)
            note.update(skipped=missing, baseload_tranche_mwh=float(quantities.sum()/4))
            for k in np.flatnonzero(quantities.max(axis=0) > 0):
                capacities[:, k] -= quantities[:, k]
                extra.append((k, quantities[:, k], spec["price"]))
        elif name in ("water_blocks", "water_median"):
            for zone in history:
                k = r.offers.index.get_loc(f"{zone}/B12")
                require(r.offers.iloc[k].fuel == "Hydro water reservoir" and np.ptp(capacities[:, k]) == 0,
                        "Unexpected reservoir offer")
                if name == "water_median":
                    prices[:, k] = history[zone].median()
                else:
                    curve = reservoir_curve(hydro[zone], history[zone], capacities[0, k], spec)
                    capacities[:, k], prices[:, k] = curve[0]
                    extra.extend((k, mw, bid) for mw, bid in curve[1:])
        elif name in ("gas_single", "gas_blocks"):
            bids = gas_bids(spec, commodities, r.week)
            selected = r.offers.fuel.eq("Fossil gas") & r.offers.country.isin(spec["countries"])
            note["thermal_offers"] = int(selected.sum())
            for k in np.flatnonzero(selected):
                extra.extend((k, v["available_mw"][:, k]*share, bid) for share, bid in bids[1:])
                capacities[:, k] *= bids[0][0]
                prices[:, k] = bids[0][1]
        else:
            raise ValueError(f"Unknown module {name}")
    offers = r.offers
    if extra:
        indices, widths, bids = zip(*extra, strict=True)
        other = r.offers.iloc[list(indices)].copy()
        other.index = pd.Index([f"{label}/g02-{i}" for i, label in enumerate(other.index)], name="offer")
        offers = pd.concat([r.offers, other], verify_integrity=True)
        shape = (len(r.clock), len(extra))
        additional = np.column_stack([np.broadcast_to(col, shape[0]) for col in widths])
        capacities = np.column_stack((capacities, additional))
        prices = np.column_stack((prices, np.broadcast_to(bids, shape)))
        # Every split must conserve the original offer at each native quarter.
        total = capacities[:, :len(r.offers)].copy()
        np.add.at(total.T, list(indices), additional.T)
        require(np.allclose(total, v["available_mw"], atol=1e-7, rtol=0), "Offer split changed capacity")
    require((capacities >= 0).all() and np.isfinite(prices).all(), "Invalid offer segments")
    fixed = r.links.fixed_trade.to_numpy()
    require(np.array_equal(lower[:, fixed], v["lower_mw"][:, fixed]) and
            np.array_equal(upper[:, fixed], v["upper_mw"][:, fixed]), "Changed fixed transfer")
    inputs = dict(demand_mw=v["demand_mw"], available_mw=capacities, price=prices, lower_mw=lower, upper_mw=upper)
    return replace(r, offers=offers, values=inputs), note
