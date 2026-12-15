"""Cross-check repeated market solutions against native trades, fixed border balances and observed panels."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.external_trade import BORDERS, TRADE, compare, national, validation
from euroenergy.external_trade_replay import CASES, assess, prepare
from euroenergy.national_contract import TRADE_NAMES
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE
from euroenergy.nordic_validation import _control, _panel
from euroenergy.sources import _sha256
from euroenergy.swiss_restart_replay import read_tables


def native_values(raw, partner, minutes, *, clock=CLOCK):
    """Expand a reporter directly from the hourly or quarter-hourly Unix clock, without interpolation."""
    blocks = [r["data"] for r in raw["countries"] if TRADE_NAMES.get(r["name"]) == partner]
    seconds = np.asarray(raw["unix_seconds"])
    if (len(blocks) != 1 or minutes not in (15, 60) or len(blocks[0]) != len(seconds)
            or seconds.dtype.kind not in "iu" or not np.all(np.diff(seconds) == 60*minutes)):
        raise ValueError("Invalid native commercial file")
    index = pd.to_datetime(seconds, unit="s", utc=True)
    values = pd.Series(blocks[0], index=index, dtype=float).reindex(clock[::minutes//15])
    if not np.isfinite(values).all():
        raise ValueError("Missing native import")
    return np.repeat(values.to_numpy()*1000., minutes//15)


def direct_imports(data, evidence, replay):
    direct = {}
    for pair in BORDERS:
        reporter, country = national(pair)
        resource = f"cbet/{reporter}.json"
        source = data/TRADE/"capture-01"/resource
        row = evidence["matching_reporters"][resource]
        if _sha256(source) != row["sha256"]:
            raise ValueError("Different commercial file")
        values = native_values(json.loads(source.read_bytes()), country, row["native_minutes"])
        if not np.array_equal(values, replay[pair].values):
            raise ValueError(f"Different commercial import on {pair}")
        direct[pair] = values
    return direct


def shortages(model, balance, imports):
    """Compute each isolated load deficit from input limits without using optimized dispatch."""
    demand, offers, available, borders, lo, hi = model
    results = {}
    for area in ("XK", "ME", "MD"):
        inward = borders.index[borders.destination.eq(area)]
        outward = borders.index[borders.origin.eq(area)]
        links = inward.union(outward)
        if not len(links) or not borders.loc[links].fixed_trade.all() or not lo[links].equals(hi[links]):
            raise ValueError("Expected fixed commercial positions")
        requirement = demand[area] + lo[outward].sum(axis=1) - lo[inward].sum(axis=1) - imports[area]
        capability = available.loc[:, offers.area.eq(area)].sum(axis=1)
        gap = (requirement-capability).clip(lower=0.)
        rows = balance.loc[balance.area.eq(area)].set_index("utc_start", verify_integrity=True)
        for actual, expected in ((rows.unserved_mw, np.minimum(gap, demand[area])),
                                 (rows.unmodelled_generation_mw, (gap-demand[area]).clip(lower=0.)),
                                 (rows.unmodelled_absorption_mw, (-requirement).clip(lower=0.))):
            if not rows.index.equals(demand.index) or not np.allclose(actual, expected, rtol=0, atol=1e-5):
                raise ValueError("Fixed trade shortage does not match input capacity")
        results[area] = {"deficit_mwh": float(gap.sum()/4), "quarters": int(gap.gt(1e-5).sum()),
                         "peak_mw": float(gap.max()), "excess_mwh": float((-requirement).clip(lower=0.).sum()/4)}
    return results


def validate_metrics(solution, observations, offers, row):
    actual, pairs, production, trades = observations
    prices = solution["balance"].pivot(index="utc_start", columns="area", values="simulated_price_eur_per_mwh")
    errors = prices[actual.columns]-actual
    spreads = np.column_stack([errors[a]-errors[b] for a, b in pairs])
    output = solution["dispatch"]
    by_fuel = np.column_stack([output.loc[:, offers.country.eq(a) & offers.fuel.eq(b)].sum(axis=1)
                               for a, b in production.columns])
    gen = by_fuel-production.to_numpy()
    flows = solution["transfers"][trades.columns]-trades
    for name, delta, suffix in (("price_eur_per_mwh", errors.values, ""), ("spread_eur_per_mwh", spreads, ""),
                                ("generation", gen[np.isfinite(production.values)], "_mw"),
                                ("free_exchanges", flows.values, "_mw")):
        stats = row[name]
        if (stats["count"] != delta.size or not np.isfinite(delta).all()
                or abs(stats["mae"+suffix]-np.abs(delta).mean()) > 1e-7
                or abs(stats["bias"+suffix]-delta.mean()) > 1e-7):
            raise ValueError("Unreproduced market score")


def verify(first, second, output, data=Path("data"), reference=REFERENCE, attempts=2):
    if first.samefile(second):
        raise ValueError("Require two separate market runs")
    proof, model, archive, trade, evidence = prepare(reference, data)
    obs = _panel(archive, reference, json.loads((reference/"comparison.json").read_bytes()))
    direct = direct_imports(data, evidence, trade)
    reports = [json.loads((f/"replay.json").read_bytes()) for f in (first, second)]
    net, sources = validation(data, attempts)
    comparison = compare(trade, evidence, net, sources)
    header = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_development_only",
              "march_comparison_sha256": proof, "quarters": len(CLOCK), "areas": 47, "corridors": 92,
              "boundary_trade": evidence, "validation_sources": sources, "commercial_vs_observations": comparison}
    for report in reports:
        if (set(report["cases"]) != set(CASES) or any(report[k] != v for k, v in header.items())):
            raise ValueError("Unmatched market evidence or scope")
    verified = verify_cases(first, second, reports, reference, model, obs, direct, CASES, CLOCK)
    counts = {kind: sum(v[kind]["count"] for v in comparison.values()) for kind in ("A09", "A11")}
    results = {"schema_version": 1, "purpose": header["purpose"], "forecast_eligible": False,
               "replay_sha256": [_sha256(f/"replay.json") for f in (first, second)],
               "matching_market_exports": 3*len(CASES), "native_reporters": len(evidence["matching_reporters"]),
               "native_comparisons": counts, "cases": verified}
    with output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(results, out, indent=2, allow_nan=False)
        out.write("\n")


def verify_cases(first, second, reports, reference, model, obs, direct, cases, clock):
    if first.samefile(second) or len(reports) != 2 or any(set(r["cases"]) != set(cases) for r in reports):
        raise ValueError("Require two separate market runs with the intended cases")
    verified = {}
    for case, partners in cases.items():
        imports = pd.DataFrame(0., index=clock, columns=model[0].columns)
        for (area, partner), values in direct.items():
            if partner in partners:
                imports[area] += values
        tables = []
        runtimes = []
        for folder, report in zip((first, second), reports, strict=True):
            row = report["cases"][case]
            if (not np.isfinite(row["solve_seconds"]) or row["solve_seconds"] <= 0.
                    or row["partners"] != list(partners) or row["files"] != reports[0]["cases"][case]["files"]
                    or set(row["files"]) != {"balance", "dispatch", "transfers"}):
                raise ValueError("Unmatched commercial cases, timing or market exports")
            solution = read_tables(folder/case, row["files"])
            if case == "reference" and _control(reference/"joint", solution) != report["control_differences"]:
                raise ValueError("Changed original market")
            result = assess(solution, model, obs, imports if partners else None, clock=clock)
            if any(row[k] != v for k, v in result.items()):
                raise ValueError("Unreproduced market replay metrics")
            tables.append(solution)
            runtimes.append(row["solve_seconds"])
        validate_metrics(tables[0], obs, model[1], row)
        verified[case] = {"solve_seconds": runtimes, "input_deficits": shortages(model, tables[0]["balance"], imports)}
    return verified


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first", required=True, type=Path)
    parser.add_argument("--second", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--attempts", type=int, default=2)
    verify(**vars(parser.parse_args()))
