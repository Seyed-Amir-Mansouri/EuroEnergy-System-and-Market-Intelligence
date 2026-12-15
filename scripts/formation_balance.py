"""Audit supply, signed schedules and the price effects of binding links on G01 replays."""

import argparse
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.clearing import VALUE_OF_LOST_LOAD
from euroenergy.european_evidence import CASES
from euroenergy.price_drivers import PRICE
from euroenergy.replay_integrity import TOLERANCE_MW as TOL
from euroenergy.validation_archive import write
from scripts.formation_inputs import BASE, WEEKS, load
from scripts.verify_foundation import require


def net_exports(areas, links, flows):
    result = np.zeros((len(areas), len(flows)))
    np.add.at(result, areas.get_indexer(links.origin), flows.T)
    np.add.at(result, areas.get_indexer(links.destination), -flows.T)
    return result.T


def groups(mask, neighbours):
    """Connected components among penalty-priced or physically short areas only."""
    unseen = set(np.flatnonzero(mask))
    while unseen:
        stack, group = [unseen.pop()], set()
        while stack:
            i = stack.pop()
            group.add(i)
            fresh = neighbours[i] & unseen
            stack.extend(fresh)
            unseen.difference_update(fresh)
        yield tuple(sorted(group))


def shortage_cuts(areas, links, demand, available, lower, upper, prices, short):
    """A cut has a provable deficit when even its maximum net import cannot cover demand.

    Internal links cancel. Minimum export is the lower bound at an outgoing endpoint
    and minus the upper bound at an incoming endpoint. Only mutually exclusive groups
    enter each quarter's sum, including zones that share a scarcity price without shedding.
    """
    origin, dest = areas.get_indexer(links.origin), areas.get_indexer(links.destination)
    fixed = links.fixed_trade.to_numpy()
    neighbours = [set() for _ in areas]
    for i, j in zip(origin[~fixed], dest[~fixed], strict=True):
        neighbours[i].add(j)
        neighbours[j].add(i)
    penalty = np.isclose(prices, VALUE_OF_LOST_LOAD, atol=1e-7, rtol=0)
    active = penalty | (short > TOL)
    entries = defaultdict(list)
    for t in np.flatnonzero(active.any(axis=1)):
        for group in groups(active[t], neighbours):
            entries[group].append(t)
    reports = {}
    covered = 0.
    for group, periods in sorted(entries.items()):
        t = np.asarray(periods)
        inside = np.zeros(len(areas), dtype=bool)
        inside[list(group)] = True
        out = inside[origin] & ~inside[dest]
        incoming = inside[dest] & ~inside[origin]

        def minimum_exports(eligible):
            return lower[np.ix_(t, out & eligible)].sum(axis=1)-upper[np.ix_(t, incoming & eligible)].sum(axis=1)

        net_fixed = minimum_exports(fixed)
        max_free_import = -minimum_exports(~fixed)
        load_mw = demand[np.ix_(t, inside)].sum(axis=1)
        capacity = available[np.ix_(t, inside)].sum(axis=1)
        unmet = short[np.ix_(t, inside)].sum(axis=1)
        floor = np.maximum(0, load_mw-capacity+net_fixed-max_free_import)
        require((floor <= unmet+TOL).all(), "Cut deficit exceeds accounted shortage")
        covered += unmet.sum()/4
        # A local accounting sensitivity. Neighbouring exchanges are not re-cleared.
        without_exports = np.maximum(0, load_mw-capacity+np.minimum(net_fixed, 0)-max_free_import)
        reports["|".join(sorted(areas[inside]))] = dict(
            quarters=len(t), shortage_quarters=int((unmet > TOL).sum()),
            fixed_links=int(((out | incoming) & fixed).sum()), free_links=int(((out | incoming) & ~fixed).sum()),
            demand_mwh=float(load_mw.sum()/4), offer_capacity_mwh=float(capacity.sum()/4),
            fixed_net_exports_mwh=float(net_fixed.sum()/4), max_free_import_mwh=float(max_free_import.sum()/4),
            shortage_mwh=float(unmet.sum()/4), minimum_shortage_mwh=float(floor.sum()/4),
            minimum_without_positive_fixed_net_exports_mwh=float(without_exports.sum()/4),
            max_unexplained_mw=float(np.maximum(unmet-floor, 0).max()))
    require(abs(covered-short.sum()/4) <= TOL, "Unallocated shortage")
    return reports


