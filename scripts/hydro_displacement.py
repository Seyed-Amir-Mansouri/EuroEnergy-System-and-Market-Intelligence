"""Identify the named supply changes behind G04 regional shortage changes."""

from collections import defaultdict
from io import BytesIO
from math import fsum
from zipfile import ZipFile

import numpy as np

from euroenergy.sources import _sha256
from scripts.hydro_ledger import STEP, TOL, check, require


SIGNS = ("higher", "lower")
SOURCES = ("generation", "imports", "release", "pumping")
FIELDS = ("generation", "exchange", "discharge", "charge")
TRACE = np.dtype([("quarter", "<i4"), ("area", "<i2"), ("control_mw", "<f8"), ("challenge_mw", "<f8"),
                  ("system_change_mw", "<f8"), *[(k+"_mw", "<f8") for k in SOURCES]])


def connections(market, storage):
    """Use the declared endpoints directly. Positive contributions increase the local deficit."""
    result = {a: {k: [] for k in SOURCES} for a in market["areas"]}
    for index, (name, area) in enumerate(market["offers"].items()):
        result[area]["generation"].append((name, index, 1))
    for index, (name, (sender, receiver)) in enumerate(market["corridors"].items()):
        result[sender]["imports"].append((name, index, -1))
        result[receiver]["imports"].append((name, index, 1))
    for index, (name, item) in enumerate(storage.items()):
        result[item["area"]]["release"].append((name, index, 1))
        result[item["area"]]["pumping"].append((name, index, -1))
    return result


def offsets(changes):
    """Columns are sums of shortage increases and absolute decreases, in MW per quarter."""
    require(changes.ndim == 2 and changes.shape[1] == 2 and np.isfinite(changes).all()
            and changes.min(initial=0.) >= 0, "Invalid offset inputs")
    plus, minus = changes.T
    shared = np.minimum(plus, minus)
    rises = STEP*fsum(plus-shared)
    falls = STEP*fsum(minus-shared)
    return dict(gross_higher_mwh=STEP*fsum(plus), gross_lower_mwh=STEP*fsum(minus),
                offset_same_quarter_mwh=STEP*fsum(shared), offset_across_quarters_mwh=min(rises, falls),
                system_higher_mwh=rises, system_lower_mwh=falls, net_increase_mwh=rises-falls,
                quarters_with_both=int(((plus > TOL) & (minus > TOL)).sum()),
                higher_system_quarters=int((plus-minus > TOL).sum()),
                lower_system_quarters=int((minus-plus > TOL).sum()))


def trace(day, old, new, mapping, named):
    """Return one row per changed area-quarter plus a system-wide displacement series."""
    a, b = old["unserved"][:96], new["unserved"][:96]
    require(a.shape == b.shape == (96, len(mapping)) and np.isfinite(a).all() and np.isfinite(b).all(),
            "Invalid shortage matrix")
    delta = b-a
    shifts = np.column_stack((delta.clip(min=0).sum(axis=1), (-delta).clip(min=0).sum(axis=1)))
    slot, area = np.nonzero(delta)
    rows = np.zeros(len(slot), dtype=TRACE)
    rows["quarter"], rows["area"] = day*96+slot, area
    rows["control_mw"], rows["challenge_mw"] = a[slot, area], b[slot, area]
    rows["system_change_mw"] = delta.sum(axis=1)[slot]
    if len(slot):
        labels = list(mapping)
        for field, part in zip(FIELDS, SOURCES, strict=True):
            reduced = old[field][:96]-new[field][:96]
            for i in np.unique(area):
                name = labels[i]
                local = area == i
                positions = slot[local]
                values = np.zeros(len(positions))
                for item, number, factor in mapping[name][part]:
                    changes = factor*reduced[positions, number]
                    values += changes
                    if not changes.any():
                        continue
                    for direction, mask in zip(SIGNS, (delta[positions, i] > 0, delta[positions, i] < 0), strict=True):
                        quantity = STEP*fsum(changes[mask])
                        if quantity:
                            named[name, direction, part, item].append(quantity)
                rows[part+"_mw"][local] = values
        check("named quarter attribution", abs(delta[slot, area]-sum(rows[k+"_mw"] for k in SOURCES)))
    return rows, shifts, a, b


def compare_day(day, rows, left, right, base, candidate, hours):
    """Match both physical ledgers and every signed daily attribution column."""
    for q, ledger in ((left, base), (right, candidate)):
        check("day energy", abs(STEP*q.sum(0)-ledger["unmet_mwh"][day]))
        require(np.array_equal(STEP*(q > TOL).sum(0), ledger["shortage_hours"][day]), "Different area duration")
    require(STEP*(right.sum(axis=1) > TOL).sum() == hours[day], "Different system duration")
    change = rows["challenge_mw"]-rows["control_mw"]
    for sign, mask in zip(SIGNS, (change > 0, change < 0), strict=True):
        for part in ("unmet", *SOURCES):
            values = change if part == "unmet" else rows[part+"_mw"]
            total = STEP*np.bincount(rows["area"][mask], values[mask], minlength=left.shape[1])
            check("signed daily attribution", abs(total-candidate[f"{sign}_{part}_mwh"][day]))


def summarize(areas, named, rows, region):
    result = {}
    for i, area in enumerate(areas):
        local = rows[rows["area"] == i]
        delta = local["challenge_mw"]-local["control_mw"]
        directions = result[area] = {}
        for tag, mask in zip(SIGNS, (delta > 0, delta < 0), strict=True):
            change = delta[mask]
            items = {part: {} for part in SOURCES}
            for (name, sign, part, label), values in named.items():
                if name == area and sign == tag:
                    items[part][label] = fsum(values)
            totals = {part: fsum(group.values()) for part, group in items.items()}
            for part, value in totals.items():
                check("signed named component", abs(value-region[area][f"{tag}_{part}_mwh"]))
            amount = STEP*fsum(change)
            check("signed regional reconciliation", abs(amount-fsum(totals.values())),
                  abs(amount-region[area][f"{tag}_unmet_mwh"]))
            directions[tag] = dict(quarters=len(change), quarters_above_tolerance=int((abs(change) > TOL).sum()),
                                   change_mwh=amount, contributions_mwh=items)
    return result


def explain(control, challenge, output, meta, base, candidate, hours, region):
    mapping = connections(meta["market"], meta["storage"])
    areas = list(mapping)
    records, named = [], defaultdict(list)
    days = len(hours)
    shifts = np.empty((days*96, 2))
    with ZipFile(control) as old, ZipFile(challenge) as new:
        for day in range(days):
            key = f"windows/{day+1}.npz"
            with np.load(BytesIO(old.read(key)), allow_pickle=False) as a, np.load(
                    BytesIO(new.read(key)), allow_pickle=False) as b:
                rows, moves, left, right = trace(day, a, b, mapping, named)
            compare_day(day, rows, left, right, base, candidate, hours)
            records.append(rows)
            shifts[96*day:96*(day+1)] = moves
            if (day+1) % 1000 == 0:
                print("Traced", day+1, "days", flush=True)
    records = np.concatenate(records)
    by_area = summarize(areas, named, records, region)
    path = output/"events.npz"
    with path.open("xb") as file:
        np.savez_compressed(file, areas=np.array(areas), events=records, offsets_mw=shifts)
    return dict(events_sha256=_sha256(path), changed_area_quarters=len(records),
                offsets=offsets(shifts), regional=by_area)
