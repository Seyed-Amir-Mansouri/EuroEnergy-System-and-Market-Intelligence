"""Compare committed prefixes or completed trajectories of the 2026 closed-loop experiment."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
from scipy import sparse

from euroenergy.closed_loop_benchmark import ENVELOPE, INPUTS
from euroenergy.planning_evidence import REFERENCE
from euroenergy.scenario_run import (
    ARCHIVE_NAME, BALANCE_FIELDS, INDEX_NAME, MARKET_INPUT_FIELDS, PER_DAY, _load_archive_window, _read_archive_index,
    _scenario_market, _stores,
)
from euroenergy.sources import _sha256


REFERENCE_REPORT = Path("docs/benchmarks/planning-bridge-2026-2050.json")
FIELDS = ("price", "unserved", "generation", "exchange", "charge", "discharge", "initial_mwh", "energy", "inflow_mw",
          *MARKET_INPUT_FIELDS, *BALANCE_FIELDS)


def _windows(folder, reviewed, *, control):
    checkpoint = folder / "checkpoint.json"
    if control:
        for path, key in ((ARCHIVE_NAME, "archive_sha256"), (INDEX_NAME, "index_sha256"), ("summary.json", "summary_sha256")):
            if _sha256(folder / path) != reviewed[key]:
                raise ValueError(f"Different control archive {path}")
    if not control and checkpoint.exists():
        manifest = json.loads(checkpoint.read_bytes())
        settings, progress = manifest["settings"], manifest["progress"]
        for name in (ARCHIVE_NAME, INDEX_NAME):
            if manifest["sha256"][name] != _sha256(folder / name):
                raise ValueError(f"Invalid recovered archive {name}")
        if (settings["use_cache"] or progress["reused"] or settings["planning_registry_sha256"]
                != reviewed["assignment"]["canonical_sha256"]):
            raise ValueError("Wrong checkpoint solver or geography")
        stop = pd.Timestamp(settings["start"]) + pd.Timedelta(minutes=15 * progress["offset"])
        summary = {**settings, "export_format": "window_archive_v1", "intervals": progress["offset"],
                   "end_exclusive": stop.isoformat(), "solved_windows": progress["solved"]}
    else:
        summary = settings = json.loads((folder / "summary.json").read_bytes())
        if not control:
            audit = json.loads((folder.parent / "continuous-audit.json").read_bytes())
            if (audit["archive_sha256"] != _sha256(folder / ARCHIVE_NAME) or audit["index_sha256"] != _sha256(folder / INDEX_NAME)
                    or audit["configuration_sha256"] != INPUTS["split"] or audit["quarters"] != reviewed["quarters"]
                    or audit["planning_assignment"] != reviewed["assignment"]):
                raise ValueError("Completed trajectory needs a matching physical audit")
    if (settings["scenario_sha256"] != (REFERENCE if control else INPUTS["split"]) or settings["lookahead_hours"] != 48
            or settings["variants"] or any(settings[k] != v for k, v in ENVELOPE.items())):
        raise ValueError("Unmatched input, chronology or solver settings")
    index = _read_archive_index(folder, summary)
    if not index.intervals.eq(PER_DAY).all() or index.window.tolist() != list(range(1, len(index) + 1)):
        raise ValueError("Expected distinct contiguous 96-quarter windows")
    return index


def _batch(source, window, previous, count):
    payload = _load_archive_window(source, window, FIELDS, True)
    if previous is not None and not np.allclose(payload["initial_mwh"], previous, atol=1e-5, rtol=0):
        raise ValueError(f"Discontinuous storage at window {window}")
    block = {k: v[:PER_DAY] for k, v in payload.items() if k != "initial_mwh"}
    if any(len(v) != PER_DAY or not np.isfinite(v).all() for v in block.values()):
        raise ValueError("Invalid daily values")
    if block["price"].shape != (PER_DAY, count) or block["unserved"].shape != block["price"].shape:
        raise ValueError("Unmatched area count")
    return block


def _common_inputs(a, b):
    for field in (*MARKET_INPUT_FIELDS, "inflow_mw"):
        if not np.array_equal(a[field], b[field]):
            raise ValueError(f"Unmatched {field} in the paired run")


def _totals(block):
    return np.array([block[key].sum() / 4 for key in ("charge", "discharge", *BALANCE_FIELDS)])


def _maps(path, areas):
    if _sha256(path) != REFERENCE:
        raise ValueError("Wrong offer or storage locations")
    config = json.loads(path.read_bytes())
    market = _scenario_market(config, pd.Timestamp(ENVELOPE["start"]))
    stores = _stores(config["storage"])
    if list(market.areas) != areas or market.variable_columns.size:
        raise ValueError("Expected fixed electricity transfers in the reference area order")
    buses = pd.Index(areas).get_indexer(stores.area)
    if np.any(buses < 0):
        raise ValueError("Unassigned storage area")
    storage = sparse.csc_matrix((np.ones(len(stores)), (buses, np.arange(len(stores)))), shape=(len(areas), len(stores)))
    size = len(config["market"]["offers"])
    return ((market.balance[:, :size], market.balance[:, size + len(areas):], storage),
            list(config["market"]["corridors"]), list(stores.index))


def supply_changes(a, b, maps):
    """Signed additions to supply in MWh on quarters with worsening or improving unserved load."""
    generation, transfers, storage = maps
    change = b["unserved"] - a["unserved"]
    supply = np.stack([
        (generation @ (b["generation"] - a["generation"]).T).T,
        (transfers @ (b["exchange"] - a["exchange"]).T).T,
        (storage @ (b["discharge"] - a["discharge"] - b["charge"] + a["charge"]).T).T,
        b[BALANCE_FIELDS[0]] - a[BALANCE_FIELDS[0]] - b[BALANCE_FIELDS[1]] + a[BALANCE_FIELDS[1]],
    ])
    if not np.allclose(supply.sum(axis=0) + change, 0, atol=1e-5, rtol=0):
        raise ValueError("Generation, imports and storage fail to explain the change in shortfall")
    return np.stack([(supply * mask).sum(axis=1) / 4 for mask in (change > 1e-5, change < -1e-5)])


def trace_increases(a, b, maps, links, stores, traces):
    """Measure which connected links and storage assets changed during local increases."""
    _, flows, location = maps
    delta = b["unserved"] - a["unserved"]
    for i in np.flatnonzero((delta > 1e-5).any(axis=0)):
        mask = delta[:, i] > 1e-5
        trace = traces.setdefault(i, Counter())
        trace["quarters"] += int(mask.sum())
        trace["same_zonal_price_quarters"] += int((abs(b["price"][mask, i] - a["price"][mask, i]) < 1e-6).sum())
        trace["same_system_shortfall_quarters"] += int((abs(delta[mask].sum(axis=1)) < 1e-5).sum())
        trace["local_increase_mwh"] += float(delta[mask, i].sum()) / 4
        trace["system_change_mwh"] += float(delta[mask].sum()) / 4
        for j in flows.getrow(i).indices:
            sign = flows[i, j]
            change = sign * (b["exchange"][mask, j] - a["exchange"][mask, j])
            active = abs(change) > 1e-5
            if active.any():
                trace[f"net_import_change_mwh/{links[j]}"] += float(change.sum()) / 4
                limit = b["upper" if sign > 0 else "lower"][mask, j]
                bound = abs(b["exchange"][mask, j] - limit) < 1e-5
                trace[f"changed_flow_quarters/{links[j]}"] += int(active.sum())
                trace[f"at_import_limit_after_change/{links[j]}"] += int((active & bound).sum())
        for j in location.getrow(i).indices:
            for name in ("charge", "discharge"):
                change = b[name][mask, j] - a[name][mask, j]
                if (abs(change) > 1e-5).any():
                    trace[f"{name}_change_mwh/{stores[j]}"] += float(change.sum()) / 4


def _event_windows(left, right, days, index, stores, areas):
    """Audit the active constraints for regressions in the opening 180 days."""
    events = []
    fields = ("initial_mwh", "energy", "minimum_energy_mwh", "discharge_limit_mw", "discharge")
    for day, affected in days.items():
        windows = [_load_archive_window(archive, day, fields, True) for archive in (left, right)]
        for area, indices in affected.items():
            if area not in areas:
                continue
            start = index.utc_start.iloc[day - 1]
            row = {"area": area, "window": day, "start_utc": start.isoformat(),
                   "worse_quarters_utc": [(start + pd.Timedelta(minutes=15 * i)).isoformat() for i in indices]}
            if area in ("NOS1", "NOS2"):
                for name in ("NOS1:HRI", "NOS2:HRI"):
                    j = stores.index(name)
                    for label, window in zip(("control", "split"), windows, strict=True):
                        headroom = window["discharge_limit_mw"][indices, j] - window["discharge"][indices, j]
                        row.setdefault(name, {})[label] = {
                            "initial_mwh": round(float(window["initial_mwh"][j]), 3),
                            "minimum_turbine_headroom_mw": round(float(headroom.min()), 3),
                            "lookahead_end_mwh": round(float(window["energy"][-1, j]), 3),
                            "lookahead_end_minimum_mwh": round(float(window["minimum_energy_mwh"][-1, j]), 3),
                        }
            events.append(row)
    return events


def compare_payloads(reference, rebuilt, days):
    """Include the full lookahead in each daily control comparison, including incoming stocks."""
    digest = hashlib.sha256()
    for day in range(1, days + 1):
        name = f"windows/{day}.npz"
        original = reference.read(name)
        if original != rebuilt.read(name):
            raise ValueError(f"Different control payload in window {day}")
        digest.update(hashlib.sha256(original).digest())
    return {"identical_full_windows": days, "ordered_payload_hashes_sha256": digest.hexdigest()}


def _rerun_control(reference, directory, days):
    summary = json.loads((directory / "summary.json").read_bytes())
    audit = json.loads(directory.with_name(directory.name + "-audit.json").read_bytes())
    verified = json.loads(REFERENCE_REPORT.read_bytes())["continuous"]
    if (summary["scenario_sha256"] != INPUTS["control"] or summary["variants"] or summary["lookahead_hours"] != 48
            or summary["storage_minimum_envelope_utc"] != ENVELOPE or summary["start"] != ENVELOPE["start"]
            or audit["planning_assignment"] != verified["assignment"] or audit["configuration_sha256"] != INPUTS["control"]
            or audit["archive_sha256"] != _sha256(directory / ARCHIVE_NAME)
            or audit["index_sha256"] != _sha256(directory / INDEX_NAME) or audit["quarters"] < (days + 1) * PER_DAY):
        raise ValueError("Unverified control reproduction or incomplete lookahead")
    index = _read_archive_index(directory, summary)
    if not index.intervals.eq(PER_DAY).all() or index.window.tolist() != list(range(1, len(index) + 1)):
        raise ValueError("Unexpected order of control windows")
    with ZipFile(reference / ARCHIVE_NAME) as left, ZipFile(directory / ARCHIVE_NAME) as right:
        return compare_payloads(left, right, days)


def compare(control, revised, days):
    reviewed = json.loads(REFERENCE_REPORT.read_bytes())["continuous"]
    base = _windows(control, reviewed, control=True)
    split = _windows(revised, reviewed, control=False)
    if not 0 < days <= min(len(base), len(split)) or not base.iloc[:days].equals(split.iloc[:days]):
        raise ValueError("No complete common period of the specified length")
    areas = json.loads((control / "summary.json").read_bytes())["areas"]
    count = len(areas)
    if count != reviewed["areas"] or len(set(areas)) != count:
        raise ValueError("Inconsistent planning areas")
    deficit = np.zeros((2, count))
    hours = np.zeros((2, count))
    power = np.zeros((2, 4))
    price = np.zeros(count)
    maps, links, stores = _maps(control.parent / "continuous-inputs/scenario.json", areas)
    traces = {}
    affected = {}
    components = np.zeros((2, 4, count))
    flow = 0.
    earlier = [None, None]
    digests = [hashlib.sha256(), hashlib.sha256()]
    with ZipFile(control / ARCHIVE_NAME) as left, ZipFile(revised / ARCHIVE_NAME) as right:
        for day in range(1, days + 1):
            pairs = [_batch(f, day, earlier[i], count) for i, f in enumerate((left, right))]
            _common_inputs(*pairs)
            components += supply_changes(*pairs, maps)
            trace_increases(*pairs, maps, links, stores, traces)
            if days == 180:
                worse = pairs[1]["unserved"] - pairs[0]["unserved"] > 1e-5
                if worse.any():
                    affected[day] = {areas[i]: np.flatnonzero(worse[:, i]).tolist()
                                     for i in np.flatnonzero(worse.any(axis=0))}
            for i, data in enumerate(pairs):
                earlier[i] = data["energy"][-1]
                for values in data.values():
                    digests[i].update(np.ascontiguousarray(values, dtype="<f8").tobytes())
                deficit[i] += data["unserved"].sum(axis=0) / 4
                hours[i] += (data["unserved"] > 1e-5).sum(axis=0) / 4
                power[i] += _totals(data)
            price += np.abs(pairs[1]["price"] - pairs[0]["price"]).sum(axis=0)
            flow += float(np.abs(pairs[1]["exchange"] - pairs[0]["exchange"]).sum()) / 4
        regressions = {areas[i] for i in np.flatnonzero(deficit[1] - deficit[0] > 1e-5)}
        events = _event_windows(left, right, affected, base, stores, regressions)
    price /= PER_DAY * days
    changes = deficit[1] - deficit[0]
    by_area = {area: {"control_mwh": round(deficit[0, i], 3), "split_mwh": round(deficit[1, i], 3),
                      "change_mwh": round(changes[i], 3), "control_hours": hours[0, i], "split_hours": hours[1, i],
                      "mean_absolute_price_change_eur_per_mwh": round(price[i], 6)}
               for i, area in enumerate(areas) if deficit[:, i].max() > 1e-5}
    totals = {}
    labels = ("generation_mwh", "net_imports_mwh", "net_storage_mwh", "net_artificial_mwh")
    for area, metrics in by_area.items():
        idx = areas.index(area)
        if changes[idx] > 1e-5:
            metrics["increase_detail"] = {key: round(value, 3) for key, value in sorted(traces[idx].items())}
        for i, key in enumerate(("higher_shortfall_quarters", "lower_shortfall_quarters")):
            parts = components[i, :, idx]
            if np.abs(parts).max() > 1e-5:
                metrics[key] = dict(zip(labels, parts.round(3), strict=True))
    for i, label in enumerate(("control", "split")):
        totals[label] = {"committed_data_sha256": digests[i].hexdigest(), "unserved_mwh": round(deficit[i].sum(), 3),
                         "charge_mwh": round(power[i, 0], 3), "discharge_mwh": round(power[i, 1], 3),
                         "artificial_supply_mwh": round(power[i, 2], 3), "artificial_absorption_mwh": round(power[i, 3], 3)}
    return {"schema_version": 1, "control_sha256": REFERENCE, "split_sha256": INPUTS["split"],
            "start": base.utc_start.iloc[0].isoformat(), "end_exclusive": base.utc_end.iloc[days-1].isoformat(),
            "quarters": PER_DAY * days, "complete_horizon": PER_DAY * days == reviewed["quarters"],
            "areas": count, **totals, "unserved_change_mwh": round(changes.sum(), 3),
            "areas_with_higher_unserved": int((changes > 1e-5).sum()), "areas_with_lower_unserved": int((changes < -1e-5).sum()),
            "increases_mwh": round(np.maximum(changes, 0).sum(), 3), "reductions_mwh": round(-np.minimum(changes, 0).sum(), 3),
            "mean_absolute_price_change_eur_per_mwh": round(price.mean(), 6),
            "sum_absolute_corridor_change_mwh": round(flow, 3), "areas_with_unserved_energy": by_area,
            "opening_regression_events": events if days == 180 else None}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--split", type=Path, required=True)
    parser.add_argument("--days", type=int, required=True)
    parser.add_argument("--rerun-control", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = compare(args.control, args.split, args.days)
    if args.rerun_control:
        result["control_rerun"] = _rerun_control(args.control, args.rerun_control, args.days)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(result["quarters"], "quarters", result["unserved_change_mwh"], "MWh change in unserved energy")
