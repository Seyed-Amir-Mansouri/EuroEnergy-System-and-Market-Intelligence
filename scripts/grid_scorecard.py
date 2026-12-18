"""Reconcile the frozen G03 physical sensitivities against untouched native meter captures."""

import argparse
import json
from time import perf_counter

import numpy as np
import pandas as pd

from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from euroenergy.zonal_comparison import _scores
from scripts.grid_evidence import CASES, COUNTRIES, WINDOWS, history, observations, register
from scripts.grid_experiments import PRIORITY, STRESSES, commercial, terminals
from scripts.grid_study import LOCK, fingerprint, locked, output
from scripts.verify_foundation import require


BASELINES = ("joint", "national-eur", "schedule")


def metrics(actual, model):
    return dict(**_scores(actual, model), mean_mw=float(model.mean()),
                opposite_sign=int((actual*model < 0).sum()), zero_model=int(model.eq(0).sum()),
                zero_meter=int(actual.eq(0).sum()), mean_meter_mw=float(actual.mean()))


def coverage(clock, minutes):
    start = clock[0]
    end = start+pd.Timedelta(days=7)
    first = start.replace(day=1)
    stop = first+pd.offsets.MonthBegin()
    step = pd.Timedelta(minutes=minutes)
    require(clock.equals(pd.date_range(start, end, freq=step, inclusive="left")), "Partial meter week")
    total = int((stop-first)/step)
    return dict(minutes=minutes, readings=len(clock), study_expected=len(clock), study_share=1.,
                calendar_expected=total, calendar_share=len(clock)/total, unmeasured=total-len(clock),
                missing_in_week=0, rejected=0, unscored_utc_half_open=[[first.isoformat(), start.isoformat()],
                                                                       [end.isoformat(), stop.isoformat()]])


def comparison(frame):
    scores = {k: metrics(frame.meter, frame[k]) for k in frame if k not in ("meter", "clean")}
    best = min(BASELINES, key=lambda k: scores[k]["mae"])
    return dict(scores=scores, best=best, gain_mw=scores[best]["mae"]-scores["candidate"]["mae"])


def pooled(frames):
    """Resample whole UTC days together across geography and methods within each week."""
    full = pd.concat(frames)
    summary = comparison(full)
    summary["common_clean"] = comparison(full.loc[full.clean])
    daily = []
    for week in WINDOWS:
        sample = full.loc[full.index.normalize().isin(pd.date_range(WINDOWS[week], periods=7, tz="UTC"))]
        day = sample.loc[:, [*BASELINES, "candidate"]].sub(sample.meter, axis=0).abs()
        daily.append(day.groupby(day.index.normalize()).mean().to_numpy())
    require(all(x.shape == (7, 4) for x in daily), "Incomplete day blocks")
    rng = np.random.default_rng(303)
    draw = np.mean([x[rng.integers(0, 7, (2000, 7))].mean(axis=1) for x in daily], axis=0)
    gains = draw[:, :3].min(axis=1)-draw[:, 3]
    summary["descriptive_day_gain_95_mw"] = np.percentile(gains, [2.5, 97.5]).tolist()
    return summary


def read_cases(folder, log, e):
    require(log["lock_sha256"] == fingerprint(LOCK) and log["controls"] == e.archived["traces_sha256"]
            and log["report"] == e.archived["report_sha256"] and log["country"] == e.country
            and log["week"] == e.week and "failed" not in log, "Mismatched or failed run")
    required = set() if e.country == "DK" else {*STRESSES, "ties"}
    if e.country == "NO":
        required.update(("hydro", "demand", "ties-hydro"))
        require(_sha256(folder/"connections.csv") == log["connections_sha256"], "Changed register")
    require(set(log["cases"]) == required, "One or more missing cases")
    result = {}
    for case, record in log["cases"].items():
        path = folder/(case+".csv")
        require("failed" not in record and _sha256(path) == record["sha256"]
                and record == json.loads((folder/(case+".json")).read_bytes()), "Failed or different case")
        df = pd.read_csv(path, parse_dates=["utc_start"]).set_index("utc_start", verify_integrity=True)
        require(df.index.equals(e.clock if case in {"hydro", "demand"} else e.clock[::12])
                and np.isfinite(df.select_dtypes("number").to_numpy()).all(), "Incomplete experiment")
        result[case] = df
    return result


