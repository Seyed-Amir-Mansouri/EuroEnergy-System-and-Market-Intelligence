"""Read only pinned, publicly reported G01 development controls and isolated Nordic meter weeks."""

from dataclasses import dataclass
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np
import pandas as pd

from euroenergy.grid_zones import load_grid_with_country_assignments
from euroenergy.routing_inventory import verified
from euroenergy.sources import GRID_FILES, _sha256
from euroenergy.transformer_groups import BASE as ORIGINAL, groups
from euroenergy.zonal_comparison import _scores
from euroenergy.zonal_flow import _cut_signs, _regional_inputs, regional_market_grid
from euroenergy.zonal_inputs import read_registry
from euroenergy.zonal_replay import _assign_grid
from scripts.register_validation import design
from scripts.run_independent_meters import METER_SHA, _design, _meters
from scripts.validation_controls import development_window
from scripts.verify_european_dispatch import GRID_SHA
from scripts.verify_foundation import BENCH, require


BASE = Path("outputs/data-foundation")
ROOT = BASE/"g03"
REGISTER = "8bde27db1b43f033630576ffe8cd3a13e45d0217feab5182a9054b493e9c7c0c"
WINDOWS = {"july": "2026-07-06", "november": "2026-11-09"}
COUNTRIES = ("NO", "SE", "DK")
CASES = ("national-eur", "joint")


def register():
    """Both independently reconstructed exports must agree with the March audit."""
    doc = "march-2026-transformer-groups.json"
    reference = verified(BENCH/doc, REGISTER)
    development_window(reference["study_start_utc"], reference["study_end_exclusive_utc"], design())
    cohort = verified(BENCH/"march-2026-physical-registry.json", ORIGINAL)
    for number in ("01", "02"):
        folder = ROOT/f"register-{number}"
        require(verified(folder/"verified.json", REGISTER) == reference and
                all(_sha256(folder/key) == row["sha256"] for key, row in reference["exports"].items()),
                "Changed five-country register")
        demand = BASE/f"physical-registry-march-{number}/norwegian-demand.csv"
        require(_sha256(demand) == cohort["exports"][demand.name]["sha256"], "Changed demand export")
    plants = pd.read_csv(folder/"assets.csv", dtype={"asset_id": str})
    require(len(plants) == reference["asset_records"] and not plants.confirmed_injection_bus.notna().any()
            and not plants[["dispatch_eligible", "forecast_eligible"]].any().any(), "Unsupported asset claim")
    hydro = plants.loc[plants.cohort.eq("NO_HYDRO")].copy()
    require(hydro.asset_id.is_unique and hydro.capacity_mw.gt(0).all()
            and hydro.candidate_bus.isna().equals(hydro.bus_evidence.eq("unresolved")), "Invalid hydro register")
    return hydro, pd.read_csv(demand), reference


@dataclass(frozen=True)
class Evidence:
    week: str
    country: str
    folder: Path
    clock: pd.DatetimeIndex
    clean: pd.Series
    summary: dict
    pairs: list
    report: dict
    archived: dict
    traces: dict


