"""Reconcile two March NOS3 sensitivities against their archived controls and 2040 WS065."""

import argparse
import json
from contextlib import ExitStack
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.chronological import HOURS
from euroenergy.planning_identity import REGISTRY, metadata, read_identity
from euroenergy.scenario_run import (
    ARCHIVE_NAME, BALANCE_FIELDS, DATED_STORAGE_FIELDS, INDEX_NAME, MARKET_INPUT_FIELDS,
    _load_archive_window, _read_archive_index,
)
from euroenergy.sources import _sha256
from euroenergy.stock_reference import CASES, NVE, SOURCE_HASH, STORE, norwegian_history, reconstruct
from euroenergy.tyndp_kpi import _hourly_price_references


CONTROL = {
    2040: "b5905f36dcc880a749c398a44d2cf6ed93bebfd2cf2e350fa26d484e8e348bc5",
    2041: "25777a41d78021589651089ee1748d9ca6d62242f35fad4b540a905dd79565e4",
}
WS065 = "b1e70c74f63147dfb9e73e02c995e167df93b70e79e675316d45d9cd43ba2047"
ROLES = ("control", "NO3", "NO5")
HARD = (*MARKET_INPUT_FIELDS, *DATED_STORAGE_FIELDS, "inflow_mw")
TARGET = "reservoir_minimum_target_mwh"
PENALTY = "reservoir_minimum_penalty_eur_per_mwh"
RESULTS = ("price", "unserved", "energy", "demand", *BALANCE_FIELDS)
MARCH = 31 * 96


def _read(path):
    return json.loads(path.read_bytes())


def _reference(path, areas):
    if _sha256(path) != WS065:
        raise ValueError("Unexpected 2040 weather scenario archive")
    dates = pd.date_range("2040-03-01T00:00Z", periods=MARCH, freq="15min")
    hours = pd.date_range("2040-01-01T00:00Z", "2041-01-01T00:00Z", freq="h", inclusive="left")
    hours = hours[(hours.month != 2) | (hours.day != 29)]
    indices = hours.get_indexer(dates.floor("h"))
    mappings, prices, load, unmatched = _hourly_price_references(path, 2040, areas)
    if (indices < 0).any() or unmatched[indices].any() or not set(load) <= set(mappings):
        raise ValueError("Incomplete March 2040 TYNDP reference")
    return mappings, prices, load, indices


def _score(data, mappings, prices, load, indices):
    total = weighted = 0.
    local = None
    for area, columns in mappings.items():
        demand = np.maximum(0., data["demand"][:len(indices), columns])
        zonal = data["price"][:len(indices), columns]
        weight = demand.sum(axis=1)
        model = np.divide((demand * zonal).sum(axis=1), weight, out=zonal.mean(axis=1), where=weight > 0)
        reference = prices[area][indices]
        error = abs(model - reference)
        if area == "NOS3":
            local = float(error.mean())
        if area in load:
            native = load[area][indices] * HOURS
            if (native < 0).any():
                raise ValueError("Negative native load weight")
            total += native.sum()
            weighted += native @ error
    if local is None or total <= 0 or not np.isfinite([total, weighted, local]).all():
        raise ValueError("Missing or invalid WS065 observations")
    return {"nos3_mae_eur_per_mwh": local, "eu27_native_load_mwh": float(total),
            "eu27_mae_eur_per_mwh": float(weighted / total), "native_areas": len(load)}