def stress_score(frame, run, rating, threshold):
    y = frame.loc[run.index]
    gap = (run.flow_mw-y.joint).abs()
    current = metrics(y.meter, y.joint)
    alternative = metrics(y.meter, run.flow_mw)
    return dict(joint=current, changed=alternative, mae_change_mw=alternative["mae"]-current["mae"],
                mean_abs_flow_change_mw=float(gap.mean()), max_abs_flow_change_mw=float(gap.max()),
                material=bool(gap.mean() >= threshold["material_fraction"]*rating),
                max_thermal_excess_mw=float(run.max_thermal_excess_mw.max()),
                max_balance_mw=float(run.balance_mw.max()), max_constraint_error_mw=float(run.max_violation_mw.max()),
                max_net_deviation_mw=float(run.net_deviation_mw.max()),
                max_shed_or_artificial_mw=float(run[["shed_mw", "artificial_mw"]].abs().max().max()),
                redispatch_sample_mwh=float(run.redispatch_mw.sum()/4),
                rerouted_sample_mwh=float(run.rerouted_mw.sum()/4),
                solver_counts=run.solver.value_counts().to_dict())


def tie_score(frame, df, reference):
    actual = frame.meter.loc[df.index]
    low, high = df.lower_mw, df.upper_mw
    minimum = np.maximum(0., np.maximum(low-actual, actual-high))
    maximum = np.maximum((actual-low).abs(), (actual-high).abs())
    gap = (df.default_mw-frame[reference].loc[df.index]).abs()
    widths = high-low
    return dict(default=metrics(actual, df.default_mw), alternate=metrics(actual, df.alternate_mw),
                max_default_gap_mw=float(gap.max()), max_range_mw=float(widths.max()),
                mean_range_mw=float(widths.mean()), outside_by_over_1mw=int((minimum > 1).sum()),
                solver_gap_mw=float((df.default_mw-df.alternate_mw).abs().mean()),
                min_possible_mae=float(minimum.mean()), max_possible_mae=float(maximum.mean()),
                max_constraint_error_mw=float(df.max_violation_mw.max()),
                max_net_deviation_mw=float(df.max_net_deviation_mw.max()),
                max_extra_path_mw=float(df.max_path_excess_mw.max()),
                methods={k: df[k].value_counts().to_dict() for k in df if k.endswith("_method")})


def compare_region(e, observed, log, runs, limits, folder):
    trades = pd.read_csv(e.folder/"border_exchanges.csv", parse_dates=["utc_start"])
    hourly = e.country == "DK"
    cases, frames, tests, valid = {}, {}, {}, True
    priority = PRIORITY.get(e.country)
    for label, series in observed.items():
        border = "DK1--DK2" if hourly else label
        quarter = pd.DataFrame({case: e.traces[case][border] for case in CASES})
        quarter["schedule"] = commercial(trades, border.split("--"), e.clock)
        if hourly:
            quarter["loss"] = terminals(quarter.joint)[label.split("-")[-1]]
            frame = quarter.resample("h").mean()
            frame["clean"] = e.clean.resample("h").sum().eq(4)
        else:
            frame = quarter
            frame["clean"] = e.clean
        frame["meter"] = series
        frame["candidate"] = runs["hydro"].flow_mw if e.country == "NO" else frame.joint
        require(frame.index.equals(series.index) and not frame.isna().any().any(), "Native alignment failed")
        row = comparison(frame)
        row["coverage"] = coverage(series.index, 60 if hourly else 15)
        row["common_clean"] = comparison(frame.loc[frame.clean])
        row["utc_days"] = {str(day.date()): comparison(x) for day, x in frame.groupby(frame.index.normalize())}
        cases[label] = row
        frames[label] = frame
        frame.to_csv(folder/(label+".csv"), mode="x", lineterminator="\n")
    if hourly:
        west, east = frames["DK1--DK2-west"], frames["DK1--DK2-east"]
        measured = west.meter-east.meter
        tests["terminal_balance"] = dict(observed_loss_mwh=float(measured.sum()),
                                         modeled_loss_mwh=float((west.loss-east.loss).sum()),
                                         negative_loss_hours=int(measured.lt(-1e-5).sum()),
                                         opposite_terminal_hours=int((west.meter*east.meter < 0).sum()),
                                         loss_mae_mw=float((measured-west.loss+east.loss).abs().mean()))
    else:
        rating = sum(k["rating_mw"] for k in log["branches"][priority].values())
        tests["rating_sum_mw"] = rating
        for case, trace in runs.items():
            f = frames[priority]
            if case.startswith("ties"):
                item = tie_score(f, trace, "joint" if case == "ties" else "candidate")
                valid &= item["max_default_gap_mw"] <= limits["trace_mw"]
            else:
                item = stress_score(f, trace, rating, limits)
                valid &= (item["max_thermal_excess_mw"] <= limits["limit_mw"]
                          and item["max_shed_or_artificial_mw"] <= limits["action_mw"]
                          and item["max_balance_mw"] <= limits["balance_mw"])
            valid &= max(item["max_net_deviation_mw"], item["max_constraint_error_mw"]) <= limits["balance_mw"]
            tests[case] = item
        if e.country == "NO":
            joint, hydro = tests["ties"], tests["ties-hydro"]
            tests["possible_hydro_gain_mw"] = [joint["min_possible_mae"]-hydro["max_possible_mae"],
                                                joint["max_possible_mae"]-hydro["min_possible_mae"]]
    for case in CASES:
        ref = e.report["runs"][case]
        valid &= (ref["feasible_quarters"] == len(e.clock) and ref["max_balance_residual_mw"] <= limits["balance_mw"]
                  and ref["max_national_net_change_mw"] <= limits["balance_mw"])
    return dict(cuts=cases, sensitivity=tests, physical_checks=bool(valid)), frames