def history(week, country):
    require(week in WINDOWS and country in COUNTRIES, "Unregistered Nordic week or country")
    spec = design()
    g01 = verified(BENCH/"validation-baseline-v1.json", spec["baseline_sha256"])["windows"][week]
    first, end = development_window(g01["calibration_start"], g01["end_exclusive"], spec)
    start, _ = development_window(g01["start"], g01["end_exclusive"], spec)
    require(start == pd.Timestamp(WINDOWS[week], tz="UTC") and end-start == start-first == pd.Timedelta(days=7),
            "Wrong G01 clock or lookback")
    clock = pd.date_range(start, end, freq="15min", inclusive="left", name="utc_start")
    old = verified(BENCH/"independent-replay-2026.json", GRID_SHA)["independent_windows"][week]
    folder = BASE/"independent-2026"/week
    comparison = verified(folder/"comparison.json", g01["comparison_sha256"])
    require(_sha256(folder/"comparison.json") == old["comparison_sha256"], "Different physical replay")
    inputs = comparison["results"]["joint"]["sha256"]
    for file in ("summary.json", "border_exchanges.csv", "generation_dispatch.csv", "zonal_clearing.csv"):
        require(_sha256(folder/"joint"/file) == inputs[file], f"Different G01 joint input {file}")
    summary = json.loads((folder/"joint/summary.json").read_bytes())
    require(all(g01[k] == summary[k] for k in ("calibration_start", "start", "end_exclusive")),
            "Different joint market dates")
    archive = old["meters"][country]
    path = folder/"meters"/country
    settings = _design()["meters"][country]
    require(_sha256(path/"report.json") == archive["report_sha256"]
            and _sha256(path/"traces.csv") == archive["traces_sha256"], "Unmatched meter archive")
    report = json.loads((path/"report.json").read_bytes())
    require(report["plan_sha256"] == METER_SHA and report["country"] == country and report["window"] == week
            and report["comparison_sha256"] == old["comparison_sha256"] and report["quarters"] == len(clock)
            and pd.Timestamp(report["start"]) == start and pd.Timestamp(report["end_exclusive"]) == end
            and report["native_minutes"] == settings["native_minutes"], "Unmatched physical report")
    frame = pd.read_csv(path/"traces.csv", parse_dates=["utc_start"]).set_index(
        ["case", "utc_start"], verify_integrity=True)
    require(set(frame.index.get_level_values(0)) == set(report["runs"]), "Different historical controls")
    clean = pd.Series(~clock.isin(pd.to_datetime(comparison["diagnostic_union_utc"], utc=True)), index=clock)
    traces = {}
    for case in report["runs"]:
        row = frame.loc[case]
        require(row.index.equals(clock) and np.isfinite(row.to_numpy()).all(), "Incomplete archived dispatch")
        clean &= row[["unserved_mw", "artificial_mw"]].max(axis=1).le(1e-5)
        traces[case] = row
    require(clean.sum() == archive["common_clean_quarters"], "Mismatched historical exclusions")
    return Evidence(week, country, folder/"joint", clock, clean, summary, list(map(tuple, settings["pairs"])),
                    report, archive, traces)


def check_receipt(receipt, start, end, danish):
    if danish:
        query = parse_qs(urlparse(receipt["url"]).query)
        require(query == {"start": [start.strftime("%Y-%m-%dT%H:%M")], "end": [end.strftime("%Y-%m-%dT%H:%M")],
                          "timezone": ["UTC"], "limit": ["500"]} and receipt["status"] == 200
                and receipt["records"] == 336, "Mixed Danish delivery window")
    else:
        require(receipt["usage"] == "validation_only" and pd.Timestamp(receipt["start_utc"]) == start
                and pd.Timestamp(receipt["end_exclusive_utc"]) == end, "Mixed or ineligible meter window")


