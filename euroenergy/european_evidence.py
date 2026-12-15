"""Cross-check a common European reconstruction panel with separate evidence for each application."""

import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.annual_capacity_inventory import PARENT as DATED
from euroenergy.independent_configuration import MARKETS
from euroenergy.italian_locations import BENCHMARK_SHA as MARCH_REGISTER
from euroenergy.physical_registry import MARCH
from euroenergy.planning_window_audit import ORIGINAL
from euroenergy.planning_windows import INDEX, INDEX_SHA
from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256
from euroenergy.transformer_groups import ITALY


CHECKS = {
    "march-2026-verified-coverage": "70f769f4532c0de5490996af7b4436034905d2c7c4e3f648cff5c00c13f7da4f",
    "march-2026-transformer-groups": "8bde27db1b43f033630576ffe8cd3a13e45d0217feab5182a9054b493e9c7c0c",
    "planning-bridge-2026-2050": "f96dab222f8c731df031b625625e95137f9dc91ad0e88c16a8ef13996e6e5da4",
    "source-inventory-annual-capacity-2026": "d981602413e45d9eca67700d25015682cee721f4f46430f9a0ddc1ca2151c183",
    "source-inventory-independent-configuration-2026": DATED,
    "planning-independent-replays-2026": MARKETS,
    "source-inventory-zone-configuration-2026": MARCH_REGISTER,
    "italian-locations-2026": ITALY,
}
CASES = ("national-eur", "joint")
SAMPLES = ("all", "common_without_diagnostics")
MEASURES = ("price_eur_per_mwh", "spread_eur_per_mwh", "generation",
            "generation_excluding_realised_output_proxies", "free_commercial_exchange")
FLOWS = ("generation_mwh", "demand_mwh", "artificial_supply_mwh", "artificial_absorption_mwh")


def errors(folder, expected, times, zones):
    file = folder/"price_comparison.csv"
    if _sha256(file) != expected:
        raise ValueError("Different original price comparison")
    data = pd.read_csv(file, parse_dates=["utc_start"])
    data = data.loc[data.observed_zone.isin(zones)].set_index(["utc_start", "observed_zone"], verify_integrity=True)
    desired = pd.MultiIndex.from_product([times, zones])
    if (len(data) != len(desired) or not desired.isin(data.index).all() or not data.native_minutes.eq(15).all()
            or data.diagnostic_interval.dtype != bool):
        raise ValueError("Incomplete price panel or wrong resolution")
    data = data.reindex(desired)
    actual = data.observed_price_eur_per_mwh.to_numpy().reshape(len(times), len(zones))
    residual = data.simulated_price_eur_per_mwh.to_numpy().reshape(actual.shape)-actual
    diagnostics = data.diagnostic_interval.to_numpy().reshape(actual.shape)
    if not np.isfinite(residual).all() or not (diagnostics == diagnostics[:, :1]).all():
        raise ValueError("Missing or non-uniform price observations")
    return actual, residual, diagnostics[:, 0]


def check_means(array, labels, archived):
    expected = [archived[key]["mae"] for key in labels]
    if (set(labels) != set(archived) or not np.isfinite(array).all()
            or any(row["count"] != len(array) for row in archived.values())
            or not np.allclose(np.abs(array).mean(axis=0), expected, atol=1e-8, rtol=0)):
        raise ValueError("Different per-zone or spread errors")


