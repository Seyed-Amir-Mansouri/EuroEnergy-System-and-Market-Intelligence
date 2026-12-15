"""Independently recover the native G02 development labels from verified replay archives."""

from hashlib import sha256
import json

import numpy as np
import pandas as pd

from euroenergy.british_settlement import generation_versions
from euroenergy.history import AS_OBSERVED, COUNTRIES, COUNTRY_NAMES, GB_FUELS, MARKET_AREA
from euroenergy.planning_window_audit import ORIGINAL
from euroenergy.sources import market_folder
from scripts.formation_inputs import WEEKS
from scripts.formation_native import NativeBlock, validate_clock
from scripts.register_validation import design
from scripts.validation_controls import development_window
from scripts.verify_foundation import require


def read_checked(path, expected):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == expected, "Native source changed")
    return json.loads(raw)


def british(records, fuels, clock):
    versions = generation_versions(records)
    selected = versions.sort_values("publishTime").drop_duplicates(["fuelType", "startTime"], keep="last")
    native = selected.pivot(index="startTime", columns="fuelType", values="generation").reindex(clock)
    output = pd.DataFrame(index=clock)
    for fuel in fuels:
        codes = [k for k, v in GB_FUELS.items() if v == fuel]
        require(codes and set(codes) <= set(native.columns), "Missing native GB fuel component")
        output[fuel] = native[codes].sum(axis=1, min_count=len(codes))
    return output, output.isna()


def charts(records, fuels, clock):
    starts = pd.to_datetime(records["unix_seconds"], unit="s", utc=True)
    require(starts.is_unique and starts.is_monotonic_increasing and starts.equals(starts.floor(clock.freq)),
            "Invalid source starts")
    rows = [r for r in records["production_types"] if r["name"] in fuels]
    require(len(rows) == len(fuels) == len({r["name"] for r in rows}), "Missing or duplicate native fuel")
    frame = pd.DataFrame({r["name"]: r["data"] for r in rows}, index=starts, dtype=float)
    absent = pd.DataFrame({k: ~clock.isin(starts) for k in fuels}, index=clock)
    return frame.reindex(index=clock, columns=fuels), absent


def generation_blocks(archive, sources, observed):
    clock = observed.index
    validate_clock(clock)
    grouped = {}
    for country in observed.columns.get_level_values(0).unique():
        series = observed[country]
        fuels = list(series.columns)
        require(not AS_OBSERVED.intersection(fuels), "Realized generation proxy")
        name = "gb/generation.json" if country == "GB" else f"public_power/{country}.json"
        source = sources[name]
        minutes = source["native_minutes"]
        require(source["status"] == "available" and source["unit"] == "MW" and source["geography"] == country
                and minutes in ((30,) if country == "GB" else (15, 30, 60)), "Wrong generation source")
        raw = read_checked(archive/name, source["sha256"])
        loader = british if country == "GB" else charts
        n = minutes//15
        actual, absent = loader(raw, fuels, clock[::n])
        expanded = np.repeat(actual.where(actual >= 0).to_numpy(), n, axis=0)
        require(np.allclose(expanded, series.to_numpy(), rtol=0, atol=1e-8, equal_nan=True),
                f"{country} native labels differ from the frozen panel")
        grouped.setdefault(minutes, {})[country] = (actual, absent)
    return [NativeBlock(minutes, *(pd.concat({country: pair[i] for country, pair in rows.items()}, axis=1)
                                   for i in range(2))) for minutes, rows in sorted(grouped.items())]


def commercial_block(archive, sources, countries, measured):
    """Rebuild the registered sign and country priority without upsampling or filling."""
    labels = pd.DataFrame(index=measured.index, columns=measured.columns, dtype=float)
    for country in COUNTRIES:
        name = f"cbet/{country}.json"
        if country not in countries or name not in sources or sources[name]["status"] != "available":
            continue
        meta = sources[name]
        if not meta.get("series"):
            continue
        raw = read_checked(archive/name, meta["sha256"])
        start = pd.to_datetime(raw["unix_seconds"], unit="s", utc=True)
        for row in raw["countries"]:
            neighbour = COUNTRY_NAMES.get(row["name"])
            if not neighbour:
                continue
            origin, dest = (MARKET_AREA.get(k, k) for k in (country, neighbour))
            key = tuple(sorted((origin, dest)))
            if key not in labels:
                continue
            require(meta["native_minutes"] == 15 and meta["unit"] == "GW" and meta["geography"] == country
                    and start.is_unique and measured.index.isin(start).all(), "Unsupported commercial series")
            values = pd.Series(row["data"], index=start, dtype=float).reindex(measured.index)
            require(np.isfinite(values).all(), "Missing required trade observation")
            if labels[key].isna().all():
                labels[key] = values*(-1000 if key[0] == origin else 1000)
    require(np.isfinite(labels.to_numpy()).all()
            and np.allclose(labels, measured, atol=1e-8, rtol=0), "Different signed trade panel")
    return NativeBlock(15, labels, labels.isna())


def recover(joint, obs, root, base):
    require(joint.week in WEEKS and joint.case == "joint" and joint.fingerprint == obs.comparison_sha256,
            "Only the matched historical joint panel")
    start, stop = development_window(joint.summary["calibration_start"],
                                     joint.summary["input_archive_end_exclusive"], design())
    require(joint.clock[0] == start+pd.Timedelta(days=7) and joint.clock[-1]+pd.Timedelta(minutes=15) == stop
            and joint.clock.equals(obs.generation.index) and joint.clock.equals(obs.trade.index),
            "Different historical window")
    folder = (base/"market-geography/audited-march-2026" if joint.week == "march"
              else base/ORIGINAL[joint.week][0]/joint.week)/"joint"
    hashes = joint.comparison["results"]["joint"]["sha256"]
    manifest = read_checked(folder/"base_sources.json", hashes["base_sources.json"])
    sources = {r["source_id"]: r for r in manifest["sources"]}
    require(len(sources) == len(manifest["sources"]), "Ambiguous source manifest")
    archive = market_folder(root, *(t.strftime("%Y-%m-%dT%H:%MZ") for t in (start, stop)))
    coverage = folder/"coverage.csv"
    require(sha256(coverage.read_bytes()).hexdigest() == hashes["coverage.csv"], "Different source coverage")
    countries = set(pd.read_csv(coverage).query("market_status == 'modelled'").country)
    fuels = obs.generation.columns
    nonproxy = fuels[~fuels.get_level_values(1).isin(AS_OBSERVED)]
    generation = generation_blocks(archive, sources, obs.generation.loc[:, nonproxy])
    trade = commercial_block(archive, sources, countries, obs.trade)
    return generation, [trade], nonproxy
