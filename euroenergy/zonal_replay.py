"""Replace a historical national proxy with dated market areas on the same European grid."""

import hashlib
import json
from dataclasses import replace
from io import BytesIO
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.grid import Grid, bus_weights, corridor_ratings
from euroenergy.history import OFFER_PRICES, SEPARATE_MARKETS, _offer_segments, _transfer_limits
from euroenergy.sources import PRICE_ZONES, _sha256
from euroenergy.zonal_inputs import read_zonal_archive


# ENTSO-E PSR codes mapped to the existing replay's offer assumptions.
FUELS = {
    "B01": "Biomass", "B02": "Fossil brown coal / lignite", "B03": "Fossil coal-derived gas",
    "B04": "Fossil gas", "B05": "Fossil hard coal", "B06": "Fossil oil", "B09": "Geothermal",
    "B10": "Hydro pumped storage", "B11": "Hydro Run-of-River", "B12": "Hydro water reservoir",
    "B13": "Marine", "B14": "Nuclear", "B15": "Others", "B16": "Solar", "B17": "Waste",
    "B18": "Wind offshore", "B19": "Wind onshore", "B20": "Others",
}


def _infer_terminals(branches, zones):
    """Infer an unresolved domestic component only when all its mapped neighbours agree."""
    zones = zones.copy()
    # A domestic HVDC link can cross a bidding-zone border. Resolve the local
    # converter first so its two endpoints do not merge into one component.
    inferred = {}
    if "kind" in branches:
        local = {}
        converters = branches.loc[branches.kind.eq("converters"), ["bus0", "bus1"]]
        for left, right in converters.itertuples(index=False, name=None):
            if left not in zones.index or right not in zones.index:
                continue
            for bus, neighbour in ((left, right), (right, left)):
                if pd.isna(zones.at[bus]) and pd.notna(zones.at[neighbour]):
                    local.setdefault(bus, set()).add(zones.at[neighbour])
        for bus, candidates in local.items():
            if len(candidates) != 1:
                raise ValueError(f"Conflicting local converter assignments for {bus}")
            inferred[bus] = zones.at[bus] = next(iter(candidates))
    missing = set(zones.index[zones.isna()])
    neighbours = {bus: set() for bus in missing}
    subset = branches.loc[branches.bus0.isin(missing) | branches.bus1.isin(missing)]
    for a, b in subset[["bus0", "bus1"]].itertuples(index=False, name=None):
        if a in missing and b in zones.index:
            neighbours[a].add(b)
        if b in missing and a in zones.index:
            neighbours[b].add(a)
    while missing:
        todo, component, adjacent = [missing.pop()], set(), set()
        while todo:
            bus = todo.pop()
            component.add(bus)
            for neighbour in neighbours[bus]:
                if neighbour in missing:
                    missing.remove(neighbour)
                    todo.append(neighbour)
                elif pd.notna(zones.at[neighbour]):
                    adjacent.add(zones.at[neighbour])
        if len(adjacent) != 1:
            raise ValueError(f"No unique domestic neighbour zone for {sorted(component)}")
        inferred.update(dict.fromkeys(component, adjacent.pop()))
    if inferred:
        zones.update(pd.Series(inferred))
    # Connected components are sets. Keep evidence and downstream coverage hashes stable across processes.
    return zones, dict(sorted(inferred.items()))


