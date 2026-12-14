"""Audit hydro crossovers against the archived 23:00 UTC commitment sequence."""

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.chronological import HOURS
from euroenergy.planning_identity import REGISTRY, metadata, read_identity
from euroenergy.scenario_run import (
    ARCHIVE_NAME, BALANCE_FIELDS, INDEX_NAME, WINDOW_FIELDS, _load_archive_window, _read_archive_index,
)
from euroenergy.sources import _sha256
from euroenergy.stock_reference import NATIVE, NVE, STORE, native_receipt, reconstruct
from euroenergy.stock_validation import (
    ROLES, WS065, _difference, _read, _reference, _score, _verify, _windows,
)


PARENT = "continuous-weighted-calendar-reserves-full-envelope-2029-2050"
EXTRACTS = {2040: "2040-full-year-reference", 2043: "2043-jan-feb-balance",
            2044: "2044-q1-balance", 2045: "reserve-2045-q1-balance"}


def _inputs(prior, year):
    prefix, receipt = native_receipt(prior, year)
    resumed = "-resumed-after-runner-stop" if year == 2044 else ""
    roots = [prior / f"{prefix}-{k}{resumed}" for k in ("control", "target")]
    if year == 2040:
        audits = _read(prior / f"{prefix}.paired-input-audit.json")["physical_audits"]
    else:
        cases = _read(prior / f"{prefix}.paired-audit.json")["cases"]
        audits = {k: v["physical_audit"] for k, v in cases.items()}
    for key in ("control", "target"):
        if _sha256(prior / f"{prefix}-{key}.json") != receipt["config_sha256"][key]:
            raise ValueError(f"{year} archived configuration changed for {key}")
    return receipt, roots, [audits["control"], audits["target"]]


def _clock(receipt):
    start = pd.Timestamp(receipt["start"])
    stop = pd.Timestamp(receipt["archive_end_exclusive"])
    score_start = pd.Timestamp(receipt.get("score_start", "2040-03-01T00:00Z"))
    score_stop = pd.Timestamp(receipt["score_end_exclusive"])
    if (start.hour != 23 or stop.hour != 23 or start != start.floor("h") or stop != stop.floor("h")
            or not start < score_start < score_stop <= stop - pd.Timedelta(hours=48)
            or score_start != score_start.normalize() or score_stop != score_stop.normalize()):
        raise ValueError("Unexpected warm-up, scoring or lookahead interval")
    dates = pd.date_range(start, stop, freq="15min", inclusive="left")
    return dates, slice(dates.get_loc(score_start), dates.get_loc(score_stop))


def _targets(receipt, evidence, dates):
    # Compute independently from Sunday levels and actual quarter timestamps.
    checkpoints = pd.to_datetime(list(receipt["targets_mwh"]), utc=True)
    loc = dates.get_indexer(checkpoints)
    expected_closes = pd.date_range(pd.Timestamp(evidence["score_start"]) + pd.Timedelta(hours=23, minutes=45),
                                    pd.Timestamp(evidence["end"]), freq="D", inclusive="left")
    if (not checkpoints.equals(expected_closes) or (loc < 0).any()
            or any(evidence[side]["capped"] for side in ("original", "corrected"))):
        raise ValueError("Missing or capped native-clock checkpoints")
    expected = np.zeros((len(dates), 2))
    for j, side in enumerate(("original", "corrected")):
        levels = evidence[side]["sunday_fractions"]
        sundays = pd.to_datetime(list(levels), utc=True)
        if (not sundays.is_monotonic_increasing or not sundays.is_unique or (sundays.weekday != 6).any()
                or sundays[0] > checkpoints[0].normalize() or sundays[-1] < checkpoints[-1].normalize()):
            raise ValueError("Incomplete Sunday bracket")
        days = (checkpoints.normalize() - sundays[0]).days
        fractions = np.interp(days, (sundays - sundays[0]).days, list(levels.values()))
        expected[loc, j] = fractions * receipt["nameplate_capacity_mwh"]
    _difference(expected[loc, 0], np.array(list(receipt["targets_mwh"].values())), "original schedule")
    return expected


