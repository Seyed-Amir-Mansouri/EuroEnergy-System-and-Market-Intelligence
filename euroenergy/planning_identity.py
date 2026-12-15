"""Join historical and planning identities without reassigning prices or collapsing nodes."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.planning_registry import limit_digest
from euroenergy.zonal_inputs import check_registry_portfolio


REGISTRY = Path("data/planning-market-2026.json")
# Canonical content, regardless of checkout newline convention or key order.
FINGERPRINT = "b5cdd84e2d9b7240ba2a3cb16cacd615640fce7022246bc45ef30c005a61eb5f"


def _distinct(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("Duplicate planning registry key")
    return values


def read_identity(path):
    identity = json.loads(Path(path).read_bytes(), object_pairs_hook=_distinct)
    canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if hashlib.sha256(canonical).hexdigest() != FINGERPRINT:
        raise ValueError("Unrecognised planning market registry. Verify sources and rebuild the crosswalk.")
    codes = {z: code for spec in identity["historical_reference"].values()
             for z, code in spec["bidding_zone_eic"].items()}
    if any(code != BIDDING_ZONE_EIC[zone] for zone, code in codes.items()):
        raise ValueError("Historical zone identifier changed")
    return identity


def metadata(identity):
    return {"schema_version": 1, "canonical_sha256": FINGERPRINT, "basis": identity["basis"],
            "bidding_zone_to_node": identity["bidding_zone_to_node"],
            "historical_reference": identity["historical_reference"],
            "planning_phase_starts": [phase["from_utc"] for phase in identity["phases"]]}


def bind_replay(identity, splits, start, end, areas, corridors, *, panel=None, corrections=None):
    specs = [s["registry"] for s in splits]
    check_registry_portfolio(specs, start, end)
    reference = identity["historical_reference"]
    if {s["country"] for s in specs} != set(reference):
        raise ValueError("The planning bridge requires all four historical partitions")
    priority = set(identity["bidding_zone_to_node"])
    if not priority.issubset(areas) or set(reference).intersection(areas) or len(areas) != len(set(areas)):
        raise ValueError("Historical bidding areas must remain distinct")
    expected = set(identity["reference_paths"])
    actual = ["--".join(sorted((a, b))) for a, b in zip(corridors.origin, corridors.destination, strict=True)
              if a in priority or b in priority]
    if set(actual) != expected or len(actual) != len(expected):
        raise ValueError("Historical market endpoints differ from planning reference")
    if panel is not None:
        from euroenergy.planning_windows import bind

        return bind(identity, splits, start, end, panel, corrections, areas)
    for record in splits:
        spec = record["registry"]
        expected = reference[spec["country"]]
        if (record["registry_sha256"] != expected["sha256"]
                or set(spec["zones"]) != set(expected["bidding_zone_eic"])
                or any(spec[k] != expected[k] for k in ("control_area", "capacity_calculation_region", "coupling",
                                                       "market_time_unit_minutes", "valid_from_utc", "valid_to_utc"))):
            raise ValueError("Different historical market registry")
    return metadata(identity)


def validate_limits(identity, config):
    phases = identity["phases"]
    if (len(config["phases"]) != len(phases) or set(config["profiles"]) != {p["profile"] for p in phases}):
        raise ValueError("Missing or unexpected planning phase")
    routes = config["market"]["corridors"]
    if (set(routes) != set(identity["ordered_corridors"])
            or any(name != "--".join(ends) for name, ends in routes.items())):
        raise ValueError("Scenario corridor identity or direction changed")
    for actual, expected in zip(config["phases"], phases, strict=True):
        label = expected["profile"]
        if (pd.Timestamp(actual["from_utc"]) != pd.Timestamp(expected["from_utc"])
                or actual["profiles_by_month"] != [label] * 12):
            raise ValueError(f"Incorrect phase schedule for {label}")
        block = config["profiles"][label]
        lower, upper = block["lower_mw"], block["upper_mw"]
        if set(lower) != set(routes) or set(upper) != set(routes):
            raise ValueError(f"Missing corridor bounds for {label}")
        digest, active = limit_digest({tuple(ends): (lower[k], upper[k]) for k, ends in routes.items()})
        if digest != expected["ordered_limit_sha256"] or active != expected["active_corridors"]:
            raise ValueError(f"Directional limits disagree with the published {label} topology")


def bind_scenario(identity, config, start, stop):
    phases = identity["phases"]
    if not pd.Timestamp(phases[0]["from_utc"]) <= start < stop <= pd.Timestamp(phases[-1]["until_utc"]):
        raise ValueError("Outside documented planning horizon")
    market = config["market"]
    areas = set(market["areas"])
    if areas != set(identity["planning_nodes"]) or len(areas) != len(market["areas"]):
        raise ValueError("Planning nodes changed or were collapsed")
    if any(market.get(key) for key in ("conversion_links", "hydrogen_areas", "heat_areas",
                                       "synthetic_fuel_areas", "prosumer_parent_areas")):
        raise ValueError("Expected the electricity planning configuration")
    units = list(market["offers"].items()) + [(name, unit["area"]) for name, unit in config["storage"].items()]
    if any(name.split(":", 1)[0] != node or node not in areas for name, node in units):
        raise ValueError("Inconsistent offer or storage planning assignment")
    for profile in config["profiles"].values():
        if set(profile["demand_mw"]) != areas or set(profile["available_mw"]) != set(market["offers"]):
            raise ValueError("Inconsistent planning demand or generation coverage")
    validate_limits(identity, config)
    return metadata(identity)


def bind_archive(identity, config, summary):
    start, stop = (pd.Timestamp(summary[key]) for key in ("start", "end_exclusive"))
    assignment = bind_scenario(identity, config, start, stop)
    if summary.get("planning_assignment", assignment) != assignment:
        raise ValueError("Planning registry differs from the solved archive")
    return assignment


def label_replay(frame, column, identity, prefix=""):
    by_zone = identity["bidding_zone_to_node"]
    selected = frame[column].where(frame[column].isin(by_zone))
    frame[prefix + "reference_planning_node"] = selected.map(by_zone)
    frame[prefix + "bidding_zone_eic"] = selected.map(BIDDING_ZONE_EIC)


def label_scenario(tables, periods, identity):
    by_node = {node: zone for zone, node in identity["bidding_zone_to_node"].items()}
    phases = identity["phases"]
    starts = pd.DatetimeIndex([p["from_utc"] for p in phases])
    ix = starts.searchsorted(periods, side="right") - 1
    if np.any(ix < 0) or periods.max() >= pd.Timestamp(phases[-1]["until_utc"]):
        raise ValueError("Export interval outside planning phases")
    labels = np.asarray([p["profile"] for p in phases])[ix]
    for name, table in tables.items():
        table["planning_year"] = np.repeat(labels, len(table) // len(periods))
        for column in (("origin", "destination") if name == "exchanges" else ("area",)):
            prefix = "" if column == "area" else column + "_"
            zones = table[column].map(by_node)
            table[prefix + "historical_zone_reference"] = zones
            table[prefix + "historical_zone_eic"] = zones.map(BIDDING_ZONE_EIC)
