"""Independently certify the minimum transport deficit in the frozen G02 development weeks."""

import argparse
from pathlib import Path

import numpy as np
from scipy.optimize import linprog

from euroenergy.routing_inventory import verified
from euroenergy.validation_archive import write
from scripts.formation_balance import TOL, groups, reconcile
from scripts.formation_inputs import BASE, WEEKS, load
from scripts.formation_plan import SHA, digest
from scripts.formation_reproduction import CHOICE, FROZEN, historical_inputs, nomination
from scripts.formation_selection import NATIONAL, read
from scripts.register_validation import design
from scripts.verify_foundation import require


PLAN = "f7e3612239d78db67259042d7ab787813bfecffdcefc87928481fafd2b29e2fa"


def registration():
    spec = verified(Path("data/validation/formation-shortage-audit-v1.json"), PLAN)
    require(spec["purpose"] == "historical_shortage_certificate_only" and spec["baseline_sha256"] ==
            design()["baseline_sha256"] and spec["formation_registration_sha256"] == SHA and
            spec["nomination_sha256"] == FROZEN and spec["regression"] == list(WEEKS[1:]) and
            spec["separate"] == "march" and spec["geometries"] == ["joint", NATIONAL], "Wrong registration")
    return spec


def incidence(areas, links):
    origin, destination = areas.get_indexer(links.origin), areas.get_indexer(links.destination)
    require(areas.is_unique and links.index.is_unique and links.fixed_trade.dtype == bool
            and (origin >= 0).all() and (destination >= 0).all() and (origin != destination).all(),
            "Invalid corridor incidence")
    matrix = np.zeros((len(areas), len(links)))
    matrix[origin, np.arange(len(links))] = 1
    matrix[destination, np.arange(len(links))] = -1
    return matrix


def schedule_bounds(low, high, fixed):
    require(low.shape == high.shape == fixed.shape and fixed.dtype == bool and (low <= high).all()
            and np.array_equal(low[fixed], high[fixed]), "Inconsistent fixed schedule")
    return np.where(fixed, np.minimum(0., low), low), np.where(fixed, np.maximum(0., high), high)


def certify(net, matrix, low, high, flow, inside):
    """Primal feasibility gives an upper bound. Any area cut gives a lower bound."""
    require(flow.shape == low.shape == high.shape and inside.shape == net.shape and inside.dtype == bool
            and np.isfinite(flow).all() and (flow <= high+TOL).all() and (flow >= low-TOL).all(),
            "Infeasible transfer witness")
    # Use an exactly bounded witness even if the LP terminates a few ulps outside.
    required = np.maximum(0., net+matrix@np.clip(flow, low, high)).sum()
    cut = matrix[inside].sum(axis=0)
    minimum_exports = np.where(cut > 0, cut*low, cut*high).sum()
    bound = max(0., net[inside].sum()+minimum_exports)
    require(abs(required-bound) <= TOL, "Uncertified transport optimum")
    return float(bound), float(abs(required-bound))


def minimum(net, matrix, low, high):
    """MW above total feasible offers, with arbitrary surplus disposal and no price terms."""
    n = len(net)
    require(matrix.shape == (n, len(low)) and high.shape == low.shape and (low <= high).all()
            and all(np.isfinite(v).all() for v in (net, matrix, low, high)), "Invalid transport data")
    # B f - deficit <= capacity - demand. The first n variables are nonnegative deficits.
    result = linprog(np.r_[np.ones(n), np.zeros(len(low))], A_ub=np.c_[-np.eye(n), matrix],
                     b_ub=-net, bounds=np.column_stack((np.r_[np.zeros(n), low],
                                                          np.r_[np.full(n, np.inf), high])), method="highs")
    require(result.success, "No feasible shortage witness")
    # Use the LP multipliers to propose a cut. Verify the cut directly from the original MW bounds.
    inside = result.ineqlin.marginals < -0.5
    amount, gap = certify(net, matrix, low, high, result.x[n:], inside)
    require(abs(amount-result.fun) <= TOL, "Mismatch between objective and certificate")
    return amount, gap, inside


def export_bounds(areas, matrix, fixed, net, low, high, inside, neighbours):
    """Split the certified cut at fixed boundaries. Gross relief preserves every inbound receipt locally."""
    result = {}
    for group in groups(inside, neighbours):
        indexes = list(group)
        direction = matrix[indexes].sum(axis=0)
        outward = np.minimum(direction*low, direction*high)
        shortage = float(max(0., net[indexes].sum()+outward.sum()))
        if shortage > TOL:
            signed = outward[fixed]
            net_relief = min(shortage, max(0., float(signed.sum())))
            gross_relief = min(shortage, float(np.maximum(signed, 0).sum()))
            result["|".join(sorted(areas[indexes]))] = dict(minimum_mw=shortage,
                net_export_relief_mw=net_relief, gross_export_relief_mw=gross_relief)
    return result


