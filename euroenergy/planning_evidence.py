"""Audit the source chain of the six planning inputs behind the continuous reference run."""

import hashlib
import json
import mmap
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.eraa_bridge import ANCHORS, _asset_assumptions, commodity_inputs
from euroenergy.source_contract import source
from euroenergy.sources import _sha256
from euroenergy.tyndp_costs import CARBON, audit_tyndp_commodities
from euroenergy.tyndp_reference import BASE_WEATHER, HOURS, WEATHER_NAME, YEARS
from euroenergy.tyndp_scenario import WEATHER_TECH, build_tyndp_scenario, eraa_market_generation, planning_profiles


TERMS = "TYNDP 2026 Scenarios. CC BY 4.0 for scenario inputs."
ERAA_TERMS = "ENTSO-E ERAA source terms. Redistribution rights not verified."
REFERENCE = "7605663eef69d71a863cbd62632864975414990bdcd2f6ea7c264955193ed4d7"


def legacy_digest(path):
    """Project only the known weather metadata addition out of the current serialized case."""
    tag = b'"weather_scenarios":' + json.dumps(BASE_WEATHER, separators=(",", ":")).encode() + b","
    with path.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        offset = data.find(tag)
        if offset < 0 or data.find(tag, offset + 1) != -1:
            raise ValueError("Expected one explicit weather selector matching the verified anchors")
        with memoryview(data) as raw:
            digest = hashlib.sha256(raw[:offset])
            digest.update(raw[offset + len(tag):])
    return digest.hexdigest()


def _verify_files(raw, root, hourly, previous, current):
    raw_files, exports, receipts = {}, {}, {}
    for year, old, new in zip([*ANCHORS, *YEARS], previous["annual_inputs"], current["annual_inputs"], strict=True):
        if (old["year"] != year or old["weather"] != new["weather"]
                or old["unmatched_weather_capacity_mw"] != new["unmatched_weather_capacity_mw"]
                or old["stores_without_inflow"] != new["stores_without_inflow"]):
            raise ValueError(f"Different planning coverage at {year}")
        expected = {PureWindowsPath(p).as_posix(): v for p, v in old["input_sha256"].items()}
        actual = {PureWindowsPath(p).as_posix(): v for p, v in new["input_sha256"].items()}
        if expected != actual:
            raise ValueError(f"Changed planning input files for {year}")
        exports.update(actual)
        provider = "eraa-bridge" if year in ANCHORS else "tyndp-2026"
        for path in actual:
            if not path.endswith("/summary.json"):
                continue
            receipt = json.loads((root / path).read_bytes())
            if (receipt["target_year"] != year or receipt["weather_scenario"] != new["weather"].upper()
                    or not receipt["input_sha256"]):
                raise ValueError(f"Wrong year, weather or missing source in {path}")
            for name, value in receipt["input_sha256"].items():
                if PureWindowsPath(name).name != name or name in (".", ".."):
                    raise ValueError("Expected a raw archive file name")
                key = f"{provider}/{name}"
                if raw_files.setdefault(key, value) != value:
                    raise ValueError(f"Conflicting source archive versions for {key}")
        if year in ANCHORS:
            continue
        conditioning = new["conditioning_from_published_outputs"]
        if (conditioning["hourly_input_sha256"]
                != old["conditioning_from_published_outputs"]["hourly_input_sha256"]):
            raise ValueError(f"Different hourly conditioning series at {year}")
        receipt = json.loads((hourly / f"tyndp-hourly-{year}/summary.json").read_bytes())
        key = "tyndp-2026/NT+_TimeSeriesDashboard.zip"
        if raw_files.setdefault(key, receipt["input_sha256"]) != receipt["input_sha256"]:
            raise ValueError("Inconsistent source for hourly conditioning")
        receipts[str(year)] = {k: conditioning[k] for k in ("hourly_input_sha256", "hourly_receipt_sha256")}
    for path, digest in raw_files.items():
        if _sha256(raw / path) != digest:
            raise ValueError(f"Changed raw archive {path}")
    return {"raw_sha256": raw_files, "normalized_sha256": exports, "conditioning_sha256": receipts}


def _storage(frame, year):
    keys = ["node", "technology"]
    if frame.empty or frame[keys].isna().any().any() or frame.duplicated(keys).any():
        raise ValueError(f"Missing or duplicate storage key for {year}")
    columns = ["energy_mwh", "charge_mw"] + ([] if year in ANCHORS else ["discharge_mw"])
    for column in columns:
        values = frame[column]
        if (not np.isfinite(values.dropna()).all() or values.lt(0).any()
                or (values.isna().any() and not (year == 2026 and column == "charge_mw"))):
            raise ValueError(f"Invalid planning storage {column} for {year}")
    return columns


