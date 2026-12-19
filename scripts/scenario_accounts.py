"""Annual and quarter-hour planning ledgers in UTC, without resetting stores at year boundaries."""

import csv
from hashlib import sha256
from math import fsum
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.scenario_run import RESPONSE_TYPES
from euroenergy.validation_archive import write
from scripts.hydro_chronology import window
from scripts.hydro_dispatch import PRICE, committed
from scripts.hydro_episodes import hard_fingerprint, locked
from scripts.hydro_floor import FLOOR, read_floor, verify_floor
from scripts.hydro_ledger import STEP, TOL, check, require
from scripts.hydro_reference import HARD, calendar, evidence
from scripts.scenario_prices import analyse
from scripts.scenario_sources import FOSSIL_AND_NUCLEAR, costs_by_phase
from scripts.scenario_calibration import YEARS


FIELDS = ("price", "demand", "unserved", "imports", "import_headroom", "generation", "response",
          "charge", "discharge", "solar", "wind", "available_solar", "available_wind")
RENEWABLE = ("solar", "wind")


def ratio(total, volume):
    return float(total/volume) if volume > TOL else None


def summary(data):
    """Preserve signed demand. Represent unavailable capture prices as null."""
    lost = data["unserved"]
    served = data["generation"]+data["response"]+data["imports"]+data["discharge"]-data["charge"]
    residual = check("export balance", abs(served+lost-data["demand"]))
    result = {k+"_mwh": float(STEP*data[k].sum()) for k in FIELDS if k not in ("price", "import_headroom")}
    result.update(max_balance_mw=residual, shortage_hours=float((lost > TOL).sum()*STEP),
                  peak_shortage_mw=float(lost.max()), mean_price=float(data["price"].mean()),
                  negative_area_hours=float((data["price"] < 0).sum()*STEP))
    for k in RENEWABLE:
        unused = data["available_"+k]-data[k]
        check("renewable availability", -unused)
        revenue = float((data[k]*data["price"]).sum()*STEP)
        result[k+"_value_eur"] = revenue
        result[k+"_capture_eur_mwh"] = ratio(revenue, result[k+"_mwh"])
        result[k+"_unused_mwh"] = float(np.maximum(unused, 0).sum()*STEP)
    return result


def offer_summary(meta, year, cost_table, mw, available, interior, margins):
    keys = list(meta["market"]["offers"])
    profile = max(y for y in cost_table if y <= year)
    data = cost_table[profile].copy()
    require(list(data.index) == keys, "Offer order changed")
    data["technology"] = [meta["technology"][k] for k in keys]
    data["area"] = list(meta["market"]["offers"].values())
    data["profile"] = profile
    data["price_eur_per_mwh"] = [meta["profiles"][str(profile)][PRICE][k] for k in keys]
    data["dispatch_mwh"], data["available_mwh"] = mw, available
    data["interior_quarters"], data["at_area_price_quarters"] = interior, margins
    data["carbon_tonnes"] = data.tonnes_per_mwh*mw
    for component in ("fuel", "carbon", "variable_om"):
        data[component+"_eur"] = data[component]*mw
    expected = data.technology.isin(FOSSIL_AND_NUCLEAR | {"other non-RES"}) & (data.dispatch_mwh > TOL)
    require(data.loc[expected, "tonnes_per_mwh"].notna().all(), "Missing active unit emission factor")
    return data