def check_week(replay):
    audit = reconcile(replay)
    matrix = incidence(replay.areas, replay.links)
    fixed = replay.links.fixed_trade.to_numpy()
    neighbours = [set() for _ in replay.areas]
    for column in matrix[:, ~fixed].T:
        a, b = np.flatnonzero(column)
        neighbours[a].add(b)
        neighbours[b].add(a)
    v = replay.values
    net = v["demand_mw"]-replay.aggregate("available_mw")
    deficit = (v["unserved_mw"]+v["unmodelled_generation_mw"]).sum(axis=1)
    events = []
    for i, t in enumerate(replay.clock):
        low, high = v["lower_mw"][i], v["upper_mw"][i]
        optional = schedule_bounds(low, high, fixed)
        if deficit[i] <= TOL:
            # The actual exchanges certify zero for both sets of bounds.
            certify(net[i], matrix, low, high, v["simulated_exchange_mw"][i], np.zeros(len(net[i]), bool))
            continue
        exact, gap, cut = minimum(net[i], matrix, low, high)
        relaxed, other_gap, other_cut = minimum(net[i], matrix, *optional)
        require(relaxed <= exact+TOL and exact <= deficit[i]+TOL, "Contradictory shortage bounds")
        parts = export_bounds(replay.areas, matrix, fixed, net[i], low, high, cut, neighbours)
        require(abs(sum(p["minimum_mw"] for p in parts.values())-exact) <= TOL and
                sum(p["gross_export_relief_mw"] for p in parts.values()) >= exact-relaxed-TOL,
                "Local bounds do not contain the network optimum")
        events.append(dict(utc=t.isoformat(), recorded_mw=float(deficit[i]), minimum_mw=exact,
                           optional_minimum_mw=relaxed, maximum_gap_mw=max(gap, other_gap),
                           cut=sorted(replay.areas[cut]), optional_cut=sorted(replay.areas[other_cut]), parts=parts))
    recorded = audit["total"]["unserved_mwh"]+audit["total"]["artificial_supply_mwh"]
    require(abs(sum(e["recorded_mw"] for e in events)/4-recorded) <= TOL, "Unallocated shortage")
    mandatory = sum(e["minimum_mw"] for e in events)/4
    optional = sum(e["optional_minimum_mw"] for e in events)/4
    local = sum(r["minimum_shortage_mwh"]-r["minimum_without_positive_fixed_net_exports_mwh"]
                for r in audit["shortage_cuts"].values())
    decomposition = {}
    for event in events:
        for area, part in event["parts"].items():
            totals = decomposition.setdefault(area, {})
            for key, value in part.items():
                totals[key+"h"] = totals.get(key+"h", 0.)+value/4
    gross = sum(v["gross_export_relief_mwh"] for v in decomposition.values())
    net_relief = sum(v["net_export_relief_mwh"] for v in decomposition.values())
    summary = dict(quarters=len(net), positive_quarters=len(events), recorded_mwh=recorded,
                   local_by_cut=decomposition, gross_export_relief_mwh=gross, net_export_relief_mwh=net_relief,
                   unavailable_jointly_mwh=gross-(mandatory-optional),
                   minimum_mwh=mandatory, optional_minimum_mwh=optional, maximum_relief_mwh=mandatory-optional,
                   previous_local_reduction_mwh=local, maximum_positive_gap_mw=max(
                       (e["maximum_gap_mw"] for e in events), default=0.),
                   unexplained_quarters=[e["utc"] for e in events if e["recorded_mw"] > e["minimum_mw"]+TOL],
                   fully_relieved_quarters=sum(e["optional_minimum_mw"] <= TOL for e in events),
                   changed_quarters=sum(e["optional_minimum_mw"]+TOL < e["minimum_mw"] for e in events),
                   comparison_sha256=replay.fingerprint)
    return events, summary


def candidate_bound(joint, sources, minimum_mwh, base):
    """The selected bid change preserves the feasible region, so the same lower bound applies."""
    inputs, meta = historical_inputs(joint, base)
    require(meta["aggregate_input_sha256"] == sources[CHOICE]["input_sha256"] and inputs.areas.equals(joint.areas)
            and inputs.links.equals(joint.links) and inputs.offers.equals(joint.offers)
            and all(np.array_equal(inputs.values[k], joint.values[k])
                    for k in ("lower_mw", "upper_mw", "demand_mw", "available_mw")), "Different feasible region")
    totals = sources[CHOICE]["dispatch"]["total"]
    gap = totals["unserved_mwh"]+totals["artificial_supply_mwh"]-minimum_mwh
    require(gap >= -TOL, "Candidate below physical bound")
    return dict(candidate_weekly_excess_mwh=gap, identical_capacity_demand_and_bounds=True)


def run(base, folder, panel):
    spec = registration()
    _, cases, run_info = read(folder, panel)
    require(run_info == nomination()["source"], "Changed nomination evidence")
    summaries, events = {}, {}
    for w in WEEKS:
        summaries[w], events[w] = {}, {}
        for case in spec["geometries"]:
            replay = load(w, case, base)
            entries, row = check_week(replay)
            if case == "joint":
                row.update(candidate_bound(replay, cases[w], row["minimum_mwh"], base))
            summaries[w][case], events[w][case] = row, entries
            print(w, case, len(entries), "positive quarters checked", flush=True)
    stats = {}
    for case in spec["geometries"]:
        stats[case] = {k: sum(summaries[w][case][k] for w in spec["regression"]) for k in (
            "quarters", "positive_quarters", "recorded_mwh", "minimum_mwh", "optional_minimum_mwh",
            "maximum_relief_mwh", "previous_local_reduction_mwh", "fully_relieved_quarters", "changed_quarters",
            "gross_export_relief_mwh", "net_export_relief_mwh", "unavailable_jointly_mwh")}
    return events, dict(schema_version=1, use=spec["purpose"], registration_sha256=PLAN,
                        events_sha256=digest(events), by_week=summaries, regression=stats,
                        trial_eligible=False, production="retain_incumbent")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=BASE)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--panel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    require(not args.output.exists(), "Use a fresh output directory")
    events, report = run(args.base, args.folder, args.panel)
    args.output.mkdir(parents=True)
    write(args.output/"events.json", events)
    write(args.output/"report.json", report)
    print(report["regression"])
