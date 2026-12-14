"""Audit the earlier NOS3 reserve study and substitute its graph-matched NVE series."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.planning_identity import REGISTRY, bind_scenario, read_identity
from euroenergy.scenario_run import (
    _profile_clocks, _profiles, _slice_inputs, _storage_interpolation, _timeline_profiles,
)
from euroenergy.sources import _sha256


NVE = Path("data/raw/nve/nos3-reservoir")
API = "https://biapi.nve.no/magasinstatistikk/api/Magasinstatistikk/"
SOURCE_HASH = {
    "HentOffentligData": "c589d4c2678832358c11209c00ed57bfc50a40aa68901da5ed66ae04a6078001",
    "HentOmråder": "9d82f9ef35a2e5c0242142b031337e8e3a0d4d9eb8ae7ccc072e7c00b001ebec",
}
STORE = "NOS3:HRI"
CASES = {
    2040: "d23cb810f3861752b6467fccad3b82927e3f5330bea0dddb3565255af885a23f",
    2041: "3974b95070bc3b9e396af9e110b8e7a63e4c43967b1069664fb022195eb5e6c0",
}
NATIVE = {
    2040: ("march", "20a6e135dbc334952ceb7392cdacd6f9175b3d3ef37f094251c6343814aaa966"),
    2043: ("february", "7ebd5d41ead6299bcd2b9d82f9b0d1a1f9cdc8de486fd63951367575e4ae8ad5"),
    2044: ("winter", "400061bdd7bb8fd7ba450e66840a06bf84777fc0231b4180b944caf51e6e9240"),
    2045: ("winter", "23d76de92e5b9da6729ece61cb65d290536ee3d69a8ffefcbed62e370d384509"),
}


def native_receipt(prior, year):
    month, digest = NATIVE[year]
    prefix = f"continuous-{year}-{month}-nos3-observed-target-native-clock"
    path = prior / (prefix + ".receipt.json")
    if _sha256(path) != digest:
        raise ValueError(f"Different {year} native-clock archive receipt")
    return prefix, json.loads(path.read_bytes())


def _nve_data(folder, name):
    from urllib.parse import quote

    records = json.loads((folder / "download-receipt.json").read_bytes())
    [entry] = [r for r in records if r["metric"] == name]
    raw = (folder / (name + ".json")).read_bytes()
    if (entry["url"] != API + quote(name) or entry["status"] != 200 or entry["bytes"] != len(raw)
            or SOURCE_HASH[name] != entry["sha256"] or hashlib.sha256(raw).hexdigest() != entry["sha256"]
            or pd.Timestamp(entry["retrieved_utc"]).tzinfo is None):
        raise ValueError(f"Unverified NVE capture {name}")
    return json.loads(raw)


def norwegian_history(folder, identity):
    [definitions] = _nve_data(folder, "HentOmråder")
    zones = {r["omrnr"]: r["navn"].replace(" ", "") for r in definitions["elspot"] if r["omrType"] == "EL"}
    if (len(definitions["elspot"]) != 5 or zones != {i: f"NO{i}" for i in range(1, 6)}
            or set(zones.values()) != set(identity["historical_reference"]["NO"]["bidding_zone_eic"])):
        raise ValueError("Different NVE electricity price areas")
    records = _nve_data(folder, "HentOffentligData")
    selected = [r for r in records if r["omrType"] == "EL" and 1995 <= r["iso_aar"] <= 2025]
    rows = pd.DataFrame(selected)
    dates = pd.to_datetime(rows.dato_Id, format="%Y-%m-%d")
    iso = dates.dt.isocalendar()
    calendar = pd.date_range("1995-01-02", "2025-12-28", freq="W-SUN")
    if (not dates.dt.weekday.eq(6).all() or not iso.year.eq(rows.iso_aar).all()
            or not iso.week.eq(rows.iso_uke).all() or not rows.fyllingsgrad.ge(0).all()
            or not rows.kapasitet_TWh.gt(0.).all()
            or not np.allclose(rows.fyllingsgrad, rows.fylling_TWh / rows.kapasitet_TWh, rtol=0, atol=1e-6)
            or not rows.omrnr.isin(zones).all()):
        raise ValueError("Invalid NVE week, geography or fraction")
    table = rows.assign(date=dates, zone=rows.omrnr.map(zones)).pivot(index="date", columns="zone", values="fyllingsgrad")
    if (not table.index.equals(calendar) or not np.isfinite(table.values).all()
            or set(table) != set(zones.values())):
        raise ValueError("Incomplete NVE 1995–2025 history")
    return table


def target_curve(config, history, start, end, zone):
    # Reproduce the original UTC close and percentile convention. Change only the source area.
    sundays = pd.date_range(start - pd.Timedelta(days=7), end + pd.Timedelta(days=7), freq="W-SUN")
    weeks = history.index.isocalendar().week
    samples = [history.loc[weeks.eq(t.isocalendar().week), zone] for t in sundays]
    if any(len(sample) != 31 or not sample.between(0., 1.).all() for sample in samples):
        raise ValueError("Need one NVE observation per year for each study week")
    levels = [float(np.quantile(s, .10)) for s in samples]
    closes = pd.date_range(start + pd.Timedelta(hours=23, minutes=45), end, freq="D", inclusive="left")
    fractions = np.interp((closes.normalize() - start).days, (sundays - start).days, levels)
    field = "maximum_energy_mwh"
    profiles = _profiles({label: {field: {STORE: block[field][STORE]}}
                          for label, block in config["profiles"].items()}, {field: [STORE]})
    current = _timeline_profiles(config["phases"], profiles, closes)
    following, (_, weight) = _storage_interpolation(config["phases"], closes)
    clock = _profile_clocks(closes)
    index = np.arange(len(closes))
    now, = _slice_inputs(index, current, profiles, clock)
    later, = _slice_inputs(index, following, profiles, clock)
    maximum = now[:, 0] + weight * (later[:, 0] - now[:, 0])
    uncapped = fractions * config["storage"][STORE]["energy_mwh"]
    schedule = np.zeros(96 * (366 if start.is_leap_year else 365))
    schedule[clock[len(schedule)]] = np.minimum(maximum, uncapped)
    return schedule, {"source_zone": zone, "sunday_fractions": dict(zip(sundays.strftime("%Y-%m-%d"), levels)),
                      "checkpoints": len(closes), "capped": int((uncapped > maximum).sum()),
                      "first_target_mwh": float(schedule[clock[len(schedule)][0]])}


def reconstruct(prior, year, nve, registry, *, native=False):
    identity = read_identity(registry)
    [zone] = [z for z, n in identity["bidding_zone_to_node"].items() if n == STORE.split(":")[0]]
    history = norwegian_history(nve, identity)
    if native:
        name, receipt = native_receipt(prior, year)
        prefix = prior / name
        expected = receipt["config_sha256"]["target"]
        start = pd.Timestamp(receipt.get("score_start", "2040-03-01T00:00Z"))
        stop = pd.Timestamp(receipt["archive_end_exclusive"])
    else:
        prefix = prior / f"continuous-{year}-march-nos3-observed-target"
        receipt = json.loads(Path(str(prefix) + ".receipt.json").read_bytes())
        expected = CASES[year]
        start = pd.Timestamp(f"{year}-03-01T00:00Z")
        stop = pd.Timestamp(f"{year}-04-03T00:00Z")
    source = Path(str(prefix) + "-target.json")
    if (_sha256(source) != expected or receipt["config_sha256"]["target"] != expected
            or receipt["area"] != "NO3" or receipt["nve_sha256"] != SOURCE_HASH["HentOffentligData"]):
        raise ValueError("Unexpected legacy target inputs")
    config = json.loads(source.read_bytes())
    bind_scenario(identity, config, pd.Timestamp(receipt["start"]), stop)
    previous = config["reservoir_minimum_target_mwh_by_profile"]["2040"]
    original, old_info = target_curve(config, history, start, stop, receipt["area"])
    corrected, new_info = target_curve(config, history, start, stop, zone)
    if (not np.allclose(original, previous[STORE], rtol=0, atol=1e-6)
            or config["reservoir_minimum_target_year_by_profile"]["2040"] != year
            or config["reservoir_minimum_penalty_eur_per_mwh"][STORE] != 30.):
        raise ValueError("Earlier NO3 schedule cannot be reproduced")
    previous[STORE] = corrected.tolist()
    payload = (json.dumps(config, separators=(",", ":"), allow_nan=False) + "\n").encode()
    evidence = {"schema_version": 1, "role": "retrospective_planning_sensitivity", "store": STORE,
                "original": old_info, "corrected": new_info, "nve_sha256": SOURCE_HASH,
                "original_input_sha256": expected, "corrected_input_sha256": hashlib.sha256(payload).hexdigest(),
                "reference_years": [1995, 2025], "measured_weeks_per_area": len(history),
                "above_nameplate": {z: list(history.index[history[z].gt(1)].strftime("%Y-%m-%d"))
                                    for z in history if history[z].gt(1).any()},
                "maximum_change_mwh": float(abs(original - corrected).max()),
                "changed_targets": int((abs(original - corrected) > 1e-6).sum()),
                "start": start.isoformat(), "score_end_exclusive": f"{year}-04-01T00:00Z", "end": stop.isoformat()}
    if native:
        evidence.update(start=receipt["start"], score_start=start.isoformat(),
                        score_end_exclusive=receipt["score_end_exclusive"], receipt_sha256=NATIVE[year][1])
    return payload, evidence


def build(prior, year, nve, registry, output, *, native=False):
    payload, evidence = reconstruct(prior, year, nve, registry, native=native)
    output.mkdir(parents=True, exist_ok=False)
    with (output / "scenario.json").open("xb") as file:
        file.write(payload)
    with (output / "evidence.json").open("x", encoding="utf-8") as file:
        file.write(json.dumps(evidence, indent=2, allow_nan=False) + "\n")
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prior", type=Path, required=True)
    parser.add_argument("--year", type=int, choices=CASES, required=True)
    parser.add_argument("--nve", type=Path, default=NVE)
    parser.add_argument("--planning-registry", type=Path, default=REGISTRY)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.prior, args.year, args.nve, args.planning_registry, args.output), indent=2))
