"""Audit only the six pre-registered historical replays. No trial reader or new model."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import terna
from euroenergy.danish_replay import november_denmark
from euroenergy.history import (AS_OBSERVED, MARKET_AREA, OFFER_CASES, OFFER_PRICES, _gb_history,
                                _load_exchanges, _series_frame)
from euroenergy.italian_replay import SOURCES
from euroenergy.replay_archive import verify_replay_sources
from euroenergy.settlement import read_settlement
from euroenergy.settlement_replay import _danish_production
from euroenergy.sources import PRICE_ZONES, _sha256, market_folder
from euroenergy.validation_archive import write
from euroenergy.zonal_inputs import read_zonal_archive
from euroenergy.zonal_replay import FUELS
from scripts.formation_alternatives import NO_FOLDERS, NO_REGISTRIES
from scripts.formation_development import file_digest
from scripts.formation_inputs import BASE, ORIGINAL, WEEKS, load
from scripts.formation_reproduction import FROZEN, historical_inputs, nomination, verify_trees
from scripts.formation_selection import NATIONAL
from scripts.register_validation import design
from scripts.validation_controls import development_window
from scripts.verify_foundation import require


REGIONS = {"SE": "sweden", "DK": "denmark", "NO": "norway", "IT": "italy"}
COUNTRY = {area: c for c in REGIONS for area in PRICE_ZONES[c]}
STEP = pd.Timedelta(minutes=15)


def same(observed, expected, what):
    a, b = np.asarray(observed, float), np.asarray(expected, float)
    require(a.shape == b.shape and np.isfinite(a).all() and np.allclose(a, b, atol=1e-6, rtol=0),
            f"Different {what}")


def dates(affected):
    return sorted(set(affected.index[affected].strftime("%Y-%m-%d")))


def capacity(series, study, fuel, key, gaps):
    """Dispatchable MW use only the prior week. Count proxy gaps before the legacy zero fill."""
    prior = pd.date_range(study[0]-7*pd.Timedelta(days=1), study[0], freq=STEP, inclusive="left")
    if fuel in AS_OBSERVED:
        actual = series.loc[study]
        require(not np.isinf(actual).any(), "Nonfinite proxy")
        if actual.isna().any() or actual.lt(0).any():
            gaps["proxy"][key] = dict(missing=int(actual.isna().sum()), negative=int(actual.lt(0).sum()),
                                      missing_dates_utc=dates(actual.isna()))
        return actual.clip(lower=0).fillna(0)
    earlier = series.loc[prior]
    require(not np.isinf(earlier).any(), "Nonfinite calibration")
    peak = earlier.max()
    used = pd.notna(peak) and peak > 0
    if earlier.isna().any():
        gaps["prior"][key] = dict(missing=int(earlier.isna().sum()), offered=bool(used),
                                  missing_dates_utc=dates(earlier.isna()))
    return pd.Series(1.1*peak, index=study) if used else None


def national_sources(archive, countries, full, root, week):
    for c in countries:
        if c == "GB":
            frame, _ = _gb_history(archive, full)
        elif c == "DK" and week == "november":
            frame, _ = november_denmark(root, archive, full)
        else:
            raw = json.loads((archive/"public_power"/f"{c}.json").read_bytes())
            cols = {r["name"]: r["data"] for r in raw["production_types"]
                    if r["name"] == "Load" or r["name"] in OFFER_PRICES}
            frame, _ = _series_frame(raw, cols, full)
        yield c, frame


def national_tables(frames, study):
    offers, demand, imputed = {}, {}, {}
    missing = {}
    gaps = dict(proxy={}, prior={})
    for c, frame in frames:
        area = MARKET_AREA.get(c, c)
        # A gap is eligible only when its two measured endpoints span at most 13 steps.
        observed = frame.index.to_series().where(frame.Load.notna())
        short = observed.bfill()-observed.ffill() <= 13*STEP
        load_mw = frame.Load.interpolate(method="time", limit_area="inside").where(short).loc[study]
        require(np.isfinite(load_mw).all() and load_mw.ge(0).all(), "Unresolved load")
        demand[area] = demand.get(area, 0) + load_mw
        imputed[area] = imputed.get(area, False) | frame.Load.loc[study].isna()
        for fuel in sorted(set(frame) & set(OFFER_PRICES)):
            key = f"{c}/{fuel}"
            if fuel in AS_OBSERVED:
                missing[key] = frame[fuel].loc[study].isna()
            mw = capacity(frame[fuel], study, fuel, key, gaps)
            if mw is not None:
                offers[key] = mw
    return offers, demand, imputed, gaps, pd.DataFrame(missing)


def paths(root, week):
    require(week in WEEKS, "Unknown historical week")
    if week == "march":
        registries = {c: root/f"{name}-market-march-2026.json" for c, name in REGIONS.items()}
        archives = {c: root/"raw"/("entsoe" if c == "NO" else "esett")/f"{name}-20260316-20260330"
                    for c, name in REGIONS.items() if c != "IT"}
        return registries, archives, root/"raw/energinet/march-2026-physical-exchange"
    prefix = NO_REGISTRIES.get(week)
    folder = root/"local"/((prefix+"-" if prefix else "")+"independent-2026")/week
    raw = root/"raw/nordic-independent"/week
    archives = dict(NO=raw/NO_FOLDERS.get(week, "no"), DK=raw/"dk", SE=raw/"se")
    return {c: folder/f"{c}.json" for c in REGIONS}, archives, raw/"energinet"


def fractions(volumes, fields, study, varying):
    # Thermal, Swedish hydro and nuclear shares never select delivery-week production.
    clock = next(iter(volumes.values())).index
    used = clock if varying else clock[clock < study[0]]
    block = pd.DataFrame({z: df.loc[used].reindex(columns=fields, fill_value=0).sum(axis=1, skipna=False)
                          for z, df in volumes.items()})
    prior = block.loc[block.index < study[0]].sum()
    require(len(used) and prior.sum() > 0 and np.isfinite(block).all().all() and block.ge(0).all().all(),
            "Invalid shares")
    shares = prior/prior.sum()
    if not varying:
        return pd.DataFrame([shares]*len(study), index=study)
    current = block.loc[study]
    return current.div(current.sum(axis=1).replace(0, np.nan), axis=0).fillna(shares)


def danish_gaps(missing, production):
    """Compare only complete missing hours to the native settlement total, never fill them."""
    result = {}
    for fuel, field in (("Wind onshore", "wind"), ("Wind offshore", "windOffshore"), ("Solar", "solar")):
        counts = missing["DK/"+fuel].resample("h").sum()
        complete = counts.index[counts == 4]
        measured = sum(production[z].loc[complete, field] for z in ("DK1", "DK2"))
        require(np.isfinite(measured).all() and measured.ge(0).all(), "Invalid Danish hourly production")
        result[fuel] = dict(whole_missing_hours=len(complete), positive_hours=int(measured.gt(0).sum()),
                            reported_mwh=round(float(measured.sum()), 6),
                            partial_hour_missing_quarters=int(counts[counts < 4].sum()))
    return result


def regional_tables(root, joint, full, national, load_mw, imputed, missing):
    study = joint.clock
    split = [joint.summary["zonal_reconstruction"], *joint.summary["additional_zonal_reconstructions"]]
    records = {r["registry"]["country"]: r for r in split}
    registry, archive, danish = paths(root, joint.week)
    for c, path in registry.items():
        rec = records[c]
        require(_sha256(path) == rec["registry_sha256"]
                and pd.Timestamp(rec["registry"]["valid_from_utc"]) == full[0]
                and pd.Timestamp(rec["registry"]["valid_to_utc"]) == full[-1]+STEP, "Wrong regional archive")
        if c in archive:
            require(_sha256(archive[c]/"source-receipt.json") == rec["source_receipt_sha256"],
                    "Changed regional receipts")
    offers = {k: v for k, v in national.items() if k.split("/")[0] not in REGIONS}
    demand = {k: v for k, v in load_mw.items() if k not in REGIONS}
    flags = {k: v for k, v in imputed.items() if k not in REGIONS}
    gaps = dict(proxy={}, prior={})
    norway, _, _ = read_zonal_archive(registry["NO"], archive["NO"], full)
    for zone, frame in norway.items():
        demand[zone] = (frame.load+frame.get("pumping", 0)).loc[study]
        flags[zone] = pd.Series(False, index=study)
        for psr in sorted(set(frame)-{"load", "pumping"}):
            key = f"{zone}/{psr}"
            mw = capacity(frame[psr], study, FUELS[psr], key, gaps)
            if mw is not None:
                offers[key] = mw

    inferred = {}
    for c in ("DK", "SE"):
        rec = records[c]
        volumes, proof = read_settlement(registry[c], archive[c], full)
        require(not rec["settlement_demand"], "Unexpected absolute settlement load")
        inferred[c] = proof.get("inferred_production", {})
        loads = pd.DataFrame({z: v.load.loc[study] for z, v in volumes.items()})
        for z in volumes:
            demand[z] = load_mw[c]*loads[z]/loads.sum(axis=1)
            flags[z] = imputed[c]
        if c == "DK":
            volumes, hashes = _danish_production(danish, full)
            require(hashes == rec["energinet_sha256"], "Unexpected Denmark settlement data")
            comparison = danish_gaps(missing, volumes)
        for key, rule in rec["offer_allocation"].items():
            fuel = key.split("/")[1]
            varying = fuel in {"Wind offshore", "Wind onshore", "Solar"}
            method = "delivery_share" if varying else "calibration_energy_share"
            require(rule["method"] == method and key.startswith(c+"/"), "Incorrect allocation clock")
            weights = fractions(volumes, rule["categories"], study, varying)
            for z in weights:
                offers[f"{z}/{fuel}"] = national[key]*weights[z]

    # Rebuild technology shares only from 2024. Do not open monthly TotalLoad workbooks.
    it = records["IT"]
    shares, lineage = terna.allocation(root/"raw/terna", it["registry"], "GenerationPlants")
    require(lineage["sha256"] == it["terna"]["GenerationPlants"]["sha256"] and not it["absolute_load"],
            "Unexpected Italian allocation basis")
    for key, mw in national.items():
        if key.startswith("IT/"):
            fuel = key.split("/")[1]
            for z, share in shares[SOURCES[fuel]].items():
                if share:
                    offers[f"{z}/{fuel}"] = mw*share
    zones = list(PRICE_ZONES["IT"])
    require(set(zones) <= set(joint.areas), "Missing Italian area")
    italy = joint.values["demand_mw"][:, joint.areas.get_indexer(zones)]
    same(italy.sum(axis=1), load_mw["IT"], "aggregate Italy load")
    for z in zones:
        flags[z] = imputed["IT"]
    return offers, demand, flags, gaps, inferred, comparison


def check_tables(r, folder, offers, demand, flags):
    require(set(offers) == set(r.offers.index) and set(flags) == set(r.areas)
            and set(demand) == set(r.areas)-(set(PRICE_ZONES["IT"]) if r.case == "joint" else set()),
            "Different offer or load coverage")
    same(r.values["available_mw"], np.column_stack([offers[o] for o in r.offers.index]), "offer capacity")
    same(r.values["demand_mw"][:, r.areas.get_indexer(list(demand))], np.column_stack(list(demand.values())),
         "area load")
    file = folder/r.case/"zonal_clearing.csv"
    require(_sha256(file) == r.comparison["results"][r.case]["sha256"][file.name], "Changed area flags")
    rows = pd.read_csv(file, usecols=["utc_start", "area", "demand_interpolated"], parse_dates=["utc_start"])
    reported = rows.pivot(index="utc_start", columns="area", values="demand_interpolated")
    filled = pd.DataFrame(flags, index=r.clock)
    require(filled.equals(reported.loc[r.clock, filled.columns]) and
            int(filled.sum().sum()) == r.summary["interpolated_market_demand_intervals"], "Different load gaps")
    proxies = r.offers.fuel.isin(AS_OBSERVED)
    affected = filled.any(axis=1)
    return dict(offers=len(offers), proxy_offers=int(proxies.sum()), reconstructed_load_areas=len(demand),
                interpolated_by_area={k: int(v.sum()) for k, v in flags.items() if v.any()},
                interpolated_dates_utc={k: dates(v) for k, v in flags.items() if v.any()},
                interpolated_area_quarters=int(filled.sum().sum()), affected_quarters=int(affected.sum()),
                affected_outside_diagnostics=int((affected & r.clean).sum()))


def check_bounds(r, raw):
    """Test the 27 evaluated routes separately from the fixed exogenous schedules."""
    links = ["--".join(pair) for pair in r.comparison["dispatch_panel"]["commercial_corridors"]]
    fixed = r.links.index[r.links.fixed_trade]
    require(len(set(links)) == len(links) == 27 and not set(links).intersection(fixed)
            and len(fixed) == 26, "Wrong scored or fixed routes")
    missing = {}
    for name in links:
        prior = raw[name].loc[raw[name].index < r.clock[0]]
        require(len(prior) == 672 and prior.index.equals(r.clock-pd.Timedelta(days=7)), "Wrong trade history")
        if prior.isna().any():
            missing[name] = int(prior.isna().sum())
        peak = prior.abs().max()
        require(np.isfinite(peak) and peak > 0, "No prior peak")
        index = r.links.index.get_loc(name)
        for field, sign in (("lower_mw", -1), ("upper_mw", 1)):
            same(r.values[field][:, index], np.full(len(r.clock), sign*peak), "free trade bound")
    for name in fixed:
        a, b = [COUNTRY.get(z, z) for z in name.split("--")]
        key = "--".join(sorted((a, b)))
        require(key not in links, "Scored exchange used as fixed schedule")
        schedule = raw[key].loc[r.clock]*(1 if a < b else -1)
        for field in ("lower_mw", "upper_mw"):
            same(r.values[field][:, r.links.index.get_loc(name)], schedule, "fixed trade or missing schedule")
    return dict(scored_peak_bounds=len(links), fixed_observed=len(fixed), missing_prior=missing,
                other_free_not_rebuilt=len(r.links)-len(links)-len(fixed))


def audit_week(week, record, root=Path("data"), base=BASE):
    require(week in WEEKS, "Historical weeks only")
    national, joint = (load(week, c, base) for c in (NATIONAL, "joint"))
    ref = record["windows"][week]
    require(national.fingerprint == joint.fingerprint == ref["comparison_sha256"]
            and national.clock.equals(joint.clock), "Different historical controls")
    first, end = development_window(joint.summary["calibration_start"],
                                    joint.summary["input_archive_end_exclusive"], design())
    full = pd.date_range(first, end, freq=STEP, inclusive="left")
    require(len(full) == 1344 and full[672:].equals(joint.clock), "Wrong prior and study")
    folder = base/"market-geography/audited-march-2026" if week == "march" else base/ORIGINAL[week][0]/week
    inputs = folder/NATIONAL/"base_sources.json"
    coverage = folder/NATIONAL/"coverage.csv"
    for r in (national, joint):
        hashes = r.comparison["results"][r.case]["sha256"]
        require(r.summary["offer_assumptions"] == asdict(OFFER_CASES["reference"])
                and r.summary["transfer_case"] == "symmetric_peak" and hashes[inputs.name] == _sha256(inputs)
                and r.summary["market_input_manifest_sha256"] == joint.summary["market_input_manifest_sha256"],
                "Unexpected input assumptions or sources")
    require(_sha256(coverage) == national.comparison["results"][NATIONAL]["sha256"][coverage.name],
            "Different control coverage")
    dates = [t.strftime("%Y-%m-%dT%H:%MZ") for t in (first, end)]
    inventory = verify_replay_sources(root, *dates, separate_prices="frozen_plan" in joint.comparison)
    require(inventory == json.loads(inputs.read_bytes())
            and inventory["manifest_sha256"] == joint.summary["market_input_manifest_sha256"], "Different archive")
    archive = market_folder(root, *dates)
    rows = pd.read_csv(coverage)
    countries = list(rows.loc[rows.market_status.eq("modelled"), "country"])
    require(len(countries) == len(set(countries)) == 34, "Different national coverage")
    sources = national_sources(archive, countries, full, root, week)
    offers, demand, flags, gaps, missing = national_tables(sources, joint.clock)
    n = check_tables(national, folder, offers, demand, flags)
    split, loads, assigned, no_gaps, inferred, dk = regional_tables(root, joint, full, offers, demand, flags, missing)
    j = check_tables(joint, folder, split, loads, assigned)
    raw = _load_exchanges(archive, full, countries)
    n["exchange"], j["exchange"] = check_bounds(national, raw), check_bounds(joint, raw)
    candidate, lineage = historical_inputs(joint, base)
    for field in ("available_mw", "demand_mw", "lower_mw", "upper_mw"):
        require(np.array_equal(candidate.values[field], joint.values[field]), "Different candidate inputs")
    require(lineage["aggregate_input_sha256"] == ref["selected_input_sha256"], "Changed nominee")
    missing_proxy = missing.any(axis=1)
    require(int(missing.sum().sum()) == sum(v["missing"] for v in gaps["proxy"].values()),
            "Wrong proxy missing count")
    return dict(start_utc=joint.clock[0].isoformat(), comparison_sha256=joint.fingerprint,
                source_manifest_sha256=inventory["manifest_sha256"], national=n, joint_and_candidate=j,
                national_gaps=gaps, norway_zonal_gaps=no_gaps, settlement_residuals=inferred,
                national_proxy_missing_quarters=int(missing_proxy.sum()),
                national_proxy_missing_outside_diagnostics=int((missing_proxy & joint.clean).sum()),
                danish_missing_hour_comparison=dk)


def audit():
    record = nomination()
    verify_trees(record)
    weeks = {w: audit_week(w, record) for w in WEEKS}
    scripts = ("dependencies", "inputs", "alternatives", "reproduction")
    versions = {name: file_digest(Path("scripts")/f"formation_{name}.py") for name in scripts}
    return dict(schema_version=1, use="historical_input_audit_only", trial_access=False,
                qualified_regions=[], nomination_sha256=FROZEN, design_sha256=record["design_sha256"],
                code_sha256=versions, italian_load_check="national_total_only",
                excluded_realised_proxy_fuels=sorted(AS_OBSERVED), weeks=weeks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    write(args.output, audit())
