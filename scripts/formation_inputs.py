"""Read the G01 control weeks and their exact transport-market tables, never trial inputs."""

from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.european_evidence import CASES
from euroenergy.planning_window_audit import ORIGINAL
from euroenergy.price_drivers import _read_replay, PRICE
from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256
from scripts.price_formation_diagnostics import panel
from scripts.rebuild_validation_baseline import SHAPES
from scripts.register_validation import design
from scripts.validation_controls import development_window
from scripts.verify_foundation import BENCH, require


WEEKS = ("march", *ORIGINAL)
BASE = Path("outputs/data-foundation")


@dataclass(frozen=True)
class Replay:
    week: str
    case: str
    clock: pd.DatetimeIndex
    areas: pd.Index
    offers: pd.DataFrame
    links: pd.DataFrame
    values: dict
    summary: dict
    comparison: dict
    actual: np.ndarray
    simulated: np.ndarray
    clean: np.ndarray
    fingerprint: str

    def aggregate(self, field, fuels=None):
        """Sum offers by delivery area. The historical table has one row per offer per quarter."""
        areas = self.areas.get_indexer(self.offers.area)
        keep = np.ones(len(areas), bool) if fuels is None else self.offers.fuel.isin(fuels).to_numpy()
        total = np.zeros((len(self.areas), len(self.clock)))
        np.add.at(total, areas[keep], self.values[field][:, keep].T)
        return total.T


def load(week, case, base=BASE):
    require(week in WEEKS and case in CASES, "Only the six frozen study weeks and two controls are eligible")
    spec = design()
    pinned = verified(BENCH/"validation-baseline-v1.json", spec["baseline_sha256"])
    row = pinned["windows"][week]
    development_window(row["calibration_start"], row["end_exclusive"], spec)
    first, end = development_window(row["start"], row["end_exclusive"], spec)
    clock = pd.date_range(first, end, freq="15min", inclusive="left", name="utc_start")
    require(len(clock) == 672, "Wrong replay clock")
    folder = base/"market-geography/audited-march-2026" if week == "march" else base/ORIGINAL[week][0]/week
    path = folder/"comparison.json"
    if week == "march":
        require(_sha256(path) == row["comparison_sha256"], "Changed original March report")
        report = json.loads(path.read_bytes())
    else:
        report = verified(path, row["comparison_sha256"])
    folder = folder/case
    hashes = report["results"][case]["sha256"]
    for file in ("summary.json", "generation_dispatch.csv", "zonal_clearing.csv", "border_exchanges.csv"):
        require(_sha256(folder/file) == hashes[file], f"Different {week}/{case}/{file}")
    summary = json.loads((folder/"summary.json").read_bytes())
    require(not summary.get("flow_based_domain") and all(summary[k] == row[k]
            for k in ("calibration_start", "start", "end_exclusive")), "Different transport replay")
    zones, dispatch = _read_replay(folder/"zonal_clearing.csv", clock, "area", [
        "demand_mw", "unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw",
        "balance_residual_mw", PRICE])
    offers, supply = _read_replay(folder/"generation_dispatch.csv", clock, "offer",
                                  ["generation_mw", "available_mw", "price"], ["area", "fuel", "country"])
    links, trades = _read_replay(folder/"border_exchanges.csv", clock, "border",
                                 ["simulated_exchange_mw", "lower_mw", "upper_mw"],
                                 ["origin", "destination", "fixed_trade", "capacity_basis"])
    areas = zones.index
    require((len(areas), len(links)) == SHAPES[case] and set(areas) == set(summary["market_areas"])
            and set(offers.area) | set(links.origin) | set(links.destination) <= set(areas)
            and links.fixed_trade.dtype == bool and (links.origin != links.destination).all(),
            "Invalid area or link mapping")
    observed, simulated, flagged = panel(folder, hashes["price_comparison.csv"], report["observed_zones"], clock)
    diagnostic = pd.to_datetime(report["diagnostic_union_utc"], utc=True)
    clean = ~clock.isin(diagnostic)
    require((~clean).sum() == row["diagnostic_quarters"] and not (clean & flagged).any(),
            "Different diagnostic sample")
    return Replay(week, case, clock, areas, offers, links, dispatch | supply | trades, summary,
                  report, observed, simulated, clean, row["comparison_sha256"])