def _verify(root, audit, digest, start, stop):
    summary = _read(root / "summary.json")
    quarters = int((stop - start) // pd.Timedelta(minutes=15))
    if (summary["scenario_sha256"] != digest or audit["configuration_sha256"] != digest
            or audit["index_sha256"] != _sha256(root / INDEX_NAME)
            or audit["archive_sha256"] != _sha256(root / ARCHIVE_NAME)
            or (summary["intervals"], audit["quarters"], summary["lookahead_hours"]) != (quarters, quarters, 48)
            or any(pd.Timestamp(obj["start"]) != start or pd.Timestamp(obj["end_exclusive"]) != stop
                   for obj in (summary, audit))
            or any(not 0 <= v <= 1e-5 for k, v in audit.items() if k.startswith("max_"))):
        raise ValueError(f"{root} is not the expected audited run")
    return summary


def _difference(left, right, field):
    if left.shape != right.shape:
        raise ValueError(f"Different {field} shape")
    delta = float(np.max(abs(left - right)))
    if not 0 <= delta <= 1e-6:
        raise ValueError(f"Changed {field} outside the NOS3 intervention")
    return delta


def _compare(blocks, column, first, maxima, expected=None):
    control, previous, current = blocks
    for field in (*HARD, *(["initial_mwh"] if first else [])):
        gap = max(_difference(control[field], trial[field], field) for trial in (previous, current))
        maxima[field] = max(maxima.get(field, 0), gap)
    for field in (TARGET, PENALTY):
        other = np.arange(control[field].shape[1]) != column
        for trial in (previous, current):
            _difference(control[field][:, other], trial[field][:, other], field)
        if np.any(control[field][:, column]):
            raise ValueError("Control already has NOS3 targets")
    _difference(previous[PENALTY], current[PENALTY], PENALTY)
    for j, trial in enumerate((previous, current)):
        schedule = trial[TARGET][:, column]
        if expected is None:
            close = np.arange(len(schedule)) % 96 == 95
        else:
            _difference(schedule, expected[:, j], TARGET)
            close = expected[:, j] > 0.
        if not (np.isfinite(schedule).all() and (schedule[close] > 0.).all()
                and (schedule[~close] == 0.).all() and (trial[PENALTY][close, column] == 30.).all()):
            raise ValueError("Incorrect NOS3 reserve close or cost")
    return abs(previous[TARGET][:, column] - current[TARGET][:, column])


def _windows(roots, summaries, slot, *, expected=None, opening=None):
    calendar = [_read_archive_index(root, summary) for root, summary in zip(roots, summaries, strict=True)]
    if not all(index.equals(calendar[0]) for index in calendar) or not calendar[0].intervals.eq(96).all():
        raise ValueError("Different window chronology")
    if expected is not None and expected.shape != (len(calendar[0]) * 96, 2):
        raise ValueError("Missing daily target rows")
    collected = [{k: [] for k in RESULTS} for _ in roots]
    maxima, changes = {}, []
    fields = (*dict.fromkeys((*HARD, *RESULTS)), TARGET, PENALTY, "initial_mwh")
    with ExitStack() as stack:
        archives = [stack.enter_context(ZipFile(root / ARCHIVE_NAME)) for root in roots]
        for i, row in enumerate(calendar[0].itertuples(index=False)):
            blocks = [_load_archive_window(archive, row.window, fields, True) for archive in archives]
            for block, samples in zip(blocks, collected, strict=True):
                for key in fields:
                    if key != "initial_mwh":
                        block[key] = block[key][:row.intervals]
                for key in RESULTS:
                    samples[key].append(block[key])
            if i == 0 and opening is not None:
                _difference(blocks[0]["initial_mwh"], opening, "opening stocks")
            targets = None if expected is None else expected[i*96:(i+1)*96]
            changes.append(_compare(blocks, slot, i == 0, maxima, targets))
    return [{k: np.concatenate(v) for k, v in run.items()} for run in collected], maxima, np.concatenate(changes)


def _metrics(data, audit, area, slot, reference):
    results = {"archive_sha256": audit["archive_sha256"], "index_sha256": audit["index_sha256"],
               "configuration_sha256": audit["configuration_sha256"],
               "physical_residuals": {k: v for k, v in audit.items() if k.startswith("max_")},
               "soft_reserve_full_period": audit["reservoir_target_checks"][STORE]}
    for label, period in (("march", slice(0, MARCH)), ("april_1_2", slice(MARCH, None))):
        loss = data["unserved"][period]
        results[label] = {"quarters": len(loss), "unserved_mwh": float(loss.sum() * HOURS),
                          "nos3_unserved_mwh": float(loss[:, area].sum() * HOURS),
                          "nos3_mean_eur_per_mwh": float(data["price"][period, area].mean()),
                          "end_stock_mwh": float(data["energy"][period, slot][-1]),
                          **{k.removesuffix("_mw") + "_mwh": float(data[k][period].sum() * HOURS)
                             for k in BALANCE_FIELDS}}
    if reference is not None:
        results["march"]["WS065"] = _score(data, *reference)
    if abs(data["unserved"].sum() * HOURS - audit["market_unserved_mwh"]) > 1e-5:
        raise ValueError("Different unserved energy in audit")
    return results


def compare(prior, year, work, reference, nve, registry):
    prefix = f"continuous-{year}-march-nos3-observed-target"
    new = work / f"no5-{year}"
    payload, evidence = reconstruct(prior, year, nve, registry)
    del payload
    if (_read(new / "evidence.json") != evidence
            or evidence["corrected_input_sha256"] != _sha256(new / "scenario.json")
            or CONTROL[year] != _sha256(prior / f"{prefix}-control.json")):
        raise ValueError("Changed inputs or provenance")
    roots = [prior / f"{prefix}-control", prior / f"{prefix}-target", new / "trial"]
    previous = _read(prior / f"{prefix}.paired-input-audit.json")["physical_audits"]
    audits = [previous["control"], previous["target"], _read(new / "physical.json")]
    digests = [CONTROL[year], CASES[year], evidence["corrected_input_sha256"]]
    start, stop = pd.Timestamp(f"{year}-03-01T00:00Z"), pd.Timestamp(f"{year}-04-03T00:00Z")
    summaries = [_verify(root, audit, digest, start, stop)
                 for root, audit, digest in zip(roots, audits, digests, strict=True)]
    areas = summaries[0]["areas"]
    stores = list(summaries[0]["end_storage_mwh"])
    if (summaries[2]["planning_assignment"] != metadata(read_identity(registry))
            or audits[2]["planning_assignment"] != summaries[2]["planning_assignment"]
            or len(stores) != 141 or len(areas) != 120
            or any(s["areas"] != areas or list(s["end_storage_mwh"]) != stores for s in summaries)):
        raise ValueError("Changed geography or order of assets")
    slot, area = stores.index(STORE), areas.index("NOS3")
    data, maxima, changes = _windows(roots, summaries, slot)
    if (int((changes > 1e-6).sum()) != evidence["changed_targets"]
            or abs(changes.max() - evidence["maximum_change_mwh"]) > 1e-6):
        raise ValueError("Different intervention from reconstructed targets")
    official = _reference(reference, areas) if year == 2040 else None
    metrics = {role: _metrics(run, audit, area, slot, official)
               for role, run, audit in zip(ROLES, data, audits, strict=True)}
    return {"inputs": evidence, "maximum_hard_input_differences": maxima, "runs": metrics,
            "changed_march_price_cells_NO3_to_NO5": int((abs(
                data[1]["price"][:MARCH] - data[2]["price"][:MARCH]) > 1e-6).sum())}


def _seasonal(history, checks):
    observed = {}
    iso = history.index.isocalendar()
    for row in checks:
        week, level = row["week_number"], row["model_source_reservoir_min_fraction"]
        if not 0 <= level <= 1 or week in observed:
            raise ValueError("Invalid seasonal comparison thresholds")
        observed[week] = {"archived_min_fraction": level}
        for area in ("NO3", "NO5"):
            sample = history.loc[iso.week.eq(week), area]
            observed[week][area] = {"years": len(sample), "minimum_fraction": float(sample.min()),
                                    "minimum_date": str(sample.idxmin().date()),
                                    "years_below_minimum": [int(y) for y in sample[sample < level].index.isocalendar().year]}
    if set(observed) != {51, 52, 53}:
        raise ValueError("Missing seasonal comparison weeks")
    return observed


def _scope(prior, nve, identity):
    history = norwegian_history(nve, identity)
    receipts = _read(nve / "download-receipt.json")
    sources = [{**r, "licence": "Review publisher terms", "publication_history_verified": False}
               for r in receipts if r["metric"] in SOURCE_HASH]
    legacy = prior.parents[1] / "nve-nos3-reservoir-observed-seasonal-context.json"
    seasonal = _read(legacy)
    if (seasonal["nve_area"]["omrnr"] != 3 or seasonal["nve_area"]["omrType"] != "EL"
            or not all(r in receipts for r in seasonal["sources"])):
        raise ValueError("Unrecognised historical seasonal study")
    affected = {}
    cohorts = {"": ("2040-march", "2041-march"),
               "-native-clock": ("2040-march", "2043-february", "2044-winter", "2045-winter")}
    for suffix, cases in cohorts.items():
        for prefix in cases:
            path = prior / f"continuous-{prefix}-nos3-observed-target{suffix}.receipt.json"
            study = _read(path)
            if study["area"] != "NO3" or study["nve_sha256"] != SOURCE_HASH["HentOffentligData"]:
                raise ValueError(f"Different legacy study {path}")
            affected[path.name] = {"sha256": _sha256(path), "original_area": study["area"],
                                   "start": study["start"], "end_exclusive": study["archive_end_exclusive"],
                                   "NO5_rerun": suffix == ""}
    return {"series": "NVE EL weekly Sunday fill fraction by electricity price area",
            "sources": sources, "first_sunday": str(history.index.min().date()),
            "last_sunday": str(history.index.max().date()), "weekly_values": history.size,
            "seasonal_comparison_basis": "shared week number only, distinct weather and ISO calendars",
            "legacy_seasonal_sha256": _sha256(legacy), "seasonal": _seasonal(history, seasonal["checks"]),
            "affected_studies": affected}


def benchmark(prior, work, reference, nve, registry, output):
    results = {"schema_version": 1, "basis": "retrospective_planning_sensitivity",
               "registry_sha256": metadata(read_identity(registry))["canonical_sha256"],
               "2040_WS065_sha256": WS065, "years": {}, "provenance": _scope(prior, nve, read_identity(registry))}
    for year in CASES:
        results["years"][str(year)] = compare(prior, year, work, reference, nve, registry)
    with output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(results, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prior", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--nve", type=Path, default=NVE)
    parser.add_argument("--planning-registry", type=Path, default=REGISTRY)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    benchmark(args.prior, args.work, args.reference, args.nve, args.planning_registry, args.output)
