"""Reconstruct four NT+ price comparisons from committed quarterly area matrices."""

from itertools import combinations
from math import fsum

import numpy as np
import pandas as pd

from euroenergy.tyndp_kpi import _hourly_price_references, _unserved_energy_references
from scripts.hydro_ledger import STEP, TOL, require
from scripts.scenario_calibration import CASE, YEARS


WEIGHTED = "matched_eu27_native_load_weighted_price"
SEASONS = ("DJF", "MAM", "JJA", "SON")


def matched_clock(year, clock):
    """The dispatch keeps leap day. The weather dashboard has exactly 365 days."""
    first = pd.Timestamp(f"{year}-01-01", tz="UTC")
    stop = pd.Timestamp(f"{year+1}-01-01", tz="UTC") - pd.Timedelta(hours=int(year == 2050))
    expected = pd.date_range(first, stop, freq="15min", inclusive="left")
    require(year in YEARS and clock.equals(expected), "Wrong physical anchor clock")
    mask = ~((clock.month == 2) & (clock.day == 29))
    require(len(clock[mask]) == 35040-4*(year == 2050), "Incomplete price year")
    return mask


def aggregate(price, demand):
    """Use positive modeled demand only inside an aggregated reference node."""
    load = np.maximum(0., demand)
    total = load.sum(axis=1)
    return np.divide((price*load).sum(axis=1), total, out=price.mean(axis=1), where=total > 0)


def scores(sim, ref, weight):
    require(sim.shape == ref.shape == weight.shape and sim.size > 0 and
            all(np.isfinite(v).all() for v in (sim, ref, weight)) and weight.min() >= 0 and weight.sum() > 0,
            "Missing prices or invalid native demand")
    total = float(weight.sum())
    signed = sim-ref
    return dict(load_mwh=total, model=float((sim*weight).sum()/total), reference=float((ref*weight).sum()/total),
                bias=float((signed*weight).sum()/total), mae=float((abs(signed)*weight).sum()/total))


def spread_table(zones, model, reference):
    rows = []
    for i, j in combinations(range(len(zones)), 2):
        a = model[:, i]-model[:, j]
        b = reference[:, i]-reference[:, j]
        rows.append(dict(left=zones[i], right=zones[j], quarters=len(a), model=float(a.mean()),
                         reference=float(b.mean()), bias=float((a-b).mean()), mae=float(abs(a-b).mean())))
    return pd.DataFrame(rows)


def partition(loss, weight, shortage, at_limit):
    """Coincident states are descriptive. A binding import limit is not a causal estimate."""
    groups = {}
    for kind, selection in (("local_shortage_at_import_limit", shortage & at_limit),
                            ("other_local_shortage", shortage & ~at_limit),
                            ("no_local_shortage", ~shortage)):
        groups[kind] = dict(cells=int(selection.sum()), load_mwh=float(weight[selection].sum()),
                            absolute_eur=float(loss[selection].sum()))
    require(sum(s["cells"] for s in groups.values()) == loss.size and
            np.isclose(fsum(s["absolute_eur"] for s in groups.values()), loss.sum(), atol=1e-5, rtol=1e-12),
            "Price attribution does not close")
    return groups


def validate_score(stat, published):
    require(abs(stat["load_mwh"]-published["matched_official_native_load_mwh"]) < .001 and
            all(abs(stat[k]-published[v+"_eur_per_mwh"]) < 1e-7
                for k, v in (("model", "modeled"), ("reference", "published"), ("mae", "mae"))),
            "Different benchmark weights or price statistic")


def in_hours(values):
    return values.reshape(-1, 4, values.shape[1]).mean(axis=1)