def within(row, change):
    return row["scores"]["candidate"]["mae"] <= (1+change)*row["scores"][row["best"]]["mae"]


def decision(panels, weeks, tolerance):
    regional = within(panels[PRIORITY["NO"]], -tolerance["regional_gain"])
    boundary = {}
    for c, label in PRIORITY.items():
        rows = {w: weeks[w][c]["cuts"][label] for w in WINDOWS}
        boundary[label] = {k: within(v, tolerance["priority_max_worsening"])
                           for k, v in {**rows, "pooled": panels[label]}.items()}
    sources = [v for w in weeks.values() for v in w.values()]
    complete = all(k["coverage"]["calendar_share"] >= tolerance["native_coverage"]
                   for region in sources for k in region["cuts"].values())
    dispatch = all(r["physical_checks"] for r in sources)
    # Neither the March register nor either meter receipt attests switching state or outage history.
    topology = False
    numeric = regional and complete and dispatch and all(all(rows.values()) for rows in boundary.values())
    return dict(regional_gain_pass=regional, priority_pass=boundary, month_coverage_pass=complete,
                physical_checks=dispatch, independent_topology_and_outages=topology,
                performance="met" if numeric else "miss",
                action="advance for development" if numeric and topology else "retain joint",
                qualification="pending, no trial run")


def score(run):
    started = perf_counter()
    plan = locked()
    root = output(run)
    target = root/"scorecard"
    target.mkdir(exist_ok=False)
    weeks, panel, runtimes = {}, {}, {}
    hydro, demand, source = register()
    for week in WINDOWS:
        weeks[week] = {}
        for country in COUNTRIES:
            folder = root/week/country
            e = history(week, country)
            log = json.loads((folder/"manifest.json").read_bytes())
            readings, receipt = observations(e)
            require(receipt == log["meter_receipt_sha256"], "Different source receipt")
            runs = read_cases(folder, log, e)
            sub = target/week/country
            sub.mkdir(parents=True)
            result, frames = compare_region(e, readings, log, runs, plan["thresholds"], sub)
            for label, frame in frames.items():
                panel.setdefault(label, []).append(frame)
            result["inputs"] = {k: v for k, v in log.items() if k not in ("cases", "elapsed_seconds")}
            result["cases"] = {k: {a: b for a, b in v.items() if a != "seconds"} for k, v in log["cases"].items()}
            weeks[week][country] = result
            runtimes[week+"-"+country] = dict(seconds=log["elapsed_seconds"],
                                                cases={k: v["seconds"] for k, v in log["cases"].items()})
    panels = {label: pooled(frames) for label, frames in panel.items()}
    for key, labels in (("priority", PRIORITY.values()), ("nordic_four", [k for k in panel if not k.startswith("DK")])):
        panels[key] = pooled([frame for label in labels for frame in panel[label]])
    outcome = decision(panels, weeks, plan["thresholds"])
    inventory = {name: {k: data[k] for k in ("population", "mapped", "bus_evidence", "site_evidence", "mw_basis")}
                 for name, data in source["cohorts"].items()}
    require(len(hydro) == 1787 and len(demand) == 290, "Changed March proxy population")
    result = dict(schema_version=1, study=plan["study"], lock_sha256=fingerprint(LOCK), weeks=weeks,
                  coverage=inventory, march_demand=source["demand"], panels=panels, decision=outcome,
                  signed_exports={p.relative_to(target).as_posix(): _sha256(p) for p in sorted(target.rglob("*.csv"))})
    write(target/"results.json", result)
    write(target/"costs.json", dict(runs=runtimes, scoring_seconds=round(perf_counter()-started, 3),
                                    external_requests=0, direct_purchases_eur=0))
    print(_sha256(target/"results.json"), outcome)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    score(parser.parse_args().run)