def period(folder, evidence, zones, pairs):
    times = pd.date_range(evidence["start"], evidence["end_exclusive"], freq="15min", inclusive="left")
    if (list(zones) != evidence["observed_zones"] or evidence["domestic_spreads"] != pairs or len(times) != 672
            or len(set(zones)) != 38 or len(pairs) != 17 or evidence["quarters"] != len(times)):
        raise ValueError("Different comparison geography, clock or spread panel")
    results = evidence["results"]
    diagnostics = np.zeros(len(times), dtype=bool)
    observed, values = None, {}
    for case, record in results.items():
        actual, residual, bad = errors(folder/case, record["sha256"]["price_comparison.csv"], times, zones)
        if observed is not None and not np.array_equal(actual, observed):
            raise ValueError("Different matched prices across models")
        observed = actual
        values[case] = residual
        diagnostics |= bad
    if list(times[diagnostics]) != list(pd.to_datetime(evidence["diagnostic_union_utc"], utc=True)):
        raise ValueError("Different union of diagnostic times")
    metrics = {}
    for case in CASES:
        record = results[case]
        energy = record["energy_balance"]
        metrics[case] = dict(unserved_mwh=record["market_unserved_mwh"], runtime_seconds=record["elapsed_seconds"],
                             **{k: energy[k] for k in FLOWS})
        difference = values[case]
        spreads = np.column_stack([difference[:, zones.index(a)]-difference[:, zones.index(b)] for a, b in pairs])
        for sample in SAMPLES:
            mask = ~diagnostics if sample == SAMPLES[1] else np.ones(len(times), dtype=bool)
            reference = record[sample]
            check_means(difference[mask], zones, reference["by_zone"])
            check_means(spreads[mask], ["--".join(p) for p in pairs], reference["by_border"])
            for key, a in zip(MEASURES[:2], (difference, spreads), strict=True):
                if (reference[key]["count"] != a[mask].size
                        or abs(reference[key]["mae"]-np.abs(a[mask]).mean()) > 1e-8):
                    raise ValueError("Unmatched price or spread average")
            metrics[case][sample] = {k: reference[k] for k in (*MEASURES, "by_zone", "by_border")}
    return dict(start=evidence["start"], end_exclusive=evidence["end_exclusive"], quarters=len(times),
                common_quarters=int((~diagnostics).sum()), metrics=metrics)


def weighted(rows):
    n = sum(row["count"] for row in rows)
    if n <= 0 or any(row["count"] <= 0 for row in rows):
        raise ValueError("Empty comparison")
    return n, sum(row["count"]*row.get("mae", row.get("mae_mw")) for row in rows)/n


def paired(left, right):
    if (len(left) != len(right) or not left or any(a["count"] != b["count"] for a, b in zip(left, right))):
        raise ValueError("Comparison denominators must match in every period")
    count, old = weighted(left)
    _, new = weighted(right)
    if not np.isfinite([old, new]).all() or min(new, old) < 0:
        raise ValueError("Invalid error")
    return dict(count=count, national=old, joint=new, joint_minus_national=new-old)


def pool(windows):
    result = {k: {c: sum(v["metrics"][c][k] for v in windows) for c in CASES}
              for k in (*FLOWS, "unserved_mwh", "runtime_seconds")}
    for sample in SAMPLES:
        data = [[w["metrics"][c][sample] for w in windows] for c in CASES]
        result[sample] = {k: paired(*[[row[k] for row in group] for group in data]) for k in MEASURES}
        for level in ("by_zone", "by_border"):
            result[sample][level] = {
                k: paired(*[[row[level][k] for row in group] for group in data]) for k in data[0][0][level]}
    return result


def weekly_metrics(result):
    """Keep the per-study differences visible beside the pooled means."""
    return {sample: {key: paired(*[[result["metrics"][case][sample][key]] for case in CASES])
                     for key in MEASURES} for sample in SAMPLES}


def sensitivity(windows):
    """Check dependence on each study without ranking models for subsequent tuning."""
    if len(windows) < 2:
        raise ValueError("Require repeated comparisons")
    output = {}
    for omit in windows:
        rows = [r for key, r in windows.items() if key != omit]
        output[omit] = {m: paired(*[[r["metrics"][case]["all"][m] for r in rows] for case in CASES])
                        for m in MEASURES}
    return output