def analyse(year, clock, areas, data, plan, output, native):
    weather, hours, n_zones, positive = plan["anchors"][str(year)]
    mask = matched_clock(year, clock)
    path = CASE/f"official-hourly-{year}/official_hourly.npz"
    mapping, prices, weights, unmatched = _hourly_price_references(path, year, areas, weather=weather)
    zones = sorted(mapping)
    require(len(zones) == n_zones and mask.sum() == 4*hours and sum(bool(v.any()) for v in weights.values())
            == positive and not unmatched[:hours].any(), "Unmatched TYNDP zones or hours")
    n = len(zones)
    model = np.empty((hours*4, n))
    ref, load = np.empty_like(model), np.zeros_like(model)
    lost, at_limit = np.zeros_like(model), np.zeros_like(model, bool)
    for j, zone in enumerate(zones):
        ids = mapping[zone]
        model[:, j] = aggregate(data["price"][:, ids][mask], data["demand"][:, ids][mask])
        ref[:, j] = np.repeat(prices[zone][:hours], 4)
        if zone in weights:
            load[:, j] = np.repeat(weights[zone][:hours], 4)*STEP
        lost[:, j] = data["unserved"][:, ids][mask].sum(axis=1)
        # Sum net headroom across the mapped nodes. Only single-area flags support a local constraint claim.
        if len(ids) == 1:
            at_limit[:, j] = data["import_headroom"][mask, ids[0]] <= TOL
    result = scores(model, ref, load)
    validate_score(result, native[WEIGHTED])
    hourly = scores(in_hours(model), in_hours(ref), 4*in_hours(load))
    shortage = lost > TOL
    error = model-ref
    loss = abs(error)*load
    seasonal, regional = {}, []
    seasons = np.asarray((clock[mask].month % 12)//3)
    for label, selection in [("year", slice(None)), *[(k, seasons == i) for i, k in enumerate(SEASONS)]]:
        if label != "year":
            seasonal[label] = scores(model[selection], ref[selection], load[selection])
        for j, zone in enumerate(zones):
            w = load[selection, j]
            e = error[selection, j]
            weighted = scores(model[selection, j], ref[selection, j], w) if w.sum() else {}
            regional.append(dict(year=year, season=label, zone=zone, quarters=len(w), load_mwh=float(w.sum()),
                                 model=float(model[selection, j].mean()), reference=float(ref[selection, j].mean()),
                                 bias=float(e.mean()), mae=float(abs(e).mean()), weighted_mae=weighted.get("mae"),
                                 absolute_eur=float(loss[selection, j].sum()),
                                 unserved_mwh=float(lost[selection, j].sum()*STEP),
                                 shortage_hours=float(shortage[selection, j].sum()*STEP)))
    region = pd.DataFrame(regional)
    check_zones(region, output/"hourly_price_comparison.csv")
    region.to_csv(output/"zone_season.csv", index=False)
    pairs = spread_table(zones, model, ref)
    pairs.to_csv(output/"spreads.csv", index=False)
    records, missing = _unserved_energy_references(path, areas)
    reliability = {}
    for zone, (ids, source) in records.items():
        local = data["unserved"][:, ids][mask].sum(axis=1)
        reliability[zone] = dict(model_mwh=float(local.sum()*STEP), published_mwh=float(source[:hours].sum()),
                                 model_hours=float((local > TOL).sum()*STEP),
                                 published_hours=int((source[:hours] > TOL).sum()))
    focus = {}
    for zone in ("PT00", "SE01"):
        j = zones.index(zone)
        focus[zone] = dict(adequacy=reliability[zone], load_fraction=float(load[:, j].sum()/load.sum()),
                           error_fraction=float(loss[:, j].sum()/loss.sum()),
                           states=partition(loss[:, j], load[:, j], shortage[:, j], at_limit[:, j]))
    return dict(**result, weather=weather, quarters=4*hours, common_hours=hours, physical_quarters=len(clock),
                omitted_leap_quarters=int((~mask).sum()), price_zones=n, positive_weight_zones=positive,
                hourly_mae=hourly["mae"], seasonal=seasonal, focus=focus,
                pair_count=len(pairs), mean_pair_mae=float(pairs.mae.mean()),
                adequacy=reliability, unmatched_adequacy=missing,
                price_states=partition(loss, load, shortage, at_limit))


def check_zones(regions, native_file):
    original = pd.read_csv(native_file).set_index("zone", verify_integrity=True).sort_index()
    measured = regions[regions.season == "year"].set_index("zone", verify_integrity=True).sort_index()
    require(original.index.equals(measured.index) and (original.quarters == measured.quarters).all()
            and (abs(original.mae_eur_per_mwh-measured.mae) < 1e-7).all()
            and (abs(original.mean_error_eur_per_mwh-measured.bias) < 1e-7).all(), "Changed regional comparison")


def performance(original, candidate):
    """Apply the registered screen to unrounded annual errors, without pooling dissimilar panels."""
    years = list(map(str, YEARS))
    require(set(original) == set(candidate) == set(years) and
            all(np.isfinite(d[k]) and d[k] >= 0 for d in (original, candidate) for k in years)
            and all(original[k] > 1e-8 for k in years), "Missing or degenerate annual scores")
    base = fsum(original.values())/4
    trial = fsum(candidate.values())/4
    worst = [year for year in years if candidate[year] > 1.05*original[year]]
    sensitivity = {k: 1-fsum(candidate[y] for y in years if y != k)/fsum(original[y] for y in years if y != k)
                   for k in years}
    return dict(original_mean=base, candidate_mean=trial, threshold=.8*base, improvement=(base-trial)/base,
                over_five_percent_worse=worst, leave_one_out=sensitivity,
                price_screen_met=trial <= .8*base and not worst)