def reconcile(replay, *, check_control=True):
    r = replay
    v = r.values
    lower, upper = v["lower_mw"], v["upper_mw"]
    exchange = v["simulated_exchange_mw"]
    fixed = r.links.fixed_trade.to_numpy()
    require(np.allclose(lower[:, fixed], upper[:, fixed], rtol=0, atol=TOL)
            and (lower <= upper).all() and (exchange >= lower-TOL).all() and (exchange <= upper+TOL).all(),
            "Invalid fixed or free transfers")
    generation, available = v["generation_mw"], v["available_mw"]
    require((generation >= -TOL).all() and (generation <= available+TOL).all()
            and (available >= 0).all(), "Invalid offer dispatch")
    produced, capacity = r.aggregate("generation_mw"), r.aggregate("available_mw")
    scheduled = net_exports(r.areas, r.links, exchange*fixed)
    variable = net_exports(r.areas, r.links, exchange*~fixed)
    max_free_export = np.zeros_like(scheduled.T)
    np.add.at(max_free_export, r.areas.get_indexer(r.links.origin), (upper*~fixed).T)
    np.add.at(max_free_export, r.areas.get_indexer(r.links.destination), -(lower*~fixed).T)
    demand, unserved = v["demand_mw"], v["unserved_mw"]
    supply, sink = v["unmodelled_generation_mw"], v["unmodelled_absorption_mw"]
    require((unserved >= -TOL).all() and (unserved <= demand+TOL).all()
            and (supply >= -TOL).all() and (sink >= -TOL).all(), "Invalid shortage or artificial balance")
    residual = produced + unserved + supply - sink - demand - scheduled - variable
    forced_absorption = np.maximum(0., -scheduled - max_free_export.T - demand)
    require((forced_absorption <= sink+TOL).all(), "Fixed imports imply more absorption than recorded")
    require(np.abs(residual).max() < TOL and np.allclose(residual, v["balance_residual_mw"], atol=TOL, rtol=0)
            and np.abs(scheduled.sum(axis=1)).max() < TOL and np.abs(variable.sum(axis=1)).max() < TOL,
            "Area energy balance failed")
    fields = dict(demand=demand, generation=produced, offer_capacity=capacity,
                  unused_offer_capacity=capacity-produced, fixed_net_exports=scheduled, free_net_exports=variable,
                  unserved=unserved, artificial_supply=supply, artificial_absorption=sink,
                  minimum_absorption=forced_absorption)
    for name, fuel in (("pumped_storage", "Hydro pumped storage"), ("battery", "Battery")):
        fields[name+"_discharge"] = r.aggregate("generation_mw", [fuel])
        fields[name+"_offer_capacity"] = r.aggregate("available_mw", [fuel])
    total = {k+"_mwh": float(data.sum()/4) for k, data in fields.items()}
    if check_control:
        row = r.comparison["results"][r.case]
        checks = dict(row["energy_balance"], unserved_mwh=row["market_unserved_mwh"])
        for k in ("generation_mwh", "demand_mwh", "unserved_mwh", "artificial_supply_mwh", "artificial_absorption_mwh"):
            require(abs(total[k]-checks[k]) < TOL, f"Changed {k}")
    audit = {a: {k+"_mwh": float(data[:, i].sum()/4) for k, data in fields.items()}
             for i, a in enumerate(r.areas)}
    reconstruction = r.summary.get("zonal_reconstruction") or {}
    pumping = reconstruction.get("pumping_mwh", {})
    for i, area in enumerate(r.areas):
        record = audit[area]
        record.update(max_abs_balance_mw=float(np.abs(residual[:, i]).max()),
                      max_unexplained_absorption_mw=float(np.maximum(sink[:, i]-forced_absorption[:, i], 0).max()),
                      penalty_quarters=int(np.isclose(v[PRICE][:, i], VALUE_OF_LOST_LOAD, atol=1e-7, rtol=0).sum()),
                      shortage_quarters=int((unserved[:, i] > TOL).sum()),
                      separately_reported_pumping_mwh=pumping.get(area))
        if area in pumping:
            require(0 <= pumping[area] <= record["demand_mwh"] and
                    abs(record["demand_mwh"]-reconstruction["zonal_demand_including_pumping_mwh"][area]) <= TOL,
                    "Inconsistent pumping demand")
    cuts = shortage_cuts(r.areas, r.links, demand, capacity, lower, upper, v[PRICE], unserved+supply)
    return dict(by_area=audit, total=total, shortage_cuts=cuts, comparison_sha256=r.fingerprint)


