"""Audit every committed planning quarter against the registered network and electrical node balances."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
from scipy import sparse

from euroenergy.planning_identity import REGISTRY, bind_scenario, read_identity
from euroenergy.scenario_run import (
    ARCHIVE_NAME, BALANCE_FIELDS, INDEX_NAME, _load_archive_window, _read_archive_index,
    _scenario_market, _stores, _timeline_profiles,
)
from euroenergy.sources import _sha256


def _incidence(areas, nodes):
    pos = areas.get_indexer(nodes)
    if np.any(pos < 0):
        raise ValueError("Unassigned market endpoint")
    return sparse.csr_matrix((np.ones(len(pos)), (pos, np.arange(len(pos)))), shape=(len(areas), len(pos)))


def _annual_limits(config, corridors):
    # Both hourly ERAA anchors share the leap status of their repeated calendar years
    # only sometimes. Precompute the 365- and 366-day lookups used in the scenario.
    result = {}
    for year, profile in config["profiles"].items():
        bounds = []
        for field in ("lower_mw", "upper_mw"):
            series = [np.atleast_1d(profile[field][k]) for k in corridors]
            rows = max(map(len, series))
            if rows not in (1, 8760, 8784) or any(len(v) not in (1, rows) for v in series):
                raise ValueError("Unexpected planning limit cadence")
            bounds.append(np.column_stack([np.broadcast_to(v, rows) for v in series]))
        result[year] = bounds
    return result


def _check_limits(data, year, limits, clocks, begin, end, rows):
    for key, values in zip(("lower", "upper"), limits[year], strict=True):
        expected = values[clocks[len(values)][begin:end]] if len(values) > 1 else values
        if not np.allclose(data[key][rows], expected, atol=1e-6, rtol=0):
            raise ValueError(f"{year} archived {key} MW differ from published directional limits")
    flow = data["exchange"][rows]
    if (flow < data["lower"][rows] - 1e-5).any() or (flow > data["upper"][rows] + 1e-5).any():
        raise ValueError(f"Transfer outside {year} directional limits")


def _aggregate(arrays, charge_map, gen_map, transfer_map):
    generation = (gen_map @ arrays["generation"].T).T
    charge, discharge = ((charge_map @ arrays[key].T).T for key in ("charge", "discharge"))
    imports = (transfer_map @ arrays["exchange"].T).T
    injection, absorption = (arrays[k] for k in BALANCE_FIELDS)
    residual = generation + discharge - charge + imports + injection - absorption + arrays["unserved"] - arrays["demand"]
    maximum = float(np.abs(residual).max())
    if not np.isfinite(maximum) or maximum > 1e-5:
        raise ValueError("Planning node energy balance failed")
    return maximum, {
        "demand_mwh": arrays["demand"], "generation_mwh": generation, "charge_mwh": charge,
        "discharge_mwh": discharge, "net_imports_mwh": imports, "unserved_mwh": arrays["unserved"],
        "artificial_supply_mwh": injection, "artificial_absorption_mwh": absorption,
    }


def audit(plan, inputs, root, output):
    from euroenergy.scenario_run import _profile_clocks

    identity = read_identity(plan)
    summary = json.loads((root / "summary.json").read_bytes())
    if summary["variants"] or _sha256(inputs) != summary["scenario_sha256"]:
        raise ValueError("Expected the matching unmodified scenario input")
    start, stop = pd.Timestamp(summary["start"]), pd.Timestamp(summary["end_exclusive"])
    calendar = _read_archive_index(root, summary)
    config = json.loads(inputs.read_bytes())
    assignment = bind_scenario(identity, config, start, stop)
    market = _scenario_market(config, start)
    stores = _stores(config["storage"])
    areas, borders = market.areas, market.corridors
    if (list(areas) != summary["areas"] or summary["offers"] != len(market.offers)
            or summary["storage_units"] != len(stores) or summary["corridors"] != len(borders)):
        raise ValueError("Archive and market inventories differ")
    gen_map = _incidence(areas, market.offers.area)
    charge_map = _incidence(areas, stores.area)
    transfer_map = _incidence(areas, borders.destination) - _incidence(areas, borders.origin)
    timeline = pd.date_range(start, stop, freq="15min", inclusive="left")
    labels = _timeline_profiles(config["phases"], config["profiles"], timeline)
    clocks = {k: v for k, v in _profile_clocks(timeline).items() if k in (8760, 8784)}
    limits = _annual_limits(config, borders.index)
    del config
    phase_records, quantities, flows = {}, {}, {}
    by_node = {n: z for z, n in identity["bidding_zone_to_node"].items()}
    report = {"schema_version": 1, "assignment": assignment, "start": summary["start"],
              "end_exclusive": summary["end_exclusive"], "scenario_sha256": summary["scenario_sha256"],
              "index_sha256": _sha256(root / INDEX_NAME), "summary_sha256": _sha256(root / "summary.json"),
              "areas": len(areas), "offers": len(market.offers), "storage_units": len(stores),
              "corridors": len(borders), "phases": phase_records, "quarters": len(timeline)}
    width = {"price": len(areas), "demand": len(areas), "unserved": len(areas),
             "generation": len(market.offers), "charge": len(stores), "discharge": len(stores),
             "exchange": len(borders), "lower": len(borders), "upper": len(borders),
             **dict.fromkeys(BALANCE_FIELDS, len(areas))}
    offset = 0
    with ZipFile(root / ARCHIVE_NAME) as archive:
        names = archive.namelist()
        if (len(set(names)) != len(names)
                or set(names) != {f"windows/{i}.npz" for i in range(1, summary["solved_windows"] + 1)}):
            raise ValueError("Missing or repeated scenario archive windows")
        for index, entry in enumerate(calendar.itertuples(index=False)):
            n = entry.intervals
            data = _load_archive_window(archive, entry.window, width, True)
            for k, values in data.items():
                values = data[k] = values[:n]
                if values.shape != (n, width[k]) or not np.isfinite(values).all():
                    raise ValueError(f"Invalid {k} in window {entry.window}")
            deviation, measures = _aggregate(data, charge_map, gen_map, transfer_map)
            i = 0
            while i < n:
                year = labels[offset+i]
                j = i + 1
                while j < n and labels[offset+j] == year:
                    j += 1
                rows = slice(i, j)
                _check_limits(data, year, limits, clocks, offset+i, offset+j, rows)
                if year not in phase_records:
                    phase_records[year] = {"quarters": 0, "max_balance_error_mw": 0.}
                    quantities[year] = {k: np.zeros(len(areas)) for k in measures}
                    flows[year] = np.zeros(len(borders))
                phase = phase_records[year]
                phase["quarters"] += j - i
                phase["max_balance_error_mw"] = max(deviation, phase["max_balance_error_mw"])
                for key, value in measures.items():
                    quantities[year][key] += value[rows].sum(axis=0) / 4.
                flows[year] += abs(data["exchange"][rows]).sum(axis=0) / 4.
                i = j
            offset += n
            if (index + 1) % 1000 == 0:
                print(offset, "quarters reconciled", flush=True)
    total = 0.
    for year, phase in phase_records.items():
        by_metric = quantities[year]
        phase["totals"] = {k: float(v.sum()) for k, v in by_metric.items()}
        total += phase["totals"]["unserved_mwh"]
        active = next(set(p["active_corridors"]) for p in identity["phases"] if p["profile"] == year)
        linked = {n for link in active for n in link.split("--")}
        phase["active_corridors"] = len(active)
        phase["nodes_with_connected_path"] = len(linked)
        phase["used_corridors"] = int((flows[year] > 1e-5).sum())
        phase["nodes"] = {
            node: {"historical_reference": by_node.get(node), "connected": node in linked,
                   **{k: float(v[i]) for k, v in by_metric.items()}}
            for i, node in enumerate(areas)}
        phase["reference_totals"] = {
            k: float(v[areas.isin(by_node)].sum()) for k, v in by_metric.items()}
    if not np.isclose(total, summary["market_unserved_mwh"], rtol=0, atol=.001) or offset != len(timeline):
        raise ValueError("Area audit does not reproduce the archived unserved energy or timeline")
    report.update(unserved_mwh=total, windows=len(calendar), archive_sha256=_sha256(root / ARCHIVE_NAME))
    with output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--planning-registry", type=Path, default=REGISTRY)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--scenario-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    audit(args.planning_registry, args.inputs, args.scenario_dir, args.output)
