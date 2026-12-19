"""Describe prices and binding physical conditions on the already frozen G05 development panel."""

import argparse
from io import BytesIO
from pathlib import Path
from time import perf_counter
from zipfile import ZipFile

import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

from euroenergy.clearing import VALUE_OF_LOST_LOAD
from euroenergy.scenario_run import RESPONSE_TYPES
from euroenergy.sources import _sha256
from euroenergy.tyndp_kpi import _hourly_price_references
from euroenergy.validation_archive import write
from scripts.hydro_dispatch import PRICE, metadata
from scripts.hydro_episodes import fingerprint
from scripts.hydro_ledger import STEP, TOL, require
from scripts.scenario_calibration import CASE, YEARS, load
from scripts.scenario_prices import aggregate, matched_clock
from scripts.scenario_review import ANALYSIS, WORK, folder, freeze_inputs, identity


LOCK = Path("data/validation/scenario-price-states-v1.json")
LABELS = ("other", "active_storage", "generation_offer", "response_offer", "multiple_offer_types",
          "scarcity_price", "connected_shortage", "local_shortage", "aggregate_price")
FIELDS = ("price", "unserved", "generation", "available", "charge", "discharge", "exchange", "lower", "upper")


def design():
    return dict(schema_version=1, analysis=fingerprint(ANALYSIS), code=fingerprint(Path(__file__)),
                question="How much matched price error coincides with local or connected shortfalls and interior offers?",
                disclosure="Secondary diagnostic after original panels and prior G04 sensitivities. No candidate read, "
                           "selection, parameter change, causality or qualification. Same G05 sources, clocks and weights.",
                graph="Undirected price components require slack at both flow bounds and equal endpoint prices.",
                tolerance=TOL, priority_highest_first=list(reversed(LABELS)),
                meaning="Local unmet load first, then any shortage in a slack component. The scarcity-price category "
                        "uses EUR 4000/MWh. Offers inside both power limits must match price. Record generation and "
                        "response overlap explicitly. Active storage includes bound assets. Other includes ties, "
                        "inactive capacity and intertemporal effects. Keep national aggregate prices separate.",
                coverage="Each year and every matched price zone. Include zero EU weight zones with no weighted loss. "
                         "Reconcile all MWh and weighted absolute error to G05 before reporting. No row exclusions.",
                failure="Preserve costs and partial attempts. No effect on the primary rule or sample.")


def classify(price, edges, shortage, generation, response, storage):
    """Classify a single market quarter without attributing a unique marginal unit."""
    size = len(price)
    left, right = edges
    graph = csr_matrix((np.ones(len(left)), (left, right)), shape=(size, size))
    _, component = connected_components(graph, directed=False)
    def linked(mask):
        return np.bincount(component, weights=mask, minlength=size)[component] > 0

    gen, dsr = linked(generation), linked(response)
    code = np.zeros(size, dtype=np.int8)
    code[linked(storage)] = 1
    code[gen] = 2
    code[dsr] = 3
    code[dsr & gen] = 4
    code[abs(price-VALUE_OF_LOST_LOAD) <= TOL] = 5
    code[linked(shortage)] = 6
    code[shortage] = 7
    return code


def open_links(price, flow, lower, upper, edges):
    left, right = edges
    return ((flow-lower > TOL) & (upper-flow > TOL) &
            (abs(price[:, left]-price[:, right]) <= TOL))


def states(q, book, bids, offer_areas, dsr, edges):
    p, g = q["price"], q["generation"]
    interior = (g > TOL) & (q["available"]-g > TOL) & (abs(p[:, offer_areas]-bids) <= TOL)
    on_margin = (book.offers @ (interior & ~dsr).T).T > 0
    response = (book.offers @ (interior & dsr).T).T > 0
    active = (book.sites @ (q["discharge"]+q["charge"]).T).T > TOL
    slack = open_links(p, q["exchange"], q["lower"], q["upper"], edges)
    return np.stack([classify(p[i], edges[:, slack[i]], q["unserved"][i] > TOL,
                              on_margin[i], response[i], active[i]) for i in range(len(p))])