def storage_links(stores, generation):
    """Keep energy stocks without eligible generating MW out of the charge fallback count."""
    keys = ["node", "technology"]
    market = eraa_market_generation(generation).groupby(keys, as_index=False).capacity_mw.sum()
    joined = stores.merge(market, on=keys, how="left", validate="one_to_one")
    missing = {}
    for row in joined.loc[joined.capacity_mw.isna()].itertuples():
        candidates = generation.loc[generation.node.eq(row.node) & generation.technology.eq(row.technology)]
        missing[f"{row.node}:{row.technology}"] = {
            "energy_mwh": round(row.energy_mwh, 3), "charge_mw": None if pd.isna(row.charge_mw) else row.charge_mw,
            "reason": "no_generation_key" if candidates.empty else "no_positive_market_mw",
        }
    matches = joined.loc[joined.capacity_mw.notna()]
    inferred = matches.loc[matches.technology.eq("Battery") & matches.charge_mw.isna()]
    summary = {"eligible_storage_rows": len(matches), "unpaired_storage": missing,
               "unpaired_storage_mwh": round(float(joined.loc[joined.capacity_mw.isna(), "energy_mwh"].sum()), 3),
               "inferred_battery_charge_mw": round(float(inferred.capacity_mw.sum()), 3)}
    return summary, sorted(inferred.node + ":Battery")


def resource_gaps(raw, item, profiles):
    """Distinguish source-file omissions from lost keys during normalization."""
    year = item["year"]
    keys = set()
    with ZipFile(raw / "PECD.zip") as archive:
        for member in archive.namelist():
            if not member.startswith(f"PECD/{year}/") or not member.lower().endswith(".csv"):
                continue
            match = WEATHER_NAME.fullmatch(Path(member).name)
            if match is None:
                raise ValueError(f"Unrecognized PECD input {member}")
            node = match["node"] or match["solar_node"]
            technology = match["technology"] or f"Solar_PV_{match['solar']}"
            key = f"{node}:{technology}"
            if key in keys:
                raise ValueError(f"Repeated PECD source {key} in {year}")
            keys.add(key)
    if set(profiles) != keys:
        raise ValueError(f"PECD source keys and normalized profiles differ in {year}")
    with ZipFile(raw / "Hydro-Inflow.zip") as archive:
        inflows = set(archive.namelist())
    gaps = {}
    for key in sorted(set(item["unmatched_weather_capacity_mw"]) | set(item["stores_without_inflow"])):
        node, technology = key.split(":")
        if technology.startswith("H"):
            if f"Hydro-Inflow/Hydro Inflows/{year}/{node}_Hydro_Inflows_{technology}_{year}.csv" in inflows:
                raise ValueError(f"Missing normalized hydro profile has a source file for {key}")
            reason = "no_matching_inflow_file"
        elif technology in WEATHER_TECH:
            if f"{node}:{WEATHER_TECH[technology]}" in keys:
                raise ValueError(f"Missing normalized renewable profile has a source file for {key}")
            reason = "no_matching_pecd_file"
        else:
            reason = "no_technology_mapping"
        mw = item["unmatched_weather_capacity_mw"].get(key)
        gaps[key] = {"reason": reason, "unmatched_mw": round(mw, 3) if mw is not None else None}
    return gaps


