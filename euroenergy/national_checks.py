"""Cross-check country demand and generation, reporter signs and commercial exchange clocks."""

from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.entsoe_evidence import _spans, _values_digest
from euroenergy.history import COUNTRIES, _gb_history, _interpolate_load, _load_exchanges, _load_prices
from euroenergy.national_contract import TRADE_NAMES, UNMODELLED
from euroenergy.national_periods import clock
from euroenergy.source_contract import digest


def common_intervals(a, b, minutes):
    """Compare whole native intervals only. Neither endpoint may interpolate a missing quarter."""
    if (minutes not in (15, 30, 60) or not a.index.equals(b.index) or a.empty
            or not a.index.equals(pd.date_range(a.index[0], periods=len(a), freq="15min"))
            or a.index[0] != a.index[0].floor(f"{minutes}min") or len(a) % (minutes//15)):
        raise ValueError("Non-aligned native trading clocks")
    grouped = pd.concat([a, b], axis=1).resample(f"{minutes}min")
    mean = grouped.mean().where(grouped.count().eq(minutes//15))
    return (mean.iloc[:, 0]-mean.iloc[:, 1]).dropna()


def imports_by_reporter(countries):
    """Trade into each reporting country is positive. Preserve the two directions separately."""
    series, rounding = {}, {}
    for reporter, frame in countries.items():
        if (frame.empty or not frame.columns.is_unique or "sum" not in frame or len(frame.columns) < 2
                or not frame.index.is_unique or set(frame.columns) - set(TRADE_NAMES) - {"sum"}):
            raise ValueError("Invalid trading partner columns, timestamps or import total")
        labels = frame.columns.drop("sum")
        partners = [TRADE_NAMES[k] for k in labels]
        if (len(partners) != len(set(partners)) or reporter in partners
                or not np.isfinite(frame.values).all()):
            raise ValueError("Repeated, missing or self-reported trading partner")
        values = frame * 1000
        delta = (values["sum"] - values[labels].sum(axis=1)).abs()
        # At a 0.001 GW reporting increment each rounded summand and total can differ by 0.5 MW.
        if delta.max() > (len(labels)+1)*.5 + 1e-6:
            raise ValueError("Country import total outside rounding envelope")
        rounding[reporter] = round(float(delta.max()), 6)
        for label, other in zip(labels, partners, strict=True):
            series[reporter, other] = values[label]
    return series, rounding


def commercial(folder, window, values, inventory, official):
    from euroenergy.german_swedish_exchange import compare

    full = clock(window)
    sources = {r["source_id"]: r for r in inventory["sources"]}
    bilateral = {Path(k).stem: v for k, v in values.items() if k.startswith("cbet/")}
    trade, rounding = imports_by_reporter(bilateral)
    errors, standalone, cadence = {}, [], Counter()
    for (a, b), series in trade.items():
        if (b, a) not in trade:
            standalone.append(f"{a}--{b}")
        elif a < b:
            native = [sources[f"cbet/{c}.json"]["native_minutes"] for c in (a, b)]
            cadence["/".join(map(str, sorted(native)))] += 1
            imbalance = (series+trade[b, a]).abs()
            if imbalance.gt(1e-6).any():
                errors[f"{a}--{b}"] = {"quarters": int(imbalance.gt(1e-6).sum()),
                                        "max_absolute_mw": round(float(imbalance.max()), 6),
                                        "intervals": _spans(full[imbalance.gt(1e-6)])}
    if set(errors) - {"DE--SE"}:
        raise ValueError("Unexpected additional conflict in reciprocal trade reports")
    exceptions, compared = [], Counter()
    for c, frame in bilateral.items():
        file = f"public_power/{c}.json"
        if file not in values:
            continue
        minutes = max(sources[file]["native_minutes"], sources[f"cbet/{c}.json"]["native_minutes"])
        delta = common_intervals(values[file]["Cross border electricity trading"], frame["sum"]*1000, minutes)
        compared[str(minutes)] += len(delta)
        for stamp, error in delta[delta.abs()>.500001].items():
            exceptions.append({"country": c, "start_utc": stamp.isoformat(), "minutes": minutes,
                               "public_power_minus_cbet_mw": round(float(error), 6)})
    # Check the national source reader on all available reporters, before restricting it to active markets.
    imported = _load_exchanges(folder, full, reversed(COUNTRIES))
    if not imported["DE-LU--SE"].equals(-trade["DE", "SE"]):
        raise ValueError("Historical DE-LU and Sweden reporting priority changed")
    hashes = {k: _values_digest(v) for k, v in imported.items()}
    return {"paired": sum(cadence.values()), "pairs_by_native_minutes": dict(cadence),
            "one_reporter": sorted(standalone), "max_total_residual_mw": max(rounding.values()),
            "reciprocal_disagreements": errors, "total_checks_by_minutes": dict(compared),
            "total_differences_over_half_mw": exceptions, "importer_series": len(hashes),
            "importer_sha256": digest(hashes), "de_lu_se4": compare(-trade["DE", "SE"], trade["SE", "DE"], official)}, hashes


def demand_and_supply(folder, window, values, gb):
    full = clock(window)
    replay, minutes = _gb_history(folder, full)
    if "partial" in gb:
        from euroenergy.british_audit import partial_evidence

        valid = gb["replay_mw_sha256"] is None and partial_evidence(replay) == gb["partial"]
    else:
        valid = _values_digest(replay) == gb["replay_mw_sha256"]
    if minutes != 30 or not valid:
        raise ValueError("National loads or fuel selection differ from the GB panel")
    prices, rejected = {}, {}
    if window == "march":
        prices = _load_prices(folder, full, excluded_units=rejected)
        if rejected != {"UA-IPS": "UAH / MWh"}:
            raise ValueError("Different excluded currencies")
        if (set(prices) != {Path(k).stem for k in values if k.startswith("price/")}-set(rejected)
                or any(not v[0].equals(values[f"price/{area}.json"].price) for area, v in prices.items())):
            raise ValueError("March prices differ from the native archive")
    rows = {Path(k).stem: v for k, v in values.items() if k.startswith("public_power/")}
    rows["GB"] = replay
    observed, load_gaps, generation, supply_gaps = 0, {}, {}, {}
    for country, frame in sorted(rows.items()):
        load = frame.Load
        observed += int(load.iloc[672:].count())
        if load.isna().any():
            filled = _interpolate_load(load).notna() & load.isna()
            remaining = load.isna() & ~filled
            load_gaps[country] = {
                "calibration_missing": int(load.iloc[:672].isna().sum()),
                "evaluation_missing": int(load.iloc[672:].isna().sum()),
                "interpolable_evaluation": int(filled.iloc[672:].sum()),
                "unresolved_evaluation": int(remaining.iloc[672:].sum()),
                "unresolved_evaluation_utc": _spans(full[672:][remaining.iloc[672:]]),
                "missing_utc": _spans(full[load.isna()]),
            }
        for label in sorted(set(frame) & UNMODELLED):
            block = frame[label].iloc[672:]
            name = country + "/" + label
            if block.isna().any():
                supply_gaps[name] = int(block.isna().sum())
            if block.notna().any():
                generation[name] = round(float(block.dropna().sum())/4, 6)
    return {"reporters": len(rows), "observed_evaluation_load_quarters": observed,
            "expected_evaluation_load_quarters": len(rows)*672, "load_gaps_before_substitution": load_gaps,
            "unmapped_generation_mwh": generation, "unmapped_generation_missing_quarters": supply_gaps,
            "observed_unmapped_mwh": round(sum(generation.values()), 6),
            "energy_charts_euro_price_series": len(prices), "rejected_currency": rejected}