def year_codes(year, clock, meta, book, dispatch, price, opening):
    market = meta["market"]
    keys = list(market["offers"])
    bids = np.array([meta["profiles"][str(year)][PRICE][k] for k in keys])
    offer_areas = [book.areas.index(a) for a in market["offers"].values()]
    dsr = np.array([meta["technology"][k] in RESPONSE_TYPES for k in keys])
    edges = np.array([[book.areas.index(a), book.areas.index(b)] for a, b in market["corridors"].values()]).T
    codes = np.full(price.shape, -1, dtype=np.int8)
    offset = int((clock[0]-opening)/pd.Timedelta(minutes=15))
    with ZipFile(dispatch/"scenario_windows.zip") as archive:
        pos = 0
        while pos < len(clock):
            day, skip = divmod(pos+offset, 96)
            count = min(96-skip, len(clock)-pos)
            with np.load(BytesIO(archive.read(f"windows/{day+1}.npz")), allow_pickle=False) as raw:
                q = {k: raw[k][skip:skip+count] for k in FIELDS}
            require(np.array_equal(q["price"], price[pos:pos+count]), "Price export differs from source")
            codes[pos:pos+count] = states(q, book, bids, offer_areas, dsr, edges)
            pos += count
    require(codes.min() >= 0, "Incomplete state assignments")
    return codes


def measure(year, path, meta, book, dispatch, opening):
    section = path/str(year)
    anchor = load(section/"annual.json")["anchor"]
    with np.load(section/"quarters.npz", allow_pickle=False) as data:
        clock = pd.to_datetime(data["utc_seconds"], unit="s", utc=True)
        demand, p = data["demand"], data["price"]
        require(data["areas"].tolist() == book.areas, "Changed area order")
    mask = matched_clock(year, clock)
    codes = year_codes(year, clock, meta, book, dispatch, p, opening)
    mapping, ref, weights, _ = _hourly_price_references(CASE/f"official-hourly-{year}/official_hourly.npz",
                                                        year, book.areas, weather=anchor["weather"])
    rows = []
    for z, indices in mapping.items():
        obs = aggregate(p[:, indices][mask], demand[:, indices][mask])
        categories = codes[mask, indices[0]] if len(indices) == 1 else np.full(len(obs), 8)
        error = obs-np.repeat(ref[z], 4)[:len(obs)]
        weight = np.repeat(weights.get(z, np.zeros(8760)), 4)[:len(obs)]*STEP
        for code, label in enumerate(LABELS):
            use = categories == code
            rows.append(dict(year=year, zone=z, state=label, quarters=int(use.sum()), load_mwh=float(weight[use].sum()),
                             absolute_eur=float(abs(error[use]*weight[use]).sum()),
                             signed_eur=float((error[use]*weight[use]).sum()),
                             absolute_price_sum=float(abs(error[use]).sum())))
    frame = pd.DataFrame(rows)
    require(frame.quarters.sum() == anchor["quarters"]*anchor["price_zones"] and
            abs(frame.load_mwh.sum()-anchor["load_mwh"]) < .001 and
            abs(frame.absolute_eur.sum()/frame.load_mwh.sum()-anchor["mae"]) < 1e-7 and
            abs(frame.signed_eur.sum()/frame.load_mwh.sum()-anchor["bias"]) < 1e-7,
            "Unreconciled price states")
    return frame


def run(role, name, dispatch_name):
    start = perf_counter()
    path = folder(role, name)
    dest = WORK/"states"/role/name
    dest.mkdir(parents=True, exist_ok=False)
    timing = dict(completed=False, purchases_eur=0, external_requests=0)
    try:
        require(design() == load(LOCK), "Changed secondary study")
        plan, seal = freeze_inputs()
        require(seal == load(ANALYSIS), "Unverified sources")
        _, dispatch, book, _, _, files = identity(role, dispatch_name, plan)
        result = load(path/"record.json")
        require(result["original_files"] == files and result["lock"] == fingerprint(ANALYSIS) and
                load(path/"cost.json")["completed"], "Invalid primary reconstruction")
        meta = metadata()
        frames = []
        for year in YEARS:
            frames.append(measure(year, path, meta, book, dispatch, pd.Timestamp(plan["start"])))
            print("Classified", year, flush=True)
        table = dest/"states.csv"
        pd.concat(frames, ignore_index=True).to_csv(table, index=False)
        write(dest/"receipt.json", dict(lock=fingerprint(LOCK), record=_sha256(path/"record.json"),
                                        result=_sha256(table), role=role))
        timing["completed"] = True
    except Exception as exc:
        timing.update(error=str(exc), kind=type(exc).__name__)
        raise
    finally:
        write(dest/"cost.json", dict(timing, seconds=round(perf_counter()-start, 3)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=["register", "original", "stock"])
    parser.add_argument("--name", default="run-01")
    parser.add_argument("--dispatch", default="run-01")
    args = parser.parse_args()
    if args.role == "register":
        write(LOCK, design())
    else:
        run(args.role, args.name, args.dispatch)