def _control(prior, year, receipt, root, summary):
    original = prior / f"{PARENT}-{EXTRACTS[year]}"
    parent = _read(original / "summary.json")
    if parent["scenario_sha256"] != receipt["source_config_sha256"] or parent["areas"] != summary["areas"]:
        raise ValueError("Different chronological reference configuration")
    headroom = receipt.get("initial_budget_headroom", receipt.get("demand_response_budget_headroom"))
    if (len(headroom) != 21 or any(v["remaining"] < v["maximum_possible_before_midnight"]
                                   or v["remaining"] != max(0., v["configured_limit"] - v["used_before_start"])
                                   for v in headroom.values())):
        raise ValueError("Opening daily demand response limit may bind")
    dates, score = _clock(receipt)
    start, stop = dates[score.start], dates[score.stop]
    source = _read_archive_index(original, parent).set_index("utc_start")
    candidate = _read_archive_index(root, summary)
    opening = np.array([receipt["opening_storage_mwh"][k] for k in summary["end_storage_mwh"]])
    maxima = dict.fromkeys(WINDOW_FIELDS, 0.)
    matched = 0
    with ZipFile(original / ARCHIVE_NAME) as left, ZipFile(root / ARCHIVE_NAME) as right:
        for i, key in ((-1, "source_previous_member_sha256"), (0, "source_start_member_sha256")):
            window = source.loc[dates[0] + pd.Timedelta(days=i), "window"]
            if hashlib.sha256(left.read(f"windows/{window}.npz")).hexdigest() != receipt[key]:
                raise ValueError("Changed chronological opening window")
            field = "energy" if i else "initial_mwh"
            values = _load_archive_window(left, window, [field], True)[field]
            _difference(values[-1] if i else values, opening, "original 141 stocks")
        for row in candidate.itertuples(index=False):
            if row.utc_start >= stop or row.utc_end <= start:
                continue
            reference = source.loc[row.utc_start]
            a = _load_archive_window(left, reference.window, WINDOW_FIELDS, True)
            b = _load_archive_window(right, row.window, WINDOW_FIELDS, True)
            first = max(0, int((start - row.utc_start) / pd.Timedelta(minutes=15)))
            last = min(row.intervals, int((stop - row.utc_start) / pd.Timedelta(minutes=15)))
            if last > reference.intervals or last <= first:
                raise ValueError("Original archive does not span the comparison")
            for key in maxima:
                delta = _difference(a[key][first:last], b[key][first:last], key)
                maxima[key] = max(maxima[key], delta)
            matched += last - first
    if matched != len(dates[score]):
        raise ValueError("Control does not reproduce the complete scoring interval")
    return opening, {"parent_archive_sha256": _sha256(original / ARCHIVE_NAME),
                     "parent_index_sha256": _sha256(original / INDEX_NAME),
                     "source_configuration_sha256": parent["scenario_sha256"], "matched_quarters": matched,
                     "storage_units": len(opening), "nonbinding_initial_limits": len(headroom),
                     "maximum_dispatch_difference": maxima}


def _period(data, areas, slot, period):
    loss = data["unserved"][period]
    unserved = loss.sum(axis=0) * HOURS
    load = np.maximum(0., data["demand"][period])
    region = areas.index("NOS3")
    total = float(unserved.sum())
    if not len(loss) or load.sum() <= 0:
        raise ValueError("No market-wide load for this period")
    return {"quarters": len(loss), "unserved_mwh": total, "nos3_unserved_mwh": float(unserved[region]),
            "other_unserved_mwh": total - float(unserved[region]),
            "unserved_mwh_by_area": {k: float(v) for k, v in zip(areas, unserved, strict=True) if v > 1e-6},
            "nos3_end_stock_mwh": float(data["energy"][period, slot][-1]),
            "nos3_mean_eur_per_mwh": float(data["price"][period, region].mean()),
            "market_load_weighted_eur_per_mwh": float((load * data["price"][period]).sum() / load.sum()),
            **{key.removesuffix("_mw") + "_mwh": float(data[key][period].sum() * HOURS)
               for key in BALANCE_FIELDS}}


def _summarize(data, audit, areas, slot, score, targets, official):
    run = {key: audit[key] for key in ("configuration_sha256", "archive_sha256", "index_sha256")}
    run["physical_residuals"] = {key: v for key, v in audit.items() if key.startswith("max_")}
    run["warmup"] = _period(data, areas, slot, slice(0, score.start))
    run["scored"] = _period(data, areas, slot, score)
    run["after"] = _period(data, areas, slot, slice(score.stop, None))
    total = sum(run[k]["unserved_mwh"] for k in ("warmup", "scored", "after"))
    if abs(total - audit["market_unserved_mwh"]) > 1e-5:
        raise ValueError("Different native-clock energy totals")
    gaps = np.maximum(0., targets - data["energy"][:, slot])
    run["reserve"] = {"checkpoints": int((targets > 0).sum()),
                      "deficient_checkpoints": int((gaps > 1e-6).sum()),
                      "max_deficit_mwh": float(gaps.max())}
    if "reservoir_target_checks" in audit:
        check = audit["reservoir_target_checks"][STORE]
        if (check["checkpoints"] != run["reserve"]["checkpoints"]
                or abs(check["maximum_checkpoint_deficit_mwh"] - gaps.max()) > 1e-5):
            raise ValueError("Different audited checkpoint deficit")
    if official is not None:
        selected = {k: data[k][score] for k in ("price", "demand")}
        if len(selected["price"]) != len(official[-1]):
            raise ValueError("Wrong 2040 comparator period")
        run["scored"]["WS065"] = _score(selected, *official)
    return run


