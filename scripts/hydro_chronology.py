"""Reconcile both chronological runs in native quarters before any G04 decision."""

from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
from math import fsum
from zipfile import ZipFile

import numpy as np

from euroenergy.sources import _sha256
from scripts.hydro_comparison import attribute
from scripts.hydro_dispatch import committed
from scripts.hydro_episodes import hard_fingerprint
from scripts.hydro_floor import FLOOR, verify_floor
from scripts.hydro_ledger import STEP, TOL, check, require
from scripts.hydro_reference import ARCHIVE, HARD, calendar, samples, summarize
from scripts.hydro_transport import simultaneous


BOUND = ("unlimited_at_power", "directed_at_power", "unlimited_at_usable_stock", "directed_at_usable_stock")


def window(archive, number, length, book):
    with np.load(BytesIO(archive.read(f"windows/{number}.npz")), allow_pickle=False) as raw:
        require(len(raw.files) == len(set(raw.files)), "Duplicate quarter field")
        block = {k: raw[k] for k in ("initial_mwh", *book.widths)}
    require(block["initial_mwh"].shape == (len(book.names),) and all(
        block[k].shape == (length, width) for k, width in book.widths.items()), "Incomplete physical window")
    return block


def match(old, new, common, efficiency):
    """Match the entire solve input, including unscored lookahead."""
    for k in HARD:
        if k != FLOOR:
            require(np.array_equal(old[k], new[k]), f"Different physical input {k}")
    x = verify_floor(common, old, efficiency)
    y = verify_floor(common, new, efficiency)
    delta = new[FLOOR][:96]-old[FLOOR][:96]
    return dict(control_max_mwh=x, challenge_max_mwh=y,
                higher_store_quarters=int(np.count_nonzero(delta > 0)),
                lower_store_quarters=int(np.count_nonzero(delta < 0)),
                largest_increase_mwh=float(delta.max(initial=0.)),
                largest_decrease_mwh=float((-delta).max(initial=0.)))


def bound_totals(by_quarter, lost):
    """A nested screen and the reverse order as a sensitivity check, in physical MWh."""
    free, routed, usable, both = [float(fsum(col)*STEP) for col in by_quarter.T]
    check("bound totals", -free, free-routed, free-usable, routed-both, usable-both, both-lost)
    return dict(zip(BOUND, [free, routed, usable, both], strict=True)) | dict(
        transmission_at_rated_mwh=routed-free, transmission_given_stock_mwh=both-usable,
        stock_given_network_mwh=both-routed, stock_unconstrained_mwh=usable-free, residual_mwh=lost-both)


def write_arrays(root, name, **arrays):
    path = root/(name+".npz")
    with path.open("xb") as file:
        np.savez_compressed(file, **arrays)
    return {path.name: _sha256(path)}


def linked_report(book, per_store, per_area, duration, dates, baseline):
    report = summarize(per_area, per_store, book, duration, dates)
    ledgers = report["areas"]
    for area, fields in ledgers.items():
        check("regional change", abs(fields["unmet_mwh"]-baseline["areas"][area]["unmet_mwh"]
                                     -fields["higher_unmet_mwh"]-fields["lower_unmet_mwh"]))
        for direction in ("higher", "lower"):
            parts = [fields[f"{direction}_{k}_mwh"] for k in ("generation", "imports", "release", "pumping")]
            check("regional physical explanation", abs(fsum(parts)-fields[f"{direction}_unmet_mwh"]))
    return report


def scan(root, plan, book, floor, rows, baseline, output):
    calendar(rows, plan)
    days = len(rows)
    previous = None
    worst, rounding = {}, {}
    hard, original = sha256(), sha256()
    duration = np.zeros(days)
    peak = np.zeros(days)
    bounds = {k: np.zeros((days*96, 4)) for k in ("control", "challenge")}
    with ZipFile(ARCHIVE/"scenario_windows.zip") as old, ZipFile(root/"dispatch"/"scenario_windows.zip") as new:
        for arc in (old, new):
            require(len(arc.infolist()) == len(set(arc.namelist())) == days, "Unmatched archive")
        for d in range(days):
            n = 192 if d+1 < days else 96
            control = window(old, d+1, n, book)
            candidate = window(new, d+1, n, book)
            if d == 0:
                require(np.array_equal(control["initial_mwh"], candidate["initial_mwh"]), "Changed initial water")
            offset = 96*d
            try:
                changes = match(control, candidate, floor[offset:offset+n], book.charge_efficiency)
                for k, v in changes.items():
                    rounding[k] = (rounding.get(k, 0)+v if k.endswith("_quarters") else max(rounding.get(k, 0.), v))
                ref, q = committed(control), committed(candidate)
                hard_fingerprint(hard, q)
                hard_fingerprint(original, ref)
                water, area, errors = book.account(q, previous)
                attribution, errors["attribution_mw"] = attribute(book, ref, q)
                area.update(attribution)
                for tag, block in (("control", ref), ("challenge", q)):
                    bounds[tag][offset:offset+96] = simultaneous(book, block)
            except ValueError as exc:
                raise ValueError(f"{rows[d][0]}: {exc}") from exc
            if d == 0:
                per_store = samples(days, book.names, water)
                per_area = samples(days, book.areas, area)
            for target, values in ((per_store, water), (per_area, area)):
                for key, row in values.items():
                    target[key][d] = row
            total = q["unserved"].sum(axis=1)
            duration[d] = STEP*(total > TOL).sum()
            peak[d] = total.max()
            previous = q["energy"][-1].copy()
            for key, value in errors.items():
                worst[key] = max(worst.get(key, 0.), value)
            if (d+1) % 500 == 0:
                print("Verified", d+1, "of", days, "matched days", flush=True)

    require(original.hexdigest() == baseline["hard_inputs_sha256"], "Wrong source inputs")
    dates = [datetime.fromisoformat(row[0])+timedelta(hours=1) for row in rows]
    report = linked_report(book, per_store, per_area, duration, dates, baseline)
    totals = {k: bound_totals(v, (baseline if k == "control" else report)["unserved_mwh"]) for k, v in bounds.items()}
    stamps = np.array([r[0] for r in rows])
    exports = write_arrays(output, "water", start_utc=stamps, identifiers=np.array(book.names), **per_store)
    exports.update(write_arrays(output, "energy", start_utc=stamps, identifiers=np.array(book.areas), **per_area))
    exports.update(write_arrays(output, "network", start_utc=stamps, system_hours=duration, peak_mw=peak,
                                identifiers=np.array(BOUND), **bounds))
    report.update(exports=exports, errors=worst, roundoff=rounding, hard_inputs_sha256=hard.hexdigest(),
                  control_hard_inputs_sha256=original.hexdigest(), peak_mw=float(peak.max()),
                  simultaneous_bound_mwh=totals, quarters=days*96)
    return report
