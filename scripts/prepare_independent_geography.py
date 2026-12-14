"""Prepare retrospective market registries and geographic candidates for the fixed 2026 replays."""

import argparse
import json
import os
from pathlib import Path

import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.grid_zones import run_grid_zone_crosswalk
from euroenergy.independent_panel import INVENTORY_SHA, PLAN, load_panel
from euroenergy.sources import _sha256
from euroenergy.validation_plan import PLAN_SHA256, check_geography, read_plan
from euroenergy.zonal_inputs import check_registry_portfolio, read_registry


COUNTRIES = {"NO": "norway", "SE": "sweden", "DK": "denmark", "IT": "italy"}
STATNETT = "https://www.statnett.no/for-aktorer-i-kraftbransjen/systemansvaret/for-aktorer-i-kraftmarkedet/"
SDAC = "https://www.entsoe.eu/network_codes/cacm/implementation/sdac/"
NORDIC = "https://publicationtool.jao.eu/PublicationHandbook/Nordic_PublicationTool_Handbook_v1.5.pdf"


def _registry(root, country, window, panel):
    # The template fixes the hypothesis to be tested. Its March observation
    # window supplies no evidence for the dates or presence of other zones.
    spec, _ = read_registry(root / f"{COUNTRIES[country]}-market-march-2026.json")
    zones = spec["zones"]
    evidence = {}
    for z in zones:
        document = panel.documents["prices"][z]
        if (document["in_domain"] != BIDDING_ZONE_EIC[z] or document["out_domain"] != BIDDING_ZONE_EIC[z]
                or document["period_quarters"] != 1344 or document["resolution"] != "PT15M"):
            raise ValueError(f"Unverified bidding area or market time unit for {z}")
        evidence[z] = {"eic": BIDDING_ZONE_EIC[z], "a44_sha256": document["sha256"]}
    if country == "IT":
        panel.limits(panel.prices.index[panel.prices.index >= panel.start], spec)
    citations = [SDAC] + ([NORDIC] if country != "IT" else []) + ([STATNETT] if country == "NO" else [])
    spec["source_refs"] = list(dict.fromkeys(spec["source_refs"] + citations))
    spec.update(valid_from_utc=window["calibration_start"], valid_to_utc=window["end_exclusive"],
                study_window=panel.window, plan_sha256=PLAN_SHA256, archive_sha256=INVENTORY_SHA,
                bidding_zone_evidence=evidence, usage="retrospective_reconstruction",
                geography_basis="Frozen geographic candidates and documented terminal exceptions",
                corridor_basis="Fixed model links. A44 does not verify physical boundaries or transfer limits.")
    return spec


def _assignments(source, output, windows, basis):
    rows = pd.read_csv(source, dtype=str, keep_default_na=False)
    for i, row in rows.iterrows():
        path = (source.parent / row.file).resolve()
        if _sha256(path) != row.sha256:
            raise ValueError(f"Changed geographic source {row.file}")
        rows.at[i, "file"] = Path(os.path.relpath(path, output.parent)).as_posix()
    inputs = []
    for window in windows:
        if not pd.to_datetime(rows.available_at_utc, utc=True).le(pd.Timestamp(window["calibration_start"])).all():
            raise ValueError("Source unavailable before calibration")
        inputs.append(rows.assign(valid_from_utc=window["calibration_start"], valid_to_utc=window["end_exclusive"],
                                  study_basis=basis))
    pd.concat(inputs, ignore_index=True).to_csv(output, mode="x", index=False, lineterminator="\n")


def prepare(root, output):
    plan = read_plan(PLAN)
    windows = {n: v for n, v in plan["windows"].items() if v["role"] == "independent"}
    output.mkdir(parents=True, exist_ok=False)
    norwegian = root / "raw/pilot-market-geography/norway-march-2026"
    correction = output / "country-assignments.csv"
    _assignments(norwegian / "fingrid-utsjoki/replay-country-assignments.csv", correction, windows.values(),
                 "Operator agreement, Finnish Utsjoki branch")
    terminals = output / "NO-terminals.csv"
    _assignments(norwegian / "electrical-terminals.csv", terminals, windows.values(),
                 "Operator-defined Mauranger and Blaafalli terminal sides")
    for country, name in COUNTRIES.items():
        path = norwegian / "boundaries.csv" if country == "NO" else root / f"{name}-boundaries-march-2026.csv"
        _assignments(path, output / f"{country}-boundaries.csv", windows.values(),
                     "2022 polygon candidate for the fixed reconstruction, individual connections unconfirmed")
    registries = []
    for period, window in windows.items():
        first, start, end = [pd.Timestamp(window[k]) for k in ("calibration_start", "start", "end_exclusive")]
        panel = load_panel(root, pd.date_range(first, end, freq="15min", inclusive="left"), start)
        specs = [_registry(root, c, window, panel) for c in COUNTRIES]
        check_registry_portfolio(specs, first, end)
        folder = output / period
        folder.mkdir()
        for spec in specs:
            country = spec["country"]
            path = folder / f"{country}.json"
            with path.open("x", encoding="utf-8", newline="\n") as file:
                file.write(json.dumps(spec, indent=2, allow_nan=False) + "\n")
            registries.append(path)
    report = check_geography(plan, registries, correction)
    report["windows"] = {name: report["windows"][name] for name in windows}
    return report


def crosswalks(root, output):
    plan = read_plan(PLAN)
    for period, window in plan["windows"].items():
        if window["role"] != "independent":
            continue
        for country in COUNTRIES:
            run_grid_zone_crosswalk(
                root / "grid", output / f"{country}-boundaries.csv", output / period / f"{country}-grid",
                window["start"], as_of=window["calibration_start"],
                electrical_assignments=output / "NO-terminals.csv" if country == "NO" else None,
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--crosswalks", action="store_true", help="Build crosswalks from previously prepared inputs")
    args = parser.parse_args()
    if args.crosswalks:
        crosswalks(args.root, args.output)
    else:
        audit = prepare(args.root, args.output)
        with (args.output / "registry-check.json").open("x", encoding="utf-8") as file:
            file.write(json.dumps(audit, indent=2, allow_nan=False) + "\n")
        print({name: row["dated_metadata_complete"] for name, row in audit["windows"].items()})