class Annual:
    def __init__(self, clock, meta, book):
        self.clock, self.meta, self.book = clock, meta, book
        self.year = clock[0].year
        self.offset = 0
        self.area = {k: np.empty((len(clock), len(book.areas))) for k in FIELDS}
        self.ids = [book.areas.index(a) for a in meta["market"]["offers"].values()]
        self.keys = list(meta["market"]["offers"])
        self.tech = np.array([meta["technology"][k] for k in self.keys])
        self.response = np.isin(self.tech, RESPONSE_TYPES)
        self.dispatch, self.available, self.interior, self.margins = np.zeros((4, len(self.keys)))
        self.forward, self.reverse = np.zeros((2, book.incidence.shape[1]))
        self.inflows, self.release, self.pumping, self.spill = np.zeros((4, len(book.names)))

    def append(self, q, first, last):
        """A daily commitment beginning at 23 UTC can contribute to two annual ledgers."""
        rows = slice(first, last)
        target = slice(self.offset, self.offset+last-first)
        b = self.book
        if not self.offset:
            self.opening = (q["energy"][first-1] if first else q["initial_mwh"]).copy()
        self.closing = q["energy"][last-1].copy()
        for key in ("price", "demand", "unserved"):
            self.area[key][target] = q[key][rows]
        flows = q["exchange"][rows]
        imports = (b.incidence @ flows.T).T
        self.area["imports"][target] = imports
        self.area["import_headroom"][target] = (b.receiving @ q["upper"][rows].T -
                                                 b.sending @ q["lower"][rows].T).T-imports
        self.forward += STEP*np.maximum(flows, 0).sum(0)
        self.reverse += STEP*np.maximum(-flows, 0).sum(0)
        for key in ("charge", "discharge"):
            self.area[key][target] = (b.sites @ q[key][rows].T).T
        self.inflows += STEP*q["inflow_mw"][rows].sum(0)
        self.release += STEP*q["discharge"][rows].sum(0)/b.discharge_efficiency
        self.pumping += STEP*q["charge"][rows].sum(0)*b.charge_efficiency
        self.spill += q["spill"][rows].sum(0)
        generation, available = q["generation"][rows], q["available"][rows]
        self.dispatch += STEP*generation.sum(0)
        self.available += STEP*available.sum(0)
        prices = self.meta["profiles"][self._label][PRICE]
        bids = np.asarray([prices[k] for k in self.keys])
        partial = (generation > TOL) & (generation < available-TOL)
        self.interior += partial.sum(0)
        self.margins += (partial & (abs(q["price"][rows][:, self.ids]-bids) <= TOL)).sum(0)
        for key, keep in (("generation", ~self.response), ("response", self.response),
                          ("solar", self.tech == "solar"), ("wind", self.tech == "wind")):
            matrix = b.offers[:, keep]
            self.area[key][target] = (matrix @ generation[:, keep].T).T
            if key in RENEWABLE:
                self.area["available_"+key][target] = (matrix @ available[:, keep].T).T
        self.offset += last-first

    @property
    def _label(self):
        return str(max(int(k) for k in self.meta["profiles"] if int(k) <= self.year))

    def publish(self, root, costs, native, plan):
        require(self.offset == len(self.clock) and np.all(self.clock.year == self.year), "Incomplete physical year")
        folder = root/str(self.year)
        folder.mkdir(exist_ok=True)
        a = self.area
        book = self.book
        with (folder/"quarters.npz").open("xb") as f:
            np.savez_compressed(f, utc_seconds=self.clock.asi8//10**9, areas=np.array(book.areas), **a)
        report = summary(a)
        total = a["unserved"].sum(axis=1)
        report.update(quarters=self.offset, system_hours=float((total > TOL).sum()*STEP),
                      peak_system_mw=float(total.max()), first=self.clock[0].isoformat(),
                      end_exclusive=(self.clock[-1]+pd.Timedelta(minutes=15)).isoformat())
        regions = [dict(area=name, **summary({k: v[:, i] for k, v in a.items()}))
                   for i, name in enumerate(book.areas)]
        pd.DataFrame(regions).to_csv(folder/"areas.csv", index=False)
        costs_frame = offer_summary(self.meta, self.year, costs, self.dispatch, self.available,
                                    self.interior, self.margins)
        costs_frame.to_csv(folder/"offers.csv", index_label="offer")
        report["direct_carbon_tonnes"] = float(costs_frame.carbon_tonnes.sum())
        report["thermal_and_other_non_res_mwh"] = float(
            costs_frame.loc[costs_frame.tonnes_per_mwh.notna(), "dispatch_mwh"].sum())
        report["dispatch_by_technology_mwh"] = costs_frame.groupby("technology").dispatch_mwh.sum().to_dict()
        require(abs(self.dispatch.sum()-report["response_mwh"]-report["generation_mwh"]) < .001,
                "Dispatch aggregation does not match zonal supply")
        links = self.meta["market"]["corridors"]
        routes = pd.DataFrame(list(links.values()), columns=["from_area", "to_area"])
        routes.insert(0, "route", list(links))
        routes["forward_mwh"], routes["reverse_mwh"] = self.forward, self.reverse
        routes.to_csv(folder/"routes.csv", index=False)
        require(abs(report["imports_mwh"]) < .001 and np.allclose(
            book.incidence @ (self.forward-self.reverse), a["imports"].sum(0)*STEP, rtol=0, atol=.001),
            "Wrong route orientation or annual energy")
        stocks = pd.DataFrame(dict(store=book.names, opening_mwh=self.opening, inflow_mwh=self.inflows,
                                   pumped_mwh=self.pumping, released_mwh=self.release, spill_mwh=self.spill,
                                   closing_mwh=self.closing, discharge_efficiency=book.discharge_efficiency))
        require(abs(self.opening+self.inflows+self.pumping-self.release-self.spill-self.closing).max() < .001,
                "Annual storage account does not close")
        stocks.to_csv(folder/"storage.csv", index=False)
        if self.year in YEARS:
            report["anchor"] = analyse(self.year, self.clock, book.areas, a, plan, folder, native[self.year])
        write(folder/"annual.json", report)
        return report


def scan(archive, book, meta, plan, native, output):
    g04, review, _, _ = evidence()
    floor = read_floor("reserve-01", locked()["reserve_sha256"], review, book)
    with (archive/"window_index.csv").open(newline="", encoding="utf-8") as index:
        reader = csv.reader(index)
        require(next(reader) == ["utc_start", "intervals", "window"], "Different commitment index")
        days = list(reader)
    calendar(days, g04)
    costs = costs_by_phase(meta, output)
    clock = pd.date_range(plan["start"], plan["end_exclusive"], freq="15min", inclusive="left")
    require(len(clock) == plan["quarters"] == 96*len(days) and
            all(p["from_utc"] == f"{p['profiles_by_month'][0]}-01-01T00:00Z" and
                len(set(p["profiles_by_month"])) == 1 for p in meta["phases"]), "Unexpected phase dates")
    hard, comparable = sha256(), sha256()
    previous = current = None
    years, maximum = {}, {}
    with ZipFile(archive/"scenario_windows.zip") as arc:
        require(arc.namelist() == [f"windows/{n+1}.npz" for n in range(len(days))], "Missing or duplicate day")
        for day in range(len(days)):
            offset = 96*day
            n = 192 if day+1 < len(days) else 96
            full = window(arc, day+1, n, book)
            adjustment = verify_floor(floor[offset:offset+n], full, book.charge_efficiency)
            for k in HARD:
                if k != FLOOR:
                    comparable.update(full[k].astype("<f8", copy=False).tobytes())
            q = committed(full)
            hard_fingerprint(hard, q)
            _, _, errors = book.account(q, previous)
            errors["reserve_roundoff_mwh"] = adjustment
            for key, value in errors.items():
                maximum[key] = max(maximum.get(key, 0.), value)
            previous = q["energy"][-1].copy()
            i = 0
            while i < 96:
                if current is None:
                    year = clock[offset+i].year
                    stop = clock.searchsorted(pd.Timestamp(f"{year+1}-01-01", tz="UTC"))
                    current = Annual(clock[offset+i:stop], meta, book)
                end = min(i+len(current.clock)-current.offset, 96)
                current.append(q, i, end)
                if current.offset == len(current.clock):
                    years[str(current.year)] = current.publish(output, costs, native, plan)
                    print("Reconciled", current.year, day+1, "days", flush=True)
                    current = None
                i = end
    require(current is None and len(years) == 25 and sum(d["quarters"] for d in years.values()) == len(clock),
            "Incomplete annual panels")
    return dict(years=years, maximum=maximum, hard_sha256=hard.hexdigest(),
                full_lookahead_except_floor_sha256=comparable.hexdigest(),
                end_stock=dict(zip(book.names, previous.tolist(), strict=True)))