def _assign_grid(grid, grid_dir, crosswalk, spec, start, end, *, transit_cuts=None):
    folder = Path(crosswalk)
    receipt = (folder / "summary.json").read_bytes()
    report = json.loads(receipt)
    raw = (folder / "bus_bidding_zones.csv").read_bytes()
    if (report["grid_buses_sha256"] != _sha256(Path(grid_dir) / "buses.csv")
            or report["output_sha256"] != hashlib.sha256(raw).hexdigest()):
        raise ValueError("Bus crosswalk checksum does not match the grid or its receipt")
    country, zones = spec["country"], spec["zones"]
    evidence = [s for s in report["sources"] if country in s["countries"]]
    if {s["area"] for s in evidence} != set(zones):
        raise ValueError("Crosswalk must cover all declared bidding zones")
    terminals = [s for s in report.get("electrical_assignments", []) if s["area"] in zones]
    for source in evidence + terminals:
        if (pd.Timestamp(source["valid_from_utc"]) > start or pd.Timestamp(source["valid_to_utc"]) < end
                or pd.Timestamp(source["available_at_utc"]) > start):
            raise ValueError("Dated bus evidence must be available by replay start and valid through replay end")
    rows = pd.read_csv(BytesIO(raw), dtype="string").set_index("bus_id", verify_integrity=True)
    buses = grid.buses.copy()
    selected = buses.index[buses.country.eq(country)]
    table = rows.loc[selected]
    mapped = table.bidding_zone.dropna()
    if (set(mapped) != set(zones) or not table.country.eq(country).all()
            or not table.loc[mapped.index, "bidding_zone_eic"].equals(mapped.map(BIDDING_ZONE_EIC).astype("string"))):
        raise ValueError("Crosswalk has invalid domestic zone identifiers")
    terminal_map = {r["bus_id"]: r["area"] for r in terminals}
    if terminal_map != table.loc[table.status.eq("mapped_electrically"), "bidding_zone"].to_dict():
        raise ValueError("Electrical mapping disagrees with crosswalk evidence")
    candidates = table.bidding_zone.copy()
    for bus, zone in (transit_cuts or {}).items():
        if bus not in selected or pd.notna(candidates.at[bus]) or zone not in zones:
            raise ValueError(f"Cannot replace an assigned bus with a transit cut at {bus}")
        candidates.at[bus] = zone
    assignment, inferred = _infer_terminals(grid.branches, candidates)
    buses.loc[selected, "area"] = assignment
    result = Grid(buses, grid.branches, grid.excluded)
    weights = bus_weights(result)
    if not set(zones).issubset(buses.loc[weights.index, "area"]):
        raise ValueError("Each zone needs at least one active AC site")
    return result, {
        "crosswalk_sha256": report["output_sha256"], "crosswalk_receipt_sha256": hashlib.sha256(receipt).hexdigest(),
        "geographic_buses": int(table.status.eq("mapped").sum()), "electrical_terminals": terminal_map,
        "inferred_from_domestic_connectivity": inferred, "buses_per_zone": assignment.value_counts().to_dict(),
    }


def _offers(actuals, spec, calibration, study, assumptions):
    rows, capacity, demand, pumping = [], {}, {}, {}
    for zone, frame in actuals.items():
        load = frame.loc[study, "load"]
        # A65 excludes storage absorption. Add only the separately reported pumping direction.
        pump = frame.loc[study, "pumping"] if "pumping" in frame else pd.Series(0.0, index=study)
        demand[zone] = load + pump
        pumping[zone] = float(pump.sum() / 4)
        for psr in frame.columns.difference(["load", "pumping"]):
            if psr not in FUELS:
                raise ValueError(f"No documented offer mapping for {zone} production type {psr}")
            fuel = FUELS[psr]
            for suffix, price, mw, basis in _offer_segments(
                    frame[psr], calibration, study, fuel, OFFER_PRICES[fuel], assumptions):
                offer = f"{zone}/{psr}{suffix}"
                rows.append(dict(offer=offer, country=spec["country"], area=zone, fuel=fuel,
                                 price=price, capacity_basis=basis))
                capacity[offer] = mw
    if not rows:
        raise ValueError("No zonal supply offers")
    return (pd.DataFrame(rows).set_index("offer"), pd.DataFrame(capacity, index=study),
            pd.DataFrame(demand, index=study), pumping)


def _zonal_corridors(history, grid, spec, schedules, calibration, study, transfer_case):
    country, zones = spec["country"], spec["zones"]
    # Collapse only the remote endpoint if the neighbouring system still has a country proxy.
    aliases = {zone: code for code, members in PRICE_ZONES.items() if code in history.demand and code != country
               for zone in members}
    flows = {}
    for (a, b), power in schedules.items():
        target = aliases.get(b, b)
        pair = tuple(sorted((a, target)))
        flows[pair] = flows.get(pair, 0) + (power if pair[0] == a else -power)
    ratings = {pair: value for pair, value in corridor_ratings(grid).items() if set(pair).intersection(zones)}
    rows, refs = [], {}
    for a, b in spec["fixed_external"]:
        if b not in SEPARATE_MARKETS:
            raise ValueError("Only separate markets can reuse a fixed national exchange")
        old = "--".join(sorted((country, b)))
        new = "--".join(sorted((a, b)))
        if not history.corridors.at[old, "fixed_trade"] or new in refs:
            raise ValueError("Expected a unique separate-market schedule")
        row = history.corridors.loc[old].to_dict()
        if (row["origin"] == country) != (a < b):
            raise ValueError("Fixed schedule direction differs after splitting the country")
        rows.append(dict(row, border=new, origin=min(a, b), destination=max(a, b)))
        refs[new] = history.reference_exchange[old]
    for (a, b), power in sorted(flows.items()):
        border = f"{a}--{b}"
        if (a, b) not in ratings or b in SEPARATE_MARKETS or a in SEPARATE_MARKETS:
            raise ValueError(f"Unmatched exchange {border} in the dated grid")
        reverse, forward, basis = _transfer_limits(power.loc[calibration], ratings[a, b],
                                                   directional=transfer_case == "directional_peak")
        rows.append(dict(border=border, origin=a, destination=b, limit_mw=max(reverse, forward), fixed_trade=False,
                         capacity_basis=basis, reverse_limit_mw=reverse, forward_limit_mw=forward))
        refs[border] = power.loc[study]
    expected = {"--".join(pair) for pair in ratings}
    if set(refs) != expected:
        raise ValueError(f"Market and physical border inventory disagree on {sorted(set(refs) ^ expected)}")
    unchanged = history.corridors.loc[history.corridors.origin.ne(country) & history.corridors.destination.ne(country)]
    borders = pd.concat([unchanged, pd.DataFrame(rows).set_index("border")], verify_integrity=True)
    references = pd.concat([history.reference_exchange[unchanged.index], pd.DataFrame(refs, index=study)], axis=1)
    return borders, references


