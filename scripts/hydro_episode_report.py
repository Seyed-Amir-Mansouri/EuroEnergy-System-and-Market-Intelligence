"""Condense the rechecked six-episode G04 evidence and retain raw artifact identities."""

import argparse
import json

import numpy as np

from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.hydro_comparison import select
from scripts.hydro_dispatch import ROLES
from scripts.hydro_episodes import LOCK, destination, fingerprint, locked
from scripts.hydro_ledger import check, require
from scripts.hydro_reference import BENCH
from scripts.verify_hydro_reference import reference


REPORT = BENCH/"hydro-episodes-v2.json"
STUDY = "b9368b8dc99beec76f818ededb55787ef0a98a0051e584f3de553a9b5b5d7979"


def read_case(path):
    info = json.loads((path/"results.json").read_bytes())
    require(info["lock"] == STUDY and len(info["days"]) == 14, "Wrong case version or length")
    expected = {f"{r}-{i:02d}.npz" for r in ROLES[1:] for i in range(14)}
    require(info["files"] == {k: _sha256(path/k) for k in expected}, "Different dispatch output")
    cost = json.loads((path/"cost.json").read_bytes())
    require(cost["completed"] and len(cost["elapsed_by_day"]) == 14 and
            cost["purchases_eur"] == cost["external_requests"] == 0, "Invalid cost record")
    return info, cost


def summarize_case(row, focus):
    return {**{k: row[k] for k in ("unserved_mwh", "system_hours", "area_hours", "peak_mw",
                                    "gross_increase_mwh", "gross_decrease_mwh", "terminal_draw_mwh",
                                    "adjusted_mwh", "stock_deficit_checkpoint_mwh", "optimistic_unmet_mwh",
                                    "first_week", "second_week", "errors")},
            "focus": row["areas"][focus]}


def aggregate(rows, names):
    totals = {}
    for area in names:
        regional = [r["areas"][area] for r in rows]
        fields = ["unmet_mwh", "shortage_hours", "unmet_at_import_ceiling_mwh",
                  "power_gap_mwh", "inherited_stock_gap_mwh", "minimum_stock_gap_mwh", "unresolved_mwh"]
        fields.extend(k for k in regional[0] if k.startswith(("higher_", "lower_")))
        totals[area] = {k: sum(row[k] for row in regional) for k in fields}
    bound = {k: sum(row["optimistic_unmet_mwh"][k] for row in rows) for k in rows[0]["optimistic_unmet_mwh"]}
    return dict(areas=totals, optimistic_unmet_mwh=bound)


def build(run):
    plan = locked()
    require(fingerprint(LOCK) == STUDY, "Changed study lock")
    areas = reference()["areas"]
    root = destination(run)
    windows = plan["windows"]
    cases, episodes, costs, digests = {}, {}, {}, {}
    for key, window in windows.items():
        info, costs[key] = read_case(root/key)
        digests[key] = _sha256(root/key/"results.json")
        cases[key] = info["roles"]
        roles = {r: summarize_case(row, window["area"]) for r, row in cases[key].items()}
        episodes[key] = dict(start=info["start"], focus=window["area"], roles=roles,
                             hard_input_sha256=info["hard_input_sha256"],
                             opening_control_max_differences=info["opening_control_max_differences"],
                             maximum_floor_adjustment_mwh={r: max(day["roundoff_mwh"][r] for day in info["days"])
                                                           for r in ROLES},
                             hourly_equivalent_days={r: sum(day["expanded"][r] for day in info["days"])
                                                     for r in ROLES[1:]})
    decision = select(cases, windows)
    decision.update(episodes=digests, lock=STUDY)
    require(decision == json.loads((root/"selection.json").read_bytes()), "Verify the whole study first")
    summary = {r: aggregate([cases[k][r] for k in windows], areas) for r in ROLES}
    for r in ROLES:
        rows = summary[r]["areas"]
        total = decision["roles"][r]
        require(len(rows) == 120 and total["quarters"] == 8064 and
                total["area_hours"] == sum(q["shortage_hours"] for q in rows.values()), "Missing observations")
        check("episode totals", abs(total["unserved_mwh"]-sum(q["unmet_mwh"] for q in rows.values())))
        delta = np.array([rows[a]["unmet_mwh"]-summary["control"]["areas"][a]["unmet_mwh"] for a in areas])
        check("area change", abs(delta-np.array([rows[a]["higher_unmet_mwh"]+rows[a]["lower_unmet_mwh"]
                                                 for a in areas])))
        summary[r].update(regional_increase_mwh=float(delta.clip(min=0).sum()),
                          regional_decrease_mwh=float(-delta.clip(max=0).sum()))
    return dict(schema_version=2, selection=decision, selection_sha256=_sha256(root/"selection.json"),
                order=list(windows), cases=episodes, totals=summary), costs


def report(run):
    result, costs = build(run)
    if REPORT.exists():
        saved = json.loads(REPORT.read_bytes())
        require(result == saved["results"], "Different episode report")
        if saved["run"] == run:
            require(costs == saved["costs"], "Different solve costs")
    else:
        write(REPORT, dict(run=run, costs=costs, results=result))
    print("G04 short study", fingerprint(REPORT), result["selection"]["challenger"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    report(parser.parse_args().run)