def mapped_columns(areas, zones):
    def area(zone):
        if zone in areas:
            return zone
        return zone[:2] if zone.startswith(("DK", "IT-", "NO", "SE")) else zone

    idx = areas.get_indexer([area(z) for z in zones])
    require((idx >= 0).all(), "Unmatched price zone")
    return idx


def tails(r):
    """Count marginal pricing possibilities on the observed panel, including repeated national areas."""
    v = r.values
    idx = mapped_columns(r.areas, r.comparison["observed_zones"])
    require(np.array_equal(v[PRICE][:, idx], r.simulated), "Price and dispatch areas differ")
    negative_capacity = np.zeros((len(r.areas), len(r.clock)))
    loc = r.areas.get_indexer(r.offers.area)
    np.add.at(negative_capacity, loc, np.where(v["price"] < 0, v["available_mw"], 0).T)
    generation = r.aggregate("generation_mw")[:, idx]
    available = negative_capacity.T[:, idx]
    unused = np.where(v["price"] < 0, v["available_mw"]-v["generation_mw"], 0.)
    unused_area = np.zeros_like(negative_capacity)
    np.add.at(unused_area, loc, unused.T)
    negative = r.actual < 0
    high = r.actual > 160
    ceiling = np.max(np.where(v["available_mw"] > 0, v["price"], -np.inf), axis=1)
    expensive = (v["price"] > 160) & (v["available_mw"] > TOL)
    details = {}
    for i in np.flatnonzero(expensive.any(axis=0)):
        select = expensive[:, i]
        details[r.offers.index[i]] = dict(quarters=int(select.sum()),
            peak_price_eur_per_mwh=float(v["price"][select, i].max()),
            offered_mwh=float(v["available_mw"][select, i].sum()/4),
            dispatched_mwh=float(v["generation_mw"][select, i].sum()/4))
    return dict(observed_negative=int(negative.sum()),
                above_160_offers=details,
                negative_with_unused_negative_offers=int((negative & (unused_area.T[:, idx] > TOL)).sum()),
                negative_without_local_negative_offers=int((negative & (available <= TOL)).sum()),
                negative_requiring_more_than_negative_offers=int((negative & (generation > available+TOL)).sum()),
                negative_with_zero_local_generation=int((negative & (generation <= TOL)).sum()),
                max_available_offer_eur_per_mwh=float(ceiling.max()),
                observed_above_160=int(high.sum()),
                high_above_system_offer_ceiling=int((high & (r.actual > ceiling[:, None])).sum()),
                model_above_offer_ceiling=int((r.simulated > ceiling[:, None]+TOL).sum()))


def belt_frame(national, joint):
    zones = joint.comparison["observed_zones"]
    require(zones == national.comparison["observed_zones"] and joint.clock.equals(national.clock)
            and np.array_equal(national.actual, joint.actual) and np.array_equal(joint.clean, national.clean),
            "Mismatched price samples")
    link = joint.links.loc["DK1--DK2"]
    require(link.origin == "DK1" and link.destination == "DK2" and not link.fixed_trade, "Unexpected Great Belt")
    k = joint.links.index.get_loc("DK1--DK2")
    left, right = zones.index("DK1"), zones.index("DK2")
    require(np.array_equal(national.simulated[:, left], national.simulated[:, right]),
            "National comparator must share one Danish price")
    frame = pd.DataFrame(index=joint.clock)
    frame["clean"] = joint.clean
    for name in ("lower_mw", "upper_mw", "simulated_exchange_mw"):
        frame[name] = joint.values[name][:, k]
    for name, price in (("observed", joint.actual), ("joint", joint.simulated), ("national", national.simulated)):
        frame[name] = price[:, left]-price[:, right]
        frame[name+"_dk2"] = price[:, right]
    return frame


