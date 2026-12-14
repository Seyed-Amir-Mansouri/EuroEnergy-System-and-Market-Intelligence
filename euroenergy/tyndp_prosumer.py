"""Move TYNDP residential demand and supply behind a source-priced distribution link."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from euroenergy.sources import _sha256
from euroenergy.tyndp_hydrogen import _prosumer_wheeling
from euroenergy.tyndp_reference import HOURS, published_weather


def _read_load(path):
    with np.load(path, allow_pickle=False) as archive:
        profiles = dict(archive.items())
    if not profiles or any(values.shape != (len(HOURS),) or not np.isfinite(values).all() or (values < 0).any()
                           for values in profiles.values()):
        raise ValueError(f"{path}: expected nonnegative hourly load for a standard weather year")
    return profiles


def _distribution_links(market, profile, parent, destination, forward, reverse, charges):
    costs = market.setdefault("directed_transfer_costs", {})
    if charges == (0.0, 0.0):
        routes = [(f"distribution:{parent}", parent, destination, -reverse, forward, None)]
    else:
        routes = [
            (f"distribution:import:{parent}", parent, destination, 0.0, forward, charges[0]),
            (f"distribution:export:{parent}", destination, parent, 0.0, reverse, charges[1]),
        ]
    for name, origin, target, lower, upper, cost in routes:
        if name in market["corridors"]:
            raise ValueError(f"{name}: distribution route already exists")
        market["corridors"][name] = [origin, target]
        profile["lower_mw"][name], profile["upper_mw"][name] = lower, upper
        if cost is not None:
            costs[name] = cost


def build_tyndp_prosumer_scenario(input_path, reference, archive_root, output, year, weather):
    """Split an existing input-based single-year TYNDP case using a matched reference import."""
    input_path, reference, archive_root, output = map(Path, (input_path, reference, archive_root, output))
    weather = published_weather(year, weather)
    if (output / "scenario.json").resolve() == input_path.resolve():
        raise ValueError("Write the prosumer case separately")
    config = json.loads(input_path.read_bytes())
    meta = json.loads((reference / "summary.json").read_bytes())
    label = str(year)
    market = config["market"]
    if ((meta["target_year"], meta["weather_scenario"]) != (year, weather)
            or config.get("weather_scenarios") != {label: weather} or set(config["profiles"]) != {label}
            or config.get("signed_market_demand") or market.get("prosumer_parent_areas")):
        raise ValueError("Prosumer splitting requires a single-year input-based case and matched reference inputs")
    residential_path = reference / "source_prosumer_connection_hourly_mw.npz"
    combined_path = reference / "source_prosumer_and_ev_hourly_mw.npz"
    for source, field in ((residential_path, "source_prosumer_connection"), (combined_path, "source_prosumer_and_ev")):
        if not source.is_file() or _sha256(source) != meta.get(field, {}).get("sha256"):
            raise ValueError(f"{source}: reimport the source-based prosumer and EV profiles")
    residential = _read_load(residential_path)
    combined = _read_load(combined_path)
    native_path = reference / "demand_hourly_mw.npz"
    native = _read_load(native_path)
    line_path = archive_root / "Line-data.zip"
    if _sha256(line_path) != meta.get("input_sha256", {}).get(line_path.name):
        raise ValueError("Reference and distribution link workbooks must be from the same source archive")
    charges = _prosumer_wheeling(line_path)
    profile = config["profiles"][label]
    pumps = {}
    for name in market.get("variable_conversions", ()):
        pumps.setdefault(market["corridors"][name][0], []).append(name)
    rooftop = {}
    for offer, area in market["offers"].items():
        if offer.endswith(":Solar_PV_Rooftop"):
            rooftop.setdefault(area, []).append(offer)
    connection_coverage = {}
    for parent, local in residential.items():
        baseline = np.asarray(profile["demand_mw"][parent])
        expected = native.get(parent, 0.0) + combined[parent]
        if baseline.shape != expected.shape or not np.allclose(baseline, expected, rtol=0, atol=1e-8):
            raise ValueError(f"{parent}: modeled power demand differs from the verified native-plus-EV profiles")
        remainder = baseline - local
        if (remainder < -1e-8).any():
            raise ValueError(f"{parent}: residential demand exceeds aggregate demand")
        if parent != "CH00" and parent not in charges:
            raise ValueError(f"{parent}: no source distribution charge for its prosumer load")
        destination = f"prosumer:{parent}"
        if destination in market["areas"]:
            raise ValueError(f"{destination}: prosumer area already exists")
        market["areas"].append(destination)
        market.setdefault("prosumer_parent_areas", {})[destination] = parent
        profile["demand_mw"][parent] = np.maximum(0.0, remainder).tolist()
        profile["demand_mw"][destination] = local.tolist()
        load_mw = local.copy()
        supply_mw = np.zeros_like(local)
        for offer in rooftop.get(parent, ()):
            market["offers"][offer] = destination
            supply_mw += profile["available_mw"][offer]
        for pump in pumps.get(parent, ()):
            market["corridors"][pump][0] = destination
            market["conversion_links"][pump].pop("cost_eur_per_mwh_drawn", None)
            load_mw += profile["upper_mw"][pump]
        tariff = charges.get(parent, (0.0, 0.0))
        _distribution_links(market, profile, parent, destination, float(load_mw.max()), float(supply_mw.max()), tariff)
        connection_coverage[parent] = {
            "residential_load_mwh": float(local.sum()), "rooftop_pv_available_mwh": float(supply_mw.sum()),
            "heat_pumps": pumps.get(parent, []), "wheeling_eur_per_mwh_into_prosumer": tariff[0],
            "wheeling_eur_per_mwh_into_market": tariff[1],
        }
    if pumps.keys() - connection_coverage.keys():
        raise ValueError("Each modeled heat pump must have a matched residential connection")
    config["name"] += "_with_prosumer_distribution"
    config["basis"] += " Rooftop PV and home demand are balanced behind directional distribution charges."
    receipt = {
        "year": year, "weather_scenario": weather, "base_scenario_sha256": _sha256(input_path),
        "profiles_sha256": {path.name: _sha256(path) for path in (residential_path, combined_path, native_path, line_path)},
        "areas": connection_coverage,
        "assumptions": [
            "Existing residential and street EV schedules are unchanged.",
            "Rooftop PV supplies the residential node before net withdrawals incur the published wheeling charge.",
            "No residential storage capacity is added in this comparison.",
            "The reference workbook has no Swiss tariff row; CH00 uses a zero charge in both directions.",
        ],
    }
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        scenario, manifest = (Path(temp) / name for name in ("scenario.json", "coverage.json"))
        scenario.write_text(json.dumps(config, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
        receipt["scenario_sha256"] = _sha256(scenario)
        manifest.write_text(json.dumps(receipt, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        scenario.replace(output / scenario.name)
        manifest.replace(output / manifest.name)
    return receipt