def annual(raw, root, year_input, commodities, audit):
    year, weather = year_input["year"], year_input["weather"]
    bridge = year in ANCHORS
    records = []
    summary = {"weather": weather, "unmatched_weather_capacity_mw":
               round(sum(year_input["unmatched_weather_capacity_mw"].values()), 3),
               "stores_without_inflow": len(year_input["stores_without_inflow"])}
    edition = {2026: "ERAA 2024", 2028: "ERAA 2025 final"}.get(year, "TYNDP 2026 NT+")
    reference = root / (f"eraa-{year}" if bridge else f"tyndp-{year}-{weather}")
    supply = reference if bridge else root / f"tyndp-supply-{year}"
    resources = reference if bridge else root / f"tyndp-weather-{year}-{weather}"

    def add(field, path, areas, *, hourly=False, **meta):
        records.append(source(
            field, f"{edition}/{path.parent.name}/{path.name}", "planning", sorted(set(areas)),
            _sha256(path), ERAA_TERMS if bridge else TERMS, availability_basis="scenario_edition",
            available_at_utc=None, edition=edition, target_year=year, native_minutes=60 if hourly else None,
            clock="standard_year_hour_1_to_8760" if hourly else "target_year", **meta,
        ))

    for renewable, field, folder, name in (
        (False, "planning_demand", reference, "demand_hourly_mw.npz"),
        (True, "renewable_capacity_factor", resources, "renewable_capacity_factors.npz"),
    ):
        path = folder / name
        profiles = planning_profiles(path, renewable=renewable)
        receipt = json.loads((folder / "summary.json").read_bytes())
        key = "renewable_hourly_series" if renewable else ("demand_nodes" if bridge else "demand_node_count")
        if len(profiles) != receipt[key]:
            raise ValueError(f"Incomplete {field} archive at {year}")
        if renewable and not bridge:
            summary["resource_gaps"] = resource_gaps(raw / "tyndp-2026", year_input, profiles)
        if not renewable:
            energy = sum(float(v.sum()) for v in profiles.values())
            if not bridge and not np.isclose(energy, receipt["demand_total_mwh"], rtol=0, atol=1e-4):
                raise ValueError(f"Annual demand energy disagrees with the source at {year}")
            summary["source_demand_mwh"] = round(energy, 3)
            summary["excluded_ua00_demand_mwh"] = round(year_input.get("demand_mwh_outside_eraa_scope", {}).get("UA00", 0), 3)
        summary[field + "_series"] = len(profiles)
        add(field, path, [name.split(":")[0] for name in profiles], hourly=True,
            series=sorted(profiles), hours_per_series=len(HOURS), weather=weather)

    storage_path = supply / "storage_capacity.csv"
    stores = pd.read_csv(storage_path)
    for col in _storage(stores, year):
        field = "storage_" + col.rsplit("_", 1)[0]
        ids = stores.node + ":" + stores.technology
        add(field, storage_path, stores.node, series=sorted(ids), missing=sorted(ids[stores[col].isna()]))
    missing = stores.loc[stores.charge_mw.isna()]
    batteries = missing.loc[missing.technology.eq("Battery")]
    summary.update(storage_rows=len(stores), missing_charge_mw_rows=len(missing),
                   inferred_battery_charge_rows=len(batteries),
                   battery_mwh_with_inferred_charge=round(float(batteries.energy_mwh.sum()), 3))

    if bridge:
        folder = raw / "eraa-bridge"
        generation = pd.read_csv(reference / "generation_capacity.csv")
        links, inferred = storage_links(stores, generation)
        if (inferred != sorted(k for k in year_input["fallback_profile_or_charge"] if k.endswith(":Battery"))
                or len(inferred) != len(batteries)):
            raise ValueError("Missing battery charge capacities disagree with the scenario fallback log")
        summary.update(links)
        thermal, storage, _ = _asset_assumptions(folder, folder / ANCHORS[year][2], year, generation)
        for checked, saved in ((storage, stores), (thermal, pd.read_csv(reference / "thermal_costs.csv"))):
            pd.testing.assert_frame_equal(checked.reset_index(drop=True), saved, check_dtype=False, rtol=0, atol=1e-8)
        prices_path = folder / "ERAA_2025_Dashboard_RawData.zip"
        prices = commodity_inputs(prices_path, year)
        native = [(k, v["label"], v["unit"], v["currency_base_year"]) for k, v in prices.items()]
        summary["thermal_rows_checked"] = len(thermal)
    else:
        prices_path = commodities / "commodity_prices.csv"
        frame = pd.read_csv(prices_path)
        native = [(r.source_label, r.source_label, r.native_unit, audit["currency_base_year"])
                  for r in frame[frame.year == year].itertuples()]
        summary["thermal_rows_checked"] = audit["anchors"][str(year)]["archived_offer_reconciliation"]["thermal_rows"]
    for key, label, unit, base in native:
        field = "carbon_price" if key == CARBON else "fuel_price"
        add(field, prices_path, ["European scenario"], series_id=label, native_unit=unit, currency_base_year=base,
            heating_value_basis="net" if not bridge and key != CARBON else None)
    summary["currency_base_year"] = native[0][3]
    return records, summary


def planning(raw, case, hourly):
    root, archive = case / "reference-root", case / "continuous-inputs"
    old = json.loads((archive / "coverage.json").read_bytes())
    if (old["planning_years"] != [*ANCHORS, *YEARS] or old["source_hours_per_weather_year"] != len(HOURS)
            or old["scenario_sha256"] != REFERENCE or _sha256(archive / "scenario.json") != REFERENCE):
        raise ValueError("Expected the archived six-anchor scenario")
    with TemporaryDirectory() as work:
        rebuilt = Path(work) / "assembly"
        current = build_tyndp_scenario(root, rebuilt, YEARS, eraa_bridge=True, conditioned=True, hourly_root=hourly,
                                       weekly_checkpoints=True, weighted_daily_demand_response=True)
        if legacy_digest(rebuilt / "scenario.json") != REFERENCE:
            raise ValueError("Rebuilt scenario inputs differ from the reference beyond the weather selector")
        files = _verify_files(raw, root, hourly, old, current)
        commodities = Path(work) / "tyndp"
        audit = audit_tyndp_commodities(raw / "tyndp-2026", commodities, supply_root=root)
        files["commodity_exports"] = audit["output_sha256"]
        records, years = [], {}
        for item in current["annual_inputs"]:
            rows, summary = annual(raw, root, item, commodities, audit)
            records.extend(rows)
            years[str(item["year"])] = summary
    return records, files, {
        "scenario_sha256": current["scenario_sha256"], "without_weather_selector_sha256": REFERENCE,
        "raw_files_verified": len(files["raw_sha256"]), "normalized_files_verified": len(files["normalized_sha256"]),
        "conditioned_hourly_files": len(files["conditioning_sha256"]), "years": years,
    }
