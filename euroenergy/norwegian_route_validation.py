"""Audit completed Norwegian physical dispatches and compare them with independent A11 measurements."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.nordic_meters import DC, EXTERNAL, GB, _external
from euroenergy.norwegian_routes import BORDERS, CASES, DOMESTIC, MARKET, SPATIAL, STUDY, TOL, _imports, _paths
from euroenergy.sources import _sha256
from euroenergy.zonal_comparison import _scores
from euroenergy.zonal_flow import _meter_and_schedule


AC = [b for b in EXTERNAL if b not in DC]
METRICS = ["redispatch_mw", "unserved_mw", "artificial_mw", "residual_mw", "net_error_mw"]


def _meters(root, proof):
    ext = root / "norway-external-physical-march-2026"
    domestic = root / "no5-no2-20260323-20260330"
    repeat = root / "nordic-external-meters-20260323/capture-01"
    receipts = {p.name: _sha256(p / "source-receipt.json") for p in (ext, domestic)}
    if any(proof["meter_receipt_or_source_sha256"][k] != v for k, v in receipts.items()):
        raise ValueError("Unexpected A11 receipt")
    raw = _external(ext, include_gb=True)
    again = _external(repeat)
    if not raw[list(EXTERNAL)].equals(again):
        raise ValueError("The paired Nordic A11 archives disagree")
    receipts[repeat.parent.name + "/" + repeat.name] = _sha256(repeat / "source-receipt.json")
    imports = _imports(raw)
    # The independent legacy normalization uses the opposite sign on all nine cuts.
    csv = ext / "external-quarter-hours.csv"
    receipt = json.loads((ext / "source-receipt.json").read_bytes())
    outward = pd.read_csv(csv, index_col="delivery_start_utc", parse_dates=["delivery_start_utc"])
    names = [b if b.startswith("NO") else "--".join(reversed(b.split("--"))) for b in BORDERS]
    if (_sha256(csv) != receipt["normalized_sha256"] or set(outward) != set(names)
            or not outward.index.equals(STUDY)
            or not np.allclose(outward[names], -imports, rtol=0, atol=1e-7)):
        raise ValueError("Signed A11 series differ from the original normalization")
    imports[DOMESTIC] = _meter_and_schedule(domestic, "NO5", "NO2", STUDY)[0]
    return imports, receipts


def _verify(table, terminals, case):
    ids = terminals.index
    columns = {prefix + k for prefix in ("actual/", "target/") for k in ids}
    columns.update([DOMESTIC, "market_import_mw", "market_cut_mw", *METRICS])
    if (set(table) != columns or not table.index.equals(STUDY) or not np.isfinite(table.values).all()
            or (table[METRICS] < -TOL).any().any() or table[["net_error_mw", "residual_mw"]].max().max() > 1e-4):
        raise ValueError("Invalid physical export or regional balance")
    paths = table["actual/" + ids].set_axis(ids, axis=1)
    target = table["target/" + ids].set_axis(ids, axis=1)
    rating = terminals.rating_mw
    totals = [frame.T.groupby(terminals.border).sum().T[list(BORDERS)] for frame in (target, paths)]
    if not np.allclose(target, _paths(totals[0], terminals.border, rating), rtol=0, atol=TOL):
        raise ValueError("Inconsistent target split over parallel paths")
    net = table.market_import_mw
    errors = (paths.sum(axis=1) - net).abs()
    gap = (target.sum(axis=1) - net).abs()
    if ((paths.abs() - rating).max().max() > TOL or errors.max() > 1e-4
            or not np.allclose(errors, table.net_error_mw, rtol=0, atol=1e-7)
            or gap.max() > (TOL if case == "bilateral" else 2)):
        raise ValueError("Terminal rating or national energy violation")
    metrics = {k.replace("_mw", "_mwh"): float(table[k].sum()/4) for k in METRICS[:3]}
    metrics.update(max_residual_mw=float(table.residual_mw.max()), max_net_error_mw=float(errors.max()),
                   max_target_gap_mw=float(gap.max()),
                   absolute_path_change_mwh=float((paths - target).abs().sum().sum()/4))
    for frame, key in zip(totals, ("target", "grid"), strict=True):
        frame[DOMESTIC] = table["market_cut_mw" if key == "target" else DOMESTIC]
    return *totals, metrics


def _score(actual, frame):
    if (not frame.index.equals(actual.index) or list(frame) != list(actual)
            or not np.isfinite(frame.values).all() or not np.isfinite(actual.values).all()):
        raise ValueError("Expected matched, complete cut panels")
    result = {"by_cut": {k: _scores(actual[k], frame[k]) for k in actual},
              "net_import": _scores(actual[list(BORDERS)].sum(axis=1), frame[list(BORDERS)].sum(axis=1))}
    for key, group in (("nine_external", BORDERS), ("eight_excluding_gb", EXTERNAL),
                       ("five_ac", AC), ("three_coupled_dc", DC)):
        result[key] = _scores(actual[list(group)].stack(), frame[list(group)].stack())
    return result


def _impact(actual, target, grid, terminals):
    capacity = terminals.groupby("border").rating_mw.sum()
    impact = {}
    for k in BORDERS:
        movement = (target[k] - grid[k]).abs()
        increase = (grid[k] - actual[k]).abs() - (target[k] - actual[k]).abs()
        excess = (target[k].abs() - capacity[k]).clip(lower=0)
        impact[k] = {
            "rating_mw": float(capacity[k]), "target_over_rating_quarters": int((excess > TOL).sum()),
            "max_target_excess_mw": float(excess.max()),
            "meter_over_rating_quarters": int((actual[k].abs() > capacity[k] + TOL).sum()),
            "change_quarters": int((movement > 1e-4).sum()), "absolute_change_mwh": float(movement.sum()/4),
            "worse_quarters": int((increase > 1e-4).sum()), "better_quarters": int((increase < -1e-4).sum()),
            "delta_mae_mw": float(increase.mean()),
        }
    return impact


def validate(folder, raw=Path("data/raw/entsoe")):
    proof = json.loads(MARKET.read_bytes())
    meta = json.loads((folder / "run.json").read_bytes())
    if (meta["schema_version"] != 1 or meta["market_sha256"] != _sha256(MARKET)
            or meta["spatial_sha256"] != _sha256(SPATIAL) or set(meta["runs"]) != set(CASES)):
        raise ValueError("Missing or different March cases or evidence")
    terminals = pd.DataFrame.from_dict(meta["terminals"], orient="index")
    if len(terminals) != 11 or set(terminals.border) != set(BORDERS):
        raise ValueError("Expected the nine Norwegian connections and eleven paths")
    exports = {}
    for case in CASES:
        path = folder / (case + ".csv")
        run = meta["runs"][case]
        if _sha256(path) != run["sha256"] or not np.isfinite(run["grid_seconds"]) or run["grid_seconds"] <= 0:
            raise ValueError(f"Unverified physical export for {case}")
        table = pd.read_csv(path, parse_dates=["utc_start"], index_col="utc_start")
        exports[case] = _verify(table, terminals, case)
    if any(not np.allclose(target[GB], exports["bilateral"][0][GB], atol=TOL, rtol=0)
           for target, _, _ in exports.values()):
        raise ValueError("Different British schedules across cases")
    actual, receipts = _meters(raw, proof)
    clean = ~STUDY.isin(pd.to_datetime(proof["diagnostic_union_utc"], utc=True))
    report = {
        "schema_version": 1, "purpose": "historical_development_only", "unit": "MW unless specified",
        "start": STUDY[0].isoformat(), "end_exclusive": (STUDY[-1] + pd.Timedelta(minutes=15)).isoformat(),
        "positive": "into Norway, domestic NO5 to NO2", "quarters": len(STUDY),
        "without_european_artificial_balance": int(clean.sum()), "source_receipts_sha256": receipts,
        "run_sha256": _sha256(folder / "run.json"), "inputs": meta, "cases": {},
    }
    for case, (target, grid, metrics) in exports.items():
        scores = _score(actual, target)
        key = "control_transfers" if case == "bilateral" else case + "_projected"
        earlier = proof["meter_comparison_mw"][key]["by_cut_mae"]
        for k in (*EXTERNAL, DOMESTIC):
            expected = earlier["NO2--NO5" if k == DOMESTIC else k]
            if abs(scores["by_cut"][k]["mae"] - expected) > TOL:
                raise ValueError(f"Failed to reproduce the archived {key} meter score on {k}")
        report["cases"][case] = {
            "target": scores, "grid": _score(actual, grid), "physical": metrics,
            "grid_without_diagnostics_mae": {
                k: v["mae"] for k, v in _score(actual[clean], grid[clean]).items() if k != "by_cut"
            } | {DOMESTIC: _scores(actual[DOMESTIC][clean], grid[DOMESTIC][clean])["mae"]},
            "grid_daily_mae": {
                str(day): {"eight_excluding_gb": _scores(values[list(EXTERNAL)].stack(),
                                                         grid.loc[values.index, list(EXTERNAL)].stack())["mae"],
                           DOMESTIC: _scores(values[DOMESTIC], grid.loc[values.index, DOMESTIC])["mae"]}
                for day, values in actual.groupby(actual.index.date)
            },
            "terminal_effect": _impact(actual, target, grid, terminals),
        }
    return report


def compare_priorities(folder, run, raw=Path("data/raw/entsoe"), *, repeat=None):
    from euroenergy.norwegian_route_limits import CASE, PATH_TOLERANCE_MW, REFERENCE, _check_repeat

    original = json.loads(REFERENCE.read_bytes())
    proof = json.loads((run / "run.json").read_bytes())
    if (proof["routes_sha256"] != _sha256(REFERENCE) or proof["case"] != CASE
            or set(proof["files"]) != {"protect_dc", "protect_ac"} or set(proof["bounds"]) != set(CASES)):
        raise ValueError("Unexpected alternative dispatch evidence")
    terminals = pd.DataFrame.from_dict(original["inputs"]["terminals"], orient="index")
    ids = terminals.index
    dc = terminals.border.isin([*DC, GB])
    path = folder / (CASE + ".csv")
    if _sha256(path) != original["inputs"]["runs"][CASE]["sha256"]:
        raise ValueError("Expected the original dispatch")
    table = pd.read_csv(path, parse_dates=["utc_start"], index_col="utc_start")
    _verify(table, terminals, CASE)
    targets = table["target/" + ids].set_axis(ids, axis=1)
    change = (table["actual/" + ids].set_axis(ids, axis=1) - targets).abs()
    base = change.loc[:, dc].sum(axis=1)
    total = change.sum(axis=1)
    actual, receipts = _meters(raw, json.loads(MARKET.read_bytes()))
    if receipts != original["source_receipts_sha256"]:
        raise ValueError("Different A11 evidence")
    result = {"proof": proof, "run_sha256": _sha256(run / "run.json"), "unit": "MW unless specified",
              "base_dc_change_mwh": float(base.sum()/4), "alternatives": {}}
    if repeat is not None:
        if repeat.samefile(folder):
            raise ValueError("Provide a separate grid run")
        repeated = validate(repeat, raw)
        _check_repeat(original["inputs"], repeated["inputs"])
        if repeated["cases"] != original["cases"] or repeated["source_receipts_sha256"] != receipts:
            raise ValueError("Meter comparisons differ on repeat")
        result["repeated_run"] = {"run_sha256": repeated["run_sha256"], "runs": repeated["inputs"]["runs"],
                                  "matched_all_scores": True}
    for label, digest in proof["files"].items():
        file = run / (label + ".csv")
        if _sha256(file) != digest:
            raise ValueError(f"Unverified alternative {label}")
        alt = pd.read_csv(file, parse_dates=["utc_start"], index_col="utc_start")
        flows = alt[ids]
        metrics = alt.drop(columns=[*ids, DOMESTIC])
        movement = (flows - targets).abs()
        dc_mw = movement.loc[:, dc].sum(axis=1)
        ac_mw = movement.loc[:, ~dc].sum(axis=1)
        improvement = (base - dc_mw) if label == "protect_dc" else (total - base - ac_mw)
        threshold = PATH_TOLERANCE_MW + TOL
        if (not alt.index.equals(STUDY) or not np.isfinite(alt.values).all() or metrics.min().min() < -TOL
                or metrics.drop(columns=["dc_change_mw", "ac_change_mw"]).max().max() > threshold
                or alt.shortfall_and_slack_mw.max() > TOL or (flows.abs() - terminals.rating_mw).max().max() > TOL
                or (flows.sum(axis=1) - table.market_import_mw).abs().max() > TOL
                or (ac_mw + dc_mw - total).abs().max() > threshold or improvement.min() < -threshold
                or (dc_mw - alt.dc_change_mw).abs().max() > TOL or (ac_mw - alt.ac_change_mw).abs().max() > TOL):
            raise ValueError("Inconsistent terminal movement or physical witness")
        grid = flows.T.groupby(terminals.border).sum().T[list(BORDERS)]
        grid[DOMESTIC] = alt[DOMESTIC]
        result["alternatives"][label] = {
            "grid": _score(actual, grid), "dc_change_mwh": float(dc_mw.sum()/4),
            "ac_change_mwh": float(ac_mw.sum()/4), "improved_group_quarters_gt_1kw": int((improvement > .001).sum()),
            "maxima": metrics.max().to_dict(),
            "domestic_abs_change_mw": float((grid[DOMESTIC] - table[DOMESTIC]).abs().mean()),
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--priorities", type=Path, help="Compare alternate dispatch priorities to the original run")
    parser.add_argument("--repeat", type=Path, help="Also require identical exports and scores for a second run")
    args = parser.parse_args()
    if args.repeat and not args.priorities:
        parser.error("--repeat requires --priorities")
    result = (compare_priorities(args.folder, args.priorities, repeat=args.repeat)
              if args.priorities else validate(args.folder))
    with args.output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