def observations(e):
    """Check receipt scope before reading payloads. Keep both Great Belt ends separate."""
    folder = Path("data/raw/nordic-independent")/e.week
    evidence = e.archived["meter_evidence"]
    hourly = e.country == "DK"
    if hourly:
        path = folder/"energinet/ProductionConsumptionSettlement-week-limit500.receipt.json"
        receipt = json.loads(path.read_bytes())
        require(evidence == {"ProductionConsumptionSettlement-week-limit500": receipt["sha256"]},
                "Changed Danish evidence")
    else:
        path = folder/evidence.get("capture", "se-meters")/"source-receipt.json"
        require(_sha256(path) == evidence["receipt_sha256"], "Changed meter receipt")
        receipt = json.loads(path.read_bytes())
    check_receipt(receipt, e.clock[0], e.clock[-1]+pd.Timedelta(minutes=15), hourly)
    if e.country == "NO":
        require((folder/"no-meters-retry-1").is_dir() == (path.parent.name == "no-meters-retry-1"),
                "Unexpected substitute capture")
    raw, record = _meters(Path("data"), folder, e.country, e.pairs, e.clock)
    require(record == evidence and np.isfinite(raw.to_numpy()).all(), "Different or missing meter records")
    if hourly:
        raw = raw.rename(columns=lambda c: "DK1--DK2-"+c.removesuffix("_mw"))
    else:
        raw = raw.loc[:, e.pairs].set_axis(["--".join(pair) for pair in e.pairs], axis=1)
    expected = e.clock[::4] if hourly else e.clock
    require(raw.index.equals(expected) and set(raw.columns) == set(e.archived["scores_mw"]),
            "Wrong meter inventory or native timestamps")
    valid = e.clean.resample("h").sum().eq(4) if hourly else e.clean
    for label, series in raw.items():
        for case in CASES:
            model = e.traces[case]
            y = model["DK1--DK2"].resample("h").mean() if hourly else model[label]
            for sample, mask in (("all", np.ones(len(y), bool)), ("common_without_diagnostics", valid)):
                original = e.archived["scores_mw"][label]["runs"][case][sample]
                scores = _scores(series.loc[mask], y.loc[mask])
                require(all(abs(value-original[k]) < 1e-7 for k, value in scores.items()),
                        "Native signed scores differ from historical benchmark")
    return raw, _sha256(path)


def network(e):
    root, geo = Path("data/grid"), Path("data/local/independent-2026")
    require({k: _sha256(root/k) for k in GRID_FILES} == e.report["grid_sha256"], "Different network vintage")
    path = geo/e.week
    spec, key = read_registry(path/f"{e.country}.json")
    end = pd.Timestamp(e.summary["end_exclusive"])
    grid, correction = load_grid_with_country_assignments(
        root, geo/"country-assignments.csv", pd.Timestamp(e.summary["calibration_start"]), end)
    zonal, evidence = _assign_grid(grid, root, path/f"{e.country}-grid", spec, e.clock[0], end)
    splits = [e.summary["zonal_reconstruction"], *e.summary["additional_zonal_reconstructions"]]
    local, = [s for s in splits if s["registry"]["country"] == e.country]
    require(correction == e.summary["bus_country_assignments"] and key == e.report["registry_sha256"]
            and local["registry_sha256"] == key and local["grid"] == evidence, "Changed grid assignments")
    cuts = {"--".join(p): _cut_signs(zonal, *p) for p in e.pairs}
    require({k: s.to_dict() for k, s in cuts.items()} == e.report["runs"]["joint"]["signed_branches"],
            "Changed measurement boundary or direction")
    market = regional_market_grid(grid, zonal, local, splits)
    region, powers, border = _regional_inputs(e.folder, market, e.country, spec["zones"], e.clock, preserve_net=True)
    require(border.limits == e.report["runs"]["joint"]["original_boundary_limits"], "Changed commercial targets")
    return market, region, powers, border, cuts


def connections(plants, demand, market):
    """Trace model endpoints only. Do not invent switch positions or plant terminals."""
    buses, lines = market.buses, market.branches
    linked = plants.loc[plants.candidate_bus.notna()]
    require(linked.candidate_bus.map(buses.area).eq(linked.zone).all()
            and linked.candidate_bus.map(buses.voltage).eq(linked.candidate_kv).all()
            and demand.bus_id.map(buses.area).eq(demand.zone).all(), "Stale Norwegian proxy geography")
    component = groups(lines)
    ends = {}
    for branch, a, b in lines[["bus0", "bus1"]].itertuples():
        for terminal, bus in enumerate((a, b)):
            ends.setdefault(bus, []).append(f"{branch}:bus{terminal}")
    require(set(linked.candidate_bus) | set(demand.bus_id) <= ends.keys(), "Missing model terminal")
    return plants.assign(transformer_component=plants.candidate_bus.map(component),
                         model_branch_ends=plants.candidate_bus.map(lambda b: "|".join(sorted(ends.get(b, [])))),
                         operator_terminal="unresolved", connection_validity="March proxy only")