def _reservoir_bids(offers, prices, calibration):
    """Historical sensitivity using each zone's preceding market price as a water-value proxy."""
    medians = {}
    for offer, row in offers.loc[offers.fuel.eq("Hydro water reservoir")].iterrows():
        if row.area not in prices:
            raise ValueError(f"No calibration price for reservoir bids in {row.area}")
        source, minutes, _ = prices[row.area]
        sample = source.reindex(calibration)
        if minutes != 15 or sample.empty or not np.isfinite(sample).all():
            raise ValueError("Reservoir price proxy requires complete native quarter-hour calibration prices")
        medians[row.area] = float(sample.median())
        offers.at[offer, "price"] = medians[row.area]
    if not medians:
        raise ValueError("No reservoir bids found in the zonal supply")
    return medians


def split_market(history, grid, grid_dir, registry, archive, crosswalk, timeline, assumptions, transfer_case, *,
                 reservoir_price_proxy=False):
    actuals, schedules, provenance = read_zonal_archive(registry, archive, timeline)
    spec = provenance["registry"]
    country = spec["country"]
    study = history.demand.index
    calibration = timeline[timeline < study[0]]
    if country not in history.demand or calibration.empty:
        raise ValueError("Zonal replay requires a national baseline and a calibration period")
    grid, provenance["grid"] = _assign_grid(grid, grid_dir, crosswalk, spec, study[0],
                                            study[-1] + pd.Timedelta(minutes=15))
    offers, available, demand, pumping = _offers(actuals, spec, calibration, study, assumptions)
    if reservoir_price_proxy:
        offers["price"] = offers.price.astype(float)
        provenance["reservoir_calibration_median_eur_per_mwh"] = _reservoir_bids(offers, history.prices, calibration)
    corridors, references = _zonal_corridors(history, grid, spec, schedules, calibration, study, transfer_case)
    original = history.offers.loc[history.offers.area.ne(country)]
    sites = grid.buses.area.value_counts()
    coverage = history.coverage.loc[history.coverage.country.ne(country)]
    new_rows = [
        dict(country=country, model_market_area=zone, market_status="modelled", delivery_timezone=spec["delivery_timezone"],
             native_load_minutes=15, demand_and_generation_source="ENTSO-E A65/A75 actuals",
             load_observed_intervals=len(study), load_interpolated_intervals=0, load_total_intervals=len(study),
             price_series=zone if zone in history.prices else "", subzone_prices_use_area_proxy=False,
             grid_buses=sites[zone]) for zone in spec["zones"]
    ]
    provenance.update(
        pumping_mwh=pumping, original_demand_mwh=float(history.demand[country].sum() / 4),
        zonal_demand_including_pumping_mwh=(demand.sum() / 4).to_dict(),
        capacity_method="Pre-replay schedule peaks with rating fallback. No Nordic flow-based constraints inferred.",
        remote_endpoints="Aggregate signed schedules for neighbours with national market proxies",
    )
    return replace(
        history, demand=history.demand.drop(columns=country).join(demand),
        demand_imputed=history.demand_imputed.drop(columns=country).join(demand.isna()),
        offers=pd.concat([original, offers], verify_integrity=True),
        available=history.available[original.index].join(available),
        corridors=corridors, reference_exchange=references,
        coverage=pd.concat([coverage, pd.DataFrame(new_rows)], ignore_index=True),
    ), grid, provenance
