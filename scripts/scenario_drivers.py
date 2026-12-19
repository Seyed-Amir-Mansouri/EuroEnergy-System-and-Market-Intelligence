"""Reproduce the two frozen March driver panels without accessing any other delivery week."""

import argparse
from contextlib import ExitStack
from pathlib import Path
from time import perf_counter

import pandas as pd

from euroenergy import joint_driver_audit as audit
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_validation import _control
from euroenergy.price_drivers import run_price_driver_study
from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.hydro_episodes import fingerprint
from scripts.hydro_ledger import require
from scripts.hydro_reference import BASE, BENCH
from scripts.hydro_scorecard import load


LOCK = Path("data/validation/scenario-drivers-v1.json")
ROOT = BASE/"g05/drivers-v1"
GRID = Path("data/grid")
PANELS = {
    "national": (Path("outputs/europe-march-2026"), Path("outputs/pilot/price-drivers-carbon"), 33),
    "joint": (audit.REFERENCE/"joint", BASE/"price-drivers-joint-2026/run-01", 47),
}
HISTORICAL = BENCH/"march-2026-joint-price-drivers.json"
OUTPUTS = {"joint": audit.FILES, "national": (*audit.FILES, "grid_branches.csv", "grid_redispatch.csv")}
GRID_TIME = "2026-03-23T12:00Z"


def hashes(folder, names):
    return {f: _sha256(folder/f) for f in names}


def march(source):
    require(source["study"] == "historical_reconstruction" and
            [pd.Timestamp(source[k]) for k in (
                "calibration_start", "start", "end_exclusive", "input_archive_end_exclusive"
            )] == [CLOCK[0]-pd.Timedelta(days=7), CLOCK[0], CLOCK[0]+pd.Timedelta(days=7),
                   CLOCK[0]+pd.Timedelta(days=7)], "Outside admitted March sources")


def plan():
    require(fingerprint(audit.CONFIG) == audit.CONFIG_SHA, "Different perturbations")
    original = load(HISTORICAL)
    require(_sha256(audit.REFERENCE/"comparison.json") == original["march_comparison_sha256"],
            "Changed joint study")
    sources = {}
    for key, (folder, old, size) in PANELS.items():
        march(load(folder/"summary.json"))
        inputs = hashes(folder, ("summary.json", "zonal_clearing.csv", "generation_dispatch.csv", "border_exchanges.csv"))
        require(inputs == load(old/"summary.json")["source_sha256"], "Changed replay input")
        sources[key] = dict(areas=size, path=folder.as_posix(), original=old.as_posix(),
                            input_sha256=inputs, output_sha256=hashes(old, OUTPUTS[key]))
    require(sources["joint"]["output_sha256"] == original["paired_files_sha256"], "Changed joint outputs")
    return dict(schema_version=1, use="Private historical reconstruction only, no forecast or qualification",
                dates="16-22 March 2026 UTC calibration, 23-29 March 2026 UTC delivery, no later inputs",
                design="Reproduce 14 established cases separately on 33 and 47 areas, all 672 quarters each",
                decision="Require byte equality of each export plus independent market audit. No selection or exclusions.",
                failures="Retain partial runs and cost. No changed archive, clock, fixed schedule or intervention.",
                market_tolerance=audit.TOL, control_tolerance=1e-5, grid_interval_national=GRID_TIME,
                cases_sha256=audit.CONFIG_SHA, source_manifest=fingerprint(HISTORICAL),
                grid=hashes(GRID, ("buses.csv", "converters.csv", "lines.csv", "links.csv", "transformers.csv")),
                panels=sources, code_lf_sha256={str(p.as_posix()): fingerprint(p) for p in
                    [Path("scripts/scenario_drivers.py"), *sorted(Path("euroenergy").glob("*.py"))]})


def market(folder):
    def read(name, key, meta, values):
        table = pd.read_csv(folder/name, parse_dates=["utc_start"])
        labels = table[[key, *meta]].drop_duplicates().set_index(key, verify_integrity=True)
        wide = [table.pivot(index="utc_start", columns=key, values=v)[labels.index] for v in values]
        require(all(f.index.equals(CLOCK) and not f.isna().any().any() for f in wide), "Incomplete driver inputs")
        return labels, *wide

    _, demand = read("zonal_clearing.csv", "area", [], ["demand_mw"])
    offers, available = read("generation_dispatch.csv", "offer", ["area", "fuel", "price"], ["available_mw"])
    borders, lower, upper = read("border_exchanges.csv", "border", ["origin", "destination", "fixed_trade"],
                                 ["lower_mw", "upper_mw"])
    return demand, offers, available, borders, lower, upper


def ledger(key, out, record):
    folder, _, size = PANELS[key]
    digests = hashes(out, OUTPUTS[key])
    require(digests == record["output_sha256"], f"Different {key} results")
    study = load(out/"summary.json")
    design = load(audit.CONFIG)
    source = market(folder)
    widths = [len(source[0].columns), len(source[1]), len(source[3])]
    names = [[], *[[k] for k in design["drivers"]], *design["combinations"]]
    require(widths[0] == size and len(names) == 14 and study["assumptions"] == design["drivers"]
            and list(study["cases"]) == ["+".join(x) or "baseline" for x in names], "Changed design")
    baseline, effects, cases = {}, {}, {}
    with ExitStack() as stack:
        readers = [stack.enter_context(pd.read_csv(out/f, chunksize=n*len(CLOCK), float_precision="round_trip"))
                   for f, n in zip(audit.FILES[:3], widths, strict=True)]
        for drivers, tables in zip(names, zip(*readers, strict=True), strict=True):
            label = "+".join(drivers) or "baseline"
            changes = [r for d in drivers for r in design["drivers"][d]]
            cases[label] = audit.audit_case(label, tables, audit.perturb(source, changes),
                                            baseline, effects, drivers, study["cases"][label])
    differences = _control(folder, dict(
        balance=pd.DataFrame(baseline["price"], CLOCK, source[0].columns).rename_axis(
            index="utc_start", columns="area").stack().rename("simulated_price_eur_per_mwh").reset_index(),
        dispatch=pd.DataFrame(baseline["dispatched"], CLOCK, source[1].index),
        transfers=pd.DataFrame(baseline["flows"], CLOCK, source[3].index)))
    if key == "joint":
        require(cases == load(HISTORICAL)["cases"], "Different 47-area audit")
    return dict(cases=cases, original_differences=differences, output_sha256=digests,
                rows={f: n*len(CLOCK)*len(names) for f, n in zip(audit.FILES[:3], widths, strict=True)})


def run(output):
    frozen = load(LOCK)
    require(plan() == frozen, "Unregistered inputs")
    output.mkdir(parents=True, exist_ok=False)
    for key, (folder, _, _) in PANELS.items():
        start, ok = perf_counter(), False
        try:
            options = dict(grid_dir=GRID, grid_interval=GRID_TIME) if key == "national" else {}
            run_price_driver_study(folder, audit.CONFIG, output/key, **options)
            result = ledger(key, output/key, frozen["panels"][key])
            write(output/(key+".json"), result)
            print(key, result["rows"], flush=True)
            ok = True
        finally:
            write(output/(key+"-cost.json"), dict(seconds=round(perf_counter()-start, 3), complete=ok))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT/"run-01")
    args = parser.parse_args()
    if args.register:
        write(LOCK, plan())
    else:
        run(args.output)