def belt_errors(frame):
    """Attribute spread errors to quarters at the two limits, keeping both directions signed."""
    lower, upper = frame.lower_mw, frame.upper_mw
    flow = frame.simulated_exchange_mw
    require((upper-lower > 2*TOL).all() and (flow <= upper+TOL).all() and (flow >= lower-TOL).all(),
            "Invalid Great Belt transfer range")
    reverse, forward = flow <= lower+TOL, flow >= upper-TOL
    require(((frame.joint <= TOL) | reverse).all() and ((frame.joint >= -TOL) | forward).all(),
            "Great Belt transfer and signed spread disagree")
    require(len(frame) and np.isfinite(frame.to_numpy(dtype=float)).all(), "Incomplete Great Belt sample")

    def describe(mask):
        part = frame.loc[mask]
        row = dict(quarters=len(part))
        if not len(part):
            return row
        row.update(observed_mean=float(part.observed.mean()), joint_mean=float(part.joint.mean()),
                   modeled_splits=int((part.joint.abs() > TOL).sum()),
                   false_splits=int(((part.joint.abs() > TOL) & (part.observed.abs() <= TOL)).sum()))
        for suffix in ("", "_dk2"):
            for name in ("joint", "national"):
                diff = part[name+suffix]-part["observed"+suffix]
                row[name+suffix+"_bias"] = float(diff.mean())
                row[name+suffix+"_mae"] = float(diff.abs().mean())
            row["excess"+suffix+"_mae_contribution"] = (
                row["joint"+suffix+"_mae"]-row["national"+suffix+"_mae"])*len(part)/len(frame)
        return row

    return dict(lower_min_mw=float(lower.min()), upper_max_mw=float(upper.max()),
                all=describe(np.ones(len(frame), dtype=bool)), interior=describe(~(reverse | forward)),
                at_lower=describe(reverse), at_upper=describe(forward))


def run(base):
    weeks, regression = {}, []
    for week in WEEKS:
        cases = {case: load(week, case, base) for case in CASES}
        data = {case: dict(**reconcile(r), tails=tails(r)) for case, r in cases.items()}
        norway = [v for k, v in data["joint"]["by_area"].items() if k.startswith("NO")]
        pumping = sum(v["separately_reported_pumping_mwh"] for v in norway)
        delta = data["joint"]["total"]["demand_mwh"]-data["national-eur"]["total"]["demand_mwh"]
        diff_no = sum(v["demand_mwh"] for v in norway)-data["national-eur"]["by_area"]["NO"]["demand_mwh"]
        require(abs(delta-diff_no) < TOL, "Unreconciled demand difference outside Norway")
        data["joint_minus_national_demand"] = dict(net_mwh=delta, pumping_mwh=pumping,
                                                   norwegian_load_excluding_pumping_difference_mwh=diff_no-pumping)
        belt = belt_frame(cases["national-eur"], cases["joint"])
        data["great_belt"] = belt_errors(belt)
        weeks[week] = data
        if week != "march":
            regression.append(belt)
    pooled = pd.concat(regression, verify_integrity=True)
    return dict(schema_version=1, use="historical_diagnostics_only", weeks=weeks,
                great_belt_regression=dict(all=belt_errors(pooled), clean=belt_errors(pooled[pooled.clean])),
                positive_direction="DK1 to DK2", spread_eur_per_mwh="DK1 minus DK2",
                shortage_cut="Local import bound with fixed schedules, before storage energy constraints",
                shortage_includes_artificial_supply=True, pumping_null="Not separately reported")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=BASE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.base)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    write(args.output, result)
    print(result["great_belt_regression"]["all"]["all"])
