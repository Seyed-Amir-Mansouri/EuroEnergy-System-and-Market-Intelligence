"""Prepare G04 soft stock and terminal water policies from daily planning balances only."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from time import perf_counter
from zipfile import ZipFile

import numpy as np
import pandas as pd
import scipy
from scipy.optimize import linprog

from euroenergy.chronological import ChronologicalMarket
from euroenergy.clearing import VALUE_OF_LOST_LOAD
from euroenergy.routing_inventory import verified
from euroenergy.scenario_run import _profile_clocks, _profiles, _scenario_market, _stores
from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.hydro_ledger import TOL, check, require
from scripts.hydro_reference import ARCHIVE, BASE, CASE, CONFIG, PIN, control, evidence


PLAN = Path("data/validation/hydro-guidance-v1.json")
SHA = "305dc8d91e95d3e5511a56448cfa94d2795e45181a5e991a3da11b91ded9d01e"
TARGET = CASE/"continuous-2050-nordic-seasonal-water-values/input-receipt.json"
TARGET_SHA = "0b6365465861d8002ecc606883b9044013d94a40c7d0accbf40668caf4512456"
ROOT = BASE/"g04/guidance-v1"
AVERAGE = ("demand", "available", "lower", "upper", "inflow_mw", "charge_limit_mw", "discharge_limit_mw")
CLOSING = ("minimum_energy_mwh", "maximum_energy_mwh")
PRICE = "offer_eur_per_mwh"


def limited_capacity(mw, hours):
    """Daily mean ceiling under a fractional daily activation budget, including a partial final day."""
    require(0 <= hours <= 24 and 0 < len(mw) <= 96 and np.isfinite(mw).all() and mw.min() >= 0,
            "Invalid daily response inputs")
    permitted = min(hours*4, len(mw))
    count = int(permitted)
    ranked = np.sort(mw)[::-1]
    total = ranked[:count].sum()
    if permitted > count:
        total += (permitted-count)*ranked[count]
    return total/96


def physical_days(archive, first, end, dates):
    """Reassemble calendar days from the 23:00 UTC commitment schedule, never overlapping lookahead."""
    def read(stamp):
        offset = (stamp-first)/pd.Timedelta(days=1)
        require(offset == int(offset) and 0 <= offset < (end-first).days, "Out-of-scope physical date")
        with np.load(BytesIO(archive.read(f"windows/{int(offset)+1}.npz")), allow_pickle=False) as raw:
            return {k: raw[k][:96].copy() for k in (*AVERAGE, *CLOSING, "energy")}

    prior = read(dates[0]-pd.Timedelta(hours=1))
    opening = prior["energy"][3].copy()
    for day in dates:
        following = day+pd.Timedelta(hours=23)
        if following == end:
            require(day == dates[-1], "Short day inside a year")
            yield opening, {key: value[4:] for key, value in prior.items()}
            return
        later = read(following)
        yield opening, {key: np.concatenate([prior[key][4:], later[key][:4]]) for key in prior}
        prior = later


def aggregate(config, optimizer, archive, review, label, year):
    dates = pd.date_range(f"{year}-01-01", f"{year}-12-31", tz="UTC")
    clock = pd.date_range(dates[0], periods=len(dates)*96, freq="15min")
    phases = [p for p in config["phases"] if pd.Timestamp(p["from_utc"]) <= dates[0]]
    require(phases[-1]["profiles_by_month"] == [label]*12, "Unmatched representative year")
    columns = optimizer.market.offers.index
    costs, = _profiles({label: {PRICE: config["profiles"][label][PRICE]}}, {PRICE: columns})[label]
    clocks = _profile_clocks(clock)
    require(not config.get("demand_response_max_daily_hours_by_profile"), "Unexpected discrete budget")
    budgets = {columns.get_loc(offer): hours for offer, hours in
               config["demand_response_max_daily_weighted_hours_by_profile"].get(label, {}).items()}
    output = {key: [] for key in (*AVERAGE, *CLOSING, "offer_price", "base_energy")}
    days = physical_days(archive, pd.Timestamp(review["start"]), pd.Timestamp(review["end_exclusive"]), dates)
    for i, (opening, data) in enumerate(days):
        available = data["available"]
        count = len(available)
        require(count == (92 if year == 2050 and i == len(dates)-1 else 96), "Incomplete UTC day")
        for key in AVERAGE:
            output[key].append(data[key].sum(axis=0)/96)
        for column, hours in budgets.items():
            output["available"][-1][column] = limited_capacity(available[:, column], hours)
        prices = np.column_stack([vector[clocks[len(vector)][96*i:96*i+count]] for vector in costs])
        total = available.sum(axis=0)
        output["offer_price"].append(np.divide((prices*available).sum(axis=0), total,
                                               out=prices.mean(axis=0), where=total > 0))
        for key in CLOSING:
            output[key].append(data[key][-1].copy())
        output["base_energy"].append(data["energy"][-1].copy())
    require(len(output["demand"]) == len(dates), "Missing daily data")
    return opening, {key: np.stack(values) for key, values in output.items()}


def solve(optimizer, arrays, initial, selected):
    """A daily approximation to guide scheduling. No daily dispatch is committed to the market."""
    n = len(arrays["demand"])
    first, size = optimizer.market_count, optimizer.storage_count
    offers, areas = optimizer.offer_count, optimizer.area_count
    charge = slice(first, first+size)
    release = slice(charge.stop, charge.stop+size)
    levels = slice(release.stop, release.stop+size)
    costs = np.zeros((n, optimizer.width))
    costs[:, :offers] = arrays["offer_price"] * 24
    costs[:, offers:offers+areas] = 24 * VALUE_OF_LOST_LOAD
    costs[:, charge] = costs[:, release] = 24*optimizer.cycling_cost
    costs[-1, levels] = -optimizer.retained_value
    low = np.zeros_like(costs)
    low[:, offers+areas:first] = arrays["lower"]
    low[:, levels] = arrays["minimum_energy_mwh"]
    high = np.column_stack((arrays["available"], np.maximum(arrays["demand"], 0.), arrays["upper"],
                            arrays["charge_limit_mw"], arrays["discharge_limit_mw"], arrays["maximum_energy_mwh"],
                            np.broadcast_to(optimizer.spill_limit, (n, size))))
    for col in selected:
        k = levels.start+col
        low[-1, k] = max(low[-1, k], arrays["base_energy"][-1, col])
    require((low <= high).all(), "Contradictory daily bounds")
    inflow = arrays["inflow_mw"]*24
    inflow[0] += initial
    rhs = np.r_[arrays["demand"].ravel(), inflow.ravel()]
    matrix = optimizer._matrix(n, 24.)
    bounds = np.column_stack((low.ravel(), high.ravel()))
    result = linprog(costs.ravel(), A_eq=matrix, b_eq=rhs, bounds=bounds, method="highs")
    require(result.success, f"Daily LP failed: {result.message}")
    residual = check("daily balance", abs(matrix @ result.x-rhs))
    excess = check("daily bounds", bounds[:, 0]-result.x, result.x-bounds[:, 1])
    solution = result.x.reshape(n, optimizer.width)
    marginal = -result.eqlin.marginals[n*areas:].reshape(n, size)
    require(np.isfinite(solution).all() and np.isfinite(marginal).all(), "Missing daily primal or dual")
    shortage = float(solution[:, offers:offers+areas].sum()*24)
    return solution[:, levels], marginal, dict(max_balance_error=residual, max_bound_error=excess,
                                              daily_screen_unserved_mwh=shortage)


def policy(energy, dual, floor, final_partial):
    require(len(energy) == len(dual) and len(energy) in (365, 366) and 0 < floor < VALUE_OF_LOST_LOAD
            and np.isfinite(energy).all() and np.isfinite(dual).all() and min(energy) >= -TOL, "Bad guidance")
    rates = np.clip(np.r_[dual[1:], floor], floor, VALUE_OF_LOST_LOAD)
    target = np.zeros((len(energy), 96))
    target[:, -1] = np.maximum(energy, 0)
    if final_partial:
        target[-1, -5] = target[-1, -1]
        target[-1, -1] = 0.
    return rates, target.ravel()


def prepare(optimizer, arrays, initial, names, year):
    columns = optimizer.stores.index.get_indexer(names)
    require((columns >= 0).all() and optimizer.stores.iloc[columns].kind.eq("reservoir").all(),
            "Invalid target series")
    stocks, dual, report = solve(optimizer, arrays, initial, columns)
    rates, targets, checks = [], [], {}
    for name, col in zip(names, columns, strict=True):
        water, target = policy(stocks[:, col], dual[:, col], optimizer.retained_value[col], year == 2050)
        rates.append(water)
        targets.append(target)
        checks[name] = dict(opening_mwh=float(initial[col]), min_end_mwh=float(arrays["base_energy"][-1, col]),
                            optimized_end_mwh=float(stocks[-1, col]), daily_screen_average_closing_mwh=float(stocks[:, col].mean()),
                            daily_marginal_min_median_max_eur_per_mwh=np.quantile(dual[:, col], [0, .5, 1]).tolist())
    report.update(year=year, days=len(stocks), reservoirs=checks)
    return np.array(rates), np.array(targets), report


def raw_receipt(path, expected):
    """Local source records use the original bytes, including CRLF, unlike Git text manifests."""
    data = path.read_bytes()
    require(sha256(data).hexdigest() == expected, "Different 2050 daily presolve receipt")
    return json.loads(data)


def match_2050(report, prior):
    require(report["reservoirs"].keys() == prior["reservoirs"].keys() and
            abs(report["daily_screen_unserved_mwh"]-prior["daily_screen_unserved_mwh"]) <= .001,
            "Different daily shortage or coverage")
    for store, fields in report["reservoirs"].items():
        for key, estimate in fields.items():
            require(np.allclose(estimate, prior["reservoirs"][store][key], atol=.001, rtol=0),
                    f"Disagreement with 2050 receipt for {store} {key}")


def run(name):
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,40}", name), "Unsafe folder name")
    plan = verified(PLAN, SHA)
    require(plan["reference_plan_sha256"] == PIN, "Unmatched reference")
    _, review, _, _ = evidence()
    folder = ROOT/name
    folder.mkdir(parents=True, exist_ok=False)
    started = perf_counter()
    code = [Path(__file__), Path("scripts/hydro_reference.py"), Path("scripts/hydro_ledger.py"),
            *(Path("euroenergy")/f"{s}.py" for s in ("chronological", "clearing", "scenario_run", "day_ahead"))]
    write(folder/"manifest.json", dict(plan=SHA, control=review["archive_sha256"], receipt=TARGET_SHA,
                                       numpy=np.__version__, pandas=pd.__version__, scipy=scipy.__version__,
                                       code={k.name: sha256(k.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                                             for k in code}))
    costs = dict(completed=False, phases={}, external_requests=0, purchases_eur=0)
    try:
        control(review)
        prior = raw_receipt(TARGET, TARGET_SHA)
        require(prior["control_config_sha256"] == review["scenario_sha256"]
                and prior["control_archive_sha256"] == review["archive_sha256"]
                and prior["control_index_sha256"] == review["index_sha256"], "Wrong source for 2050 guidance")
        config = json.loads(CONFIG.read_bytes())
        optimizer = ChronologicalMarket(_scenario_market(config, pd.Timestamp(review["start"])), _stores(config["storage"]))
        require(set(plan["years_by_profile"]) == set(config["profiles"]), "Missing planning phase")
        for profile in config["profiles"].values():
            for field in list(profile):
                if field != PRICE:
                    del profile[field]
        failed = []
        with ZipFile(ARCHIVE/"scenario_windows.zip") as archive:
            for label, year in reversed(list(plan["years_by_profile"].items())):
                before = perf_counter()
                try:
                    initial, inputs = aggregate(config, optimizer, archive, review, label, year)
                    names = plan["reservoirs"]
                    rates, targets, report = prepare(optimizer, inputs, initial, names, year)
                    path = folder/f"{label}.npz"
                    with path.open("xb") as f:
                        np.savez_compressed(f, stores=np.array(names), rates=rates, targets=targets)
                    report["sha256"] = _sha256(path)
                    write(folder/f"{label}.json", report)
                    if year == 2050:
                        match_2050(report, prior)
                except Exception as exc:
                    failed.append(label)
                    write(folder/f"{label}-failure.json", dict(error=str(exc), kind=type(exc).__name__))
                costs["phases"][label] = round(perf_counter()-before, 3)
                print(label, "failed" if label in failed else "prepared", costs["phases"][label], flush=True)
        require(not failed, f"Incomplete guidance {failed}")
        costs["completed"] = True
    except Exception as exc:
        costs["error"] = str(exc)
        raise
    finally:
        costs["seconds"] = round(perf_counter()-started, 3)
        write(folder/"costs.json", costs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    run(parser.parse_args().name)