def geography(bench, windows, independent):
    prices = bench["march-2026-verified-coverage"]
    registry = bench["source-inventory-zone-configuration-2026"]["extension"]["by_zone"]
    annual = bench["source-inventory-annual-capacity-2026"]["extension"]["stable_march"]["by_zone"]
    years = bench["source-inventory-independent-configuration-2026"]["extension"]["windows"]
    physical = bench["march-2026-transformer-groups"]
    italy = bench["italian-locations-2026"]["coverage"]
    plans = bench["planning-bridge-2026-2050"]["nodes"]
    index = verified(INDEX, INDEX_SHA)["windows"]
    zones, catalogue = {}, Counter()
    for zone, info in prices["price_zones"].items():
        status = info["status"]
        if (status == "supported") != (zone in independent["all"]["by_zone"]):
            raise ValueError("Historical coverage and independent price sample differ")
        catalogued = info.get("catalog") is not None
        if catalogued:
            catalogue[status] += 1
        entry = dict(march_price_status=status, price_catalogued=catalogued, reasons=info["reasons"],
                     market_area=info["market_area"], eic=info.get("eic"), price_minutes=info["replay_price_minutes"],
                     observed_quarters=info["observed_quarters"], matched_quarters=info["matched_quarters"],
                     independent_price_mae_eur_per_mwh={s: independent[s]["by_zone"][zone] for s in SAMPLES}
                     if status == "supported" else None, split_market=None)
        zones[zone] = entry
        if zone not in registry:
            continue
        r = registry[zone]
        current = r["stable"]
        node = r["planning_area"]
        plan = plans[node]
        if (r["zone_eic"] != info["eic"] or plan["zone_reference"] != zone
                or plan["status"] != "inferred_reference" or current["facilities"] != annual[zone]["resources"]):
            raise ValueError("Different price, planning or facility identifiers")
        cases = {}
        for name, result in years.items():
            raw = result["raw_by_zone"][zone]
            bad = zone[:2] in result["excluded_countries"]
            fields = index[name]["countries"][zone[:2]]
            if (windows[name]["start"] != index[name]["start"]
                    or bad != (raw["capacity_status"] == "quarantined_scale")):
                raise ValueError("Different study dates or quarantine scope")
            cases[name] = dict(network_buses=fields["buses_per_zone"][zone], excluded_scale=bad,
                               screened_register=None if bad else raw["stable"])
        entry["split_market"] = dict(planning_reference=node, planning_status=plan["status"],
                                     connected_phases=plan["connected_phases"],
                                     reference_scenario_unserved_mwh=plan["unserved_mwh"],
                                     control_area_eics=r["control_area_eics"], march_stable_facilities=current["facilities"],
                                     march_reconciled_units=current["reconciled_units"],
                                     march_reconciled_mw=current["reconciled_mw"], annual_facility_match=annual[zone],
                                     independent_weeks=cases, norway_demand_proxy=physical["demand"].get(zone),
                                     italian_geographic_candidates=italy["candidates_by_zone"].get(zone))
    if (catalogue != prices["catalog_zone_counts"] or set(annual) != set(registry)
            or sum(r["split_market"] is not None for r in zones.values()) != 18
            or sum(r["march_price_status"] == "supported" for r in zones.values()) != 38):
        raise ValueError("Changed scope or price classification")
    return zones, dict(catalogue)


def run(base):
    bench = {name: verified(Path("docs/benchmarks")/(name+".json"), expected) for name, expected in CHECKS.items()}
    cases = {"march": ("market-geography/audited-march-2026", MARCH), **ORIGINAL}
    results, windows = {}, {}
    pairs, zones = None, None
    stamps = set()
    for key, (location, fingerprint) in cases.items():
        folder = base/location if key == "march" else base/location/key
        path = folder/"comparison.json"
        if key == "march":
            if _sha256(path) != fingerprint:
                raise ValueError("Changed original March comparison")
            report = json.loads(path.read_bytes())
            pairs, zones = report["domestic_spreads"], report["observed_zones"]
        else:
            report = verified(path, fingerprint)
            audit = bench["planning-independent-replays-2026"]["windows"][key]
            if (audit["original_comparison_sha256"] != fingerprint or report["start"] != audit["start"]
                    or audit["unchanged"]["price_comparison.csv"] != report["results"]["joint"]["sha256"]["price_comparison.csv"]):
                raise ValueError("Changed linked market comparison")
        result = period(folder, report, zones, pairs)
        times = set(pd.date_range(result["start"], result["end_exclusive"], freq="15min", inclusive="left"))
        if stamps.intersection(times):
            raise ValueError("Overlapping comparison periods")
        stamps.update(times)
        results[key] = result
        windows[key] = dict(start=result["start"], end_exclusive=result["end_exclusive"], comparison_sha256=fingerprint,
                            quarters=result["quarters"], common_quarters=result["common_quarters"],
                            errors=weekly_metrics(result))
    independent = pool([results[name] for name in ORIGINAL])
    areas, counts = geography(bench, windows, independent)
    return dict(schema_version=1, purpose="historical_reconstruction", forecast_eligible=False, dispatch_eligible=False,
                planning_windows_sha256=INDEX_SHA, benchmark_sha256=CHECKS, windows=windows,
                price_classification_scope="March quarter-hour comparison only", price_catalog_counts=counts,
                country_and_territory_coverage=bench["march-2026-verified-coverage"]["countries_and_territories"],
                five_country_candidate_coverage=bench["march-2026-transformer-groups"]["cohorts"],
                leave_one_week_out=sensitivity({k: results[k] for k in ORIGINAL}),
                areas=areas, development=pool([results["march"]]), independent=independent)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=Path("outputs/data-foundation"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.base)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(result, out, sort_keys=True, indent=2, allow_nan=False)
        out.write("\n")
    print(result["independent"]["all"]["price_eur_per_mwh"])