def _check_warmup(data, targets):
    # A 48-hour solve commits 96 quarters and can respond to the next day's first checkpoint.
    first_day = np.flatnonzero(targets[:, 0] > 0)[0] // 96
    unaffected = int(max(first_day - 1, 0) * 96)
    if unaffected:
        for field in ("energy", "unserved", "price", *BALANCE_FIELDS):
            for case in data[1:]:
                _difference(data[0][field][:unaffected], case[field][:unaffected], field)
    return unaffected


def _effect(baseline, policy):
    return {key: policy[key] - baseline[key] for key in
            ("unserved_mwh", "nos3_unserved_mwh", "other_unserved_mwh", "nos3_end_stock_mwh",
             "market_load_weighted_eur_per_mwh")}


def _changes(previous, corrected, score):
    results = {}
    for field in ("price", "unserved", "energy"):
        delta = np.abs(corrected[field][score] - previous[field][score])
        results[field] = {"cells": delta.size, "changed_above_1e_6": int((delta > 1e-6).sum()),
                          "maximum_difference": float(delta.max())}
    return results


def compare(prior, year, work, reference):
    output = work / f"native-no5-{year}"
    receipt, roots, audits = _inputs(prior, year)
    payload, evidence = reconstruct(prior, year, NVE, REGISTRY, native=True)
    del payload
    if (_read(output / "evidence.json") != evidence
            or evidence["corrected_input_sha256"] != _sha256(output / "scenario.json")):
        raise ValueError("Native-clock input or source evidence changed")
    dates, score = _clock(receipt)
    targets = _targets(receipt, evidence, dates)
    roots.append(output / "trial")
    audits.append(_read(output / "physical.json"))
    digests = [receipt["config_sha256"]["control"], evidence["original_input_sha256"],
               evidence["corrected_input_sha256"]]
    summaries = [_verify(root, audit, digest, dates[0], pd.Timestamp(evidence["end"]))
                 for root, audit, digest in zip(roots, audits, digests, strict=True)]
    areas = summaries[0]["areas"]
    stores = list(summaries[0]["end_storage_mwh"])
    if (summaries[2]["planning_assignment"] != metadata(read_identity(REGISTRY))
            or audits[2]["planning_assignment"] != summaries[2]["planning_assignment"]
            or len(stores) != 141 or len(areas) != 120 or len(receipt["opening_storage_mwh"]) != len(stores)
            or any(s["areas"] != areas or list(s["end_storage_mwh"]) != stores or s["commit_hours"] != 24
                   or s["variants"] for s in summaries)):
        raise ValueError("Different market, clocks or stocks in native cases")
    opening, control = _control(prior, year, receipt, roots[0], summaries[0])
    slot = stores.index(STORE)
    data, maxima, changes = _windows(roots, summaries, slot, expected=targets, opening=opening)
    if (int((changes > 1e-6).sum()) != evidence["changed_targets"]
            or abs(changes.max() - evidence["maximum_change_mwh"]) > 1e-6):
        raise ValueError("Wrong native-clock target change")
    control["identical_pre_intervention_quarters"] = _check_warmup(data, targets)
    official = _reference(reference, areas) if year == 2040 else None
    all_targets = (np.zeros(len(dates)), targets[:, 0], targets[:, 1])
    runs = {role: _summarize(run, audit, areas, slot, score, schedule, official)
            for role, run, audit, schedule in zip(ROLES, data, audits, all_targets, strict=True)}
    return {"inputs": evidence, "control": control, "maximum_hard_input_differences": maxima, "runs": runs,
            "changed_scored_cells_NO3_to_NO5": _changes(data[1], data[2], score),
            "scored_NO5_minus_control": _effect(runs["control"]["scored"], runs["NO5"]["scored"]),
            "scored_NO5_minus_NO3": _effect(runs["NO3"]["scored"], runs["NO5"]["scored"])}


def benchmark(prior, work, reference, output):
    result = {"schema_version": 1, "basis": "retrospective_planning_sensitivity",
              "registry_sha256": metadata(read_identity(REGISTRY))["canonical_sha256"],
              "2040_WS065_sha256": WS065, "years": {}}
    for year in NATIVE:
        record = compare(prior, year, work, reference)
        result["years"][str(year)] = record
        print(year, record["scored_NO5_minus_control"], flush=True)
    with output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(result, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prior", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    benchmark(args.prior, args.work, args.reference, args.output)
