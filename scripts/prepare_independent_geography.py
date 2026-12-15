"""Prepare retrospective market registries and geographic candidates for the fixed 2026 replays."""

import argparse
import json
import os
from pathlib import Path

import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.grid_zones import load_grid_with_country_assignments, run_grid_zone_crosswalk
from euroenergy.independent_panel import PLAN, load_panel
from euroenergy.nordic_panel import load_nordic_panel
from euroenergy.nordic_plan import NORDIC_SHA256, read_nordic_plan
from euroenergy.sources import _sha256
from euroenergy.validation_plan import PLAN_SHA256, check_geography, read_plan
from euroenergy.zonal_inputs import check_registry_portfolio, read_registry
from euroenergy.zonal_replay import _assign_grid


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
                study_window=panel.window, plan_sha256=panel.plan_sha256, archive_sha256=panel.inventory_sha256,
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


def _design(nordic, routing, italian_may=False, external=False):
    if sum((nordic, routing, italian_may, external)) > 1:
        raise ValueError("Choose only one independent study")
    if external:
        from euroenergy.external_validation_plan import external_inputs

        return external_inputs()
    if italian_may:
        from euroenergy.italian_validation_plan import may_inputs

        return may_inputs()
    if routing:
        from euroenergy.routing_plan import PLAN_DIGEST, load_routing_panel, read_routing_plan

        return read_routing_plan(), load_routing_panel, PLAN_DIGEST
    if nordic:
        return read_nordic_plan(), load_nordic_panel, NORDIC_SHA256
    return read_plan(PLAN), load_panel, PLAN_SHA256


def prepare(root, output, *, nordic=False, routing=False, italian_may=False, external=False):
    plan, loader, plan_hash = _design(nordic, routing, italian_may, external)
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
        panel = loader(root, pd.date_range(first, end, freq="15min", inclusive="left"), start)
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
    report = check_geography(plan, registries, correction, plan_sha256=plan_hash)
    report["windows"] = {name: report["windows"][name] for name in windows}
    return report


def crosswalks(root, output, *, nordic=False, routing=False, italian_may=False, external=False):
    plan, _, _ = _design(nordic, routing, italian_may, external)
    for period, window in plan["windows"].items():
        if window["role"] != "independent":
            continue
        for country in COUNTRIES:
            run_grid_zone_crosswalk(
                root / "grid", output / f"{country}-boundaries.csv", output / period / f"{country}-grid",
                window["start"], as_of=window["calibration_start"],
                electrical_assignments=output / "NO-terminals.csv" if country == "NO" else None,
            )


def verify_assignments(root, output, *, nordic=False, routing=False, italian_may=False, external=False):
    """Rebuild the four assignments and distinguish evidence from network inference."""
    from euroenergy.italian_replay import italian_grid

    plan, _, digest = _design(nordic, routing, italian_may, external)
    correction = output / "country-assignments.csv"
    windows = {key: w for key, w in plan["windows"].items() if w["role"] == "independent"}
    registries = [output / w / f"{c}.json" for w in windows for c in COUNTRIES]
    audit = check_geography(plan, registries, correction, plan_sha256=digest)
    audit["windows"] = {key: audit["windows"][key] for key in windows}
    if audit != json.loads((output / "registry-check.json").read_bytes()):
        raise ValueError("Changed geography manifest")
    audit["scope"] = ("Replay network after electrical country corrections. Geographic matches and adjacency "
                      "inferences remain unconfirmed. Excludes the French SACOI transit bus from Italian counts.")
    for window, span in audit["windows"].items():
        if not span["dated_metadata_complete"]:
            raise ValueError("Incomplete dated registries")
        first, end = pd.Timestamp(span["calibration_start"]), pd.Timestamp(span["end_exclusive"])
        grid_dir = root / "grid"
        grid, _ = load_grid_with_country_assignments(grid_dir, correction, first, end)
        areas = span["assignments"] = {}
        for country in COUNTRIES:
            path = output / window
            spec, _ = read_registry(path / f"{country}.json")
            assign = italian_grid if country == "IT" else _assign_grid
            grid, evidence = assign(grid, grid_dir, path / f"{country}-grid", spec, first, end)
            buses = grid.buses.loc[grid.buses.country.eq(country)]
            inferred = evidence["inferred_from_domestic_connectivity"]
            terminals = evidence["electrical_terminals"]
            cuts = evidence.get("zero_injection_cut_sides", {})
            cuts = {k: v for k, v in cuts.items() if k in buses.index}
            total = evidence["geographic_buses"] + len(terminals) + len(inferred) + len(cuts)
            if (total != len(buses) or not buses.area.isin(spec["zones"]).all()
                    or spec["plan_sha256"] != digest or spec["study_window"] != window):
                raise ValueError("Incomplete or inconsistent bus assignment")
            areas[country] = {
                "network_buses": len(buses), "crosswalk_sha256": evidence["crosswalk_sha256"],
                "buses_per_zone": evidence["buses_per_zone"], "electrical_terminals": terminals,
                "geographic_candidates": evidence["geographic_buses"],
                "inferred_from_domestic_connectivity": dict(sorted(inferred.items())),
                "zero_injection_reporting_cuts": cuts, "unresolved": 0,
            }
    return audit


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--nordic", action="store_true", help="Use the frozen August and October plan")
    group.add_argument("--routing", action="store_true", help="Use the frozen June and September plan")
    group.add_argument("--italian-may", action="store_true", help="Prepare the verified May panel only")
    group.add_argument("--external", action="store_true", help="Use verified panels from the external trade design")
    phase = parser.add_mutually_exclusive_group()
    phase.add_argument("--crosswalks", action="store_true", help="Build crosswalks from previously prepared inputs")
    phase.add_argument("--verify-assignments", type=Path, help="Write an offline assignment audit")
    args = parser.parse_args()
    options = dict(nordic=args.nordic, routing=args.routing, italian_may=args.italian_may, external=args.external)
    if args.verify_assignments:
        audit = verify_assignments(args.root, args.output, **options)
        args.verify_assignments.parent.mkdir(exist_ok=True, parents=True)
        with args.verify_assignments.open("x", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(audit, indent=2, allow_nan=False, sort_keys=True) + "\n")
    elif args.crosswalks:
        crosswalks(args.root, args.output, **options)
    else:
        audit = prepare(args.root, args.output, **options)
        with (args.output / "registry-check.json").open("x", encoding="utf-8") as file:
            file.write(json.dumps(audit, indent=2, allow_nan=False) + "\n")
        print({name: row["dated_metadata_complete"] for name, row in audit["windows"].items()})
