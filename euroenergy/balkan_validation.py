"""Cross-check directional products and keep modeled commercial exchanges distinct from meters."""

import numpy as np
import pandas as pd

from euroenergy import balkan_exchanges as sources
from euroenergy import balkan_nominations as rights
from euroenergy.bulgarian_capacity import LINKS, verify
from euroenergy.nordic_archive import CLOCK


HOURS = CLOCK[::4]


def quarter(series):
    if series.index.equals(CLOCK):
        return series
    if not series.index.equals(HOURS):
        raise ValueError("Require the native March hour or quarter index")
    return series.reindex(CLOCK, method="ffill", limit=3)


def hourly(series):
    if series.index.equals(HOURS):
        return series
    if not series.index.equals(CLOCK):
        raise ValueError("Expected complete UTC clock")
    groups = series.resample("h")
    return groups.mean().where(groups.count().eq(4))


def compare(modeled, observed):
    if (not modeled.index.equals(observed.index) or not np.isfinite(modeled.dropna()).all()
            or not np.isfinite(observed.dropna()).all()):
        raise ValueError("Mismatched exchange clocks or invalid values")
    delta = (modeled-observed).dropna()
    if delta.empty:
        raise ValueError("No matching exchange data")
    return {"count": len(delta), "mae_mw": float(delta.abs().mean()), "bias_mw": float(delta.mean()),
            "modeled_mean_mw": float(modeled.loc[delta.index].mean()),
            "observed_mean_mw": float(observed.loc[delta.index].mean())}


def within(schedule, limits):
    if (not schedule.index.equals(CLOCK) or not np.isfinite(schedule).all()
            or not limits.index.equals(CLOCK) or not np.isfinite(limits.values).all()
            or (limits.lower > limits.upper).any()):
        raise ValueError("Unmatched transfer capacity and daily schedule")
    excess = np.maximum(0., np.maximum(limits.lower-schedule, schedule-limits.upper))
    return {"quarters": len(schedule), "outside": int((excess > 1e-6).sum()), "max_excess_mw": float(excess.max()),
            "lower_hits": int(((schedule-limits.lower).abs() < 1e-6).sum()),
            "upper_hits": int(((schedule-limits.upper).abs() < 1e-6).sum()),
            "mean_lower_mw": float(limits.lower.mean()), "mean_upper_mw": float(limits.upper.mean())}


def comparison(data, values, limits):
    net, offers, initial = sources.observations(data)
    other, supplement = rights.check(data)
    verify(values, offers, other)
    report = {"initial": initial, "supplement": supplement, "capacities": {}, "schedule_vs_meter": {}}
    for a, b in sources.PAIRS:
        name = a+"--"+b
        schedule = net["A09", a, b]
        report["schedule_vs_meter"][name] = compare(hourly(schedule), net["A11", a, b])
        if (a, b) not in sources.FREE:
            continue
        if (a, b) in LINKS:
            native = offers[a, b]
            geography = "direct"
        else:
            native = pd.DataFrame({"lower": -other["A31-IT-to-GR", "A01"], "upper": other["A31-GR-to-IT", "A01"]})
            geography = "Italy exchange domain proxy, excluded from clearing"
        base = native.reindex(CLOCK, method="ffill", limit=3)
        row = {"geography": geography, "implicit_only": within(schedule, base)}
        for horizon in ("A06", "A01", "A07"):
            x, y = (f"A26-{a}-to-{b}", horizon), (f"A26-{b}-to-{a}", horizon)
            if x not in other and y not in other:
                continue
            offset = quarter(other[x]-other[y])
            result = within(schedule, base.add(offset, axis=0))
            row[horizon] = dict(result, offset_min_mw=float(offset.min()), offset_max_mw=float(offset.max()),
                                offset_mean_mw=float(offset.mean()))
        if name in limits:
            row["applied"] = within(schedule, limits[name])
        report["capacities"][name] = row
    return net, report


def net_position(series, country):
    """Sum every observed border with positive exports and preserve every missing hour."""
    pieces = []
    for (origin, destination), values in series.items():
        if origin == country:
            pieces.append(hourly(values))
        elif destination == country:
            pieces.append(-hourly(values))
    if not pieces:
        raise ValueError("No observed boundaries")
    return sum(pieces)


def trade_score(flows, targets):
    results = {"by_border": {}, "by_country": {}}
    schedules, meters, simulations = {}, {}, {}
    for pair in sources.PAIRS:
        a, b = pair
        name = a+"--"+b
        schedule = schedules[pair] = targets["A09", a, b]
        meter = meters[pair] = targets["A11", a, b]
        if pair in sources.EXTERNAL:
            if name in flows:
                raise ValueError("Expected an unrepresented border")
            continue
        values = simulations[pair] = flows[name]
        if not values.index.equals(CLOCK) or not np.isfinite(values).all():
            raise ValueError("Missing or invalid market exchange")
        estimate = values if schedule.index.equals(CLOCK) else hourly(values)
        results["by_border"][name] = {
            "fixed": pair in sources.FIXED, "vs_schedule": compare(estimate, schedule),
            "opposite": int(((estimate.abs() > 1e-6) & (schedule.abs() > 1e-6) & (estimate*schedule < 0)).sum()),
            "exchange_vs_meter": compare(hourly(values), meter)}
    for country in ("BG", "GR"):
        # Check that every represented corridor crossing the country is included.
        names = {k for k in flows if country in k.split("--")}
        if names != {"--".join(p) for p in simulations if country in p}:
            raise ValueError("Incomplete modeled border inventory")
        simulated = net_position(simulations, country)
        row = {}
        for label, series in (("schedule", schedules), ("meter", meters)):
            same = net_position({k: series[k] for k in simulations}, country)
            total = net_position(series, country)
            row[label+"_represented"] = compare(simulated, same)
            row[label+"_all"] = compare(simulated, total)
            row[label+"_omitted"] = compare(total, same)
        results["by_country"][country] = row
    return results
