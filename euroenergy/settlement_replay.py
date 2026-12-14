"""Allocate national offers to Nordic market areas using historical settlement volumes."""

from dataclasses import replace
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
import pandas as pd

from euroenergy.grid import corridor_ratings
from euroenergy.history import _transfer_limits
from euroenergy.settlement import read_settlement
from euroenergy.sources import PRICE_ZONES
from euroenergy.zonal_inputs import STEP
from euroenergy.zonal_replay import _assign_grid, _reservoir_bids


SVK_TRANSFER_REFERENCE = {
    "source": "https://www.svk.se/49d467/siteassets/om-oss/rapporter/2024/uppdrag-att-satta-mal-for-okning-av-overforingskapacitet-delrapportering-1.pdf#page=14",
    "sha256": "e39ff795a7e056cc77b9668ed405692b70de1d6661d67501e80fb9f01de51b2e",
    "basis": "Table 2, Max NTC 2024. Historical sensitivity only.",
    "forward_reverse_mw": {"SE1--SE2": [3300, 3300], "SE2--SE3": [7300, 7300], "SE3--SE4": [6200, 2800]},
}


def _danish_frame(folder, parts):
    frames, hashes = [], {}
    for part in parts:
        name = f"ProductionConsumptionSettlement-{part}-limit500"
        receipt = json.loads((Path(folder) / (name + ".receipt.json")).read_bytes())
        raw = (Path(folder) / (name + ".json")).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        url = urlsplit(receipt["url"])
        if (receipt["status"] != 200 or url.scheme != "https" or url.hostname != "api.energidataservice.dk"
                or url.path != "/dataset/ProductionConsumptionSettlement" or receipt["sha256"] != digest):
            raise ValueError("Unverified Energinet settlement data")
        payload = json.loads(raw)
        if (payload["dataset"] != "ProductionConsumptionSettlement" or payload["total"] != len(payload["records"])
                or receipt["records"] != payload["total"]):
            raise ValueError("Incomplete Danish production data")
        hashes[name] = digest
        frames.append(pd.DataFrame(payload["records"]))
    frame = pd.concat(frames, ignore_index=True)
    frame["utc"] = pd.to_datetime(frame.HourUTC, utc=True)
    if not frame.utc.dt.tz_convert("Europe/Copenhagen").dt.tz_localize(None).equals(pd.to_datetime(frame.HourDK)):
        raise ValueError("Mismatch between UTC and Danish local settlement times")
    if set(frame.PriceArea) != {"DK1", "DK2"}:
        raise ValueError("Expected both Danish areas")
    return frame, hashes


def great_belt_observations(folder, timeline):
    """Keep both end measurements at their native hourly cadence, positive west to east."""
    frame, hashes = _danish_frame(folder, ["week"])
    hourly = frame.pivot(index="utc", columns="PriceArea", values="ExchangeGreatBelt_MWh")
    if (not hourly.index.equals(timeline.floor("h").unique()) or len(timeline) != 4 * len(hourly)
            or not np.isfinite(hourly.to_numpy()).all()):
        raise ValueError("Great Belt comparison requires complete native hours on both sides")
    return hourly.rename(columns={"DK1": "west_mw", "DK2": "east_mw"}).assign(west_mw=-hourly.DK1), hashes


def _danish_production(folder, timeline):
    if not folder:
        raise ValueError("Danish allocation requires hourly Energinet production by technology")
    groups = {
        "wind": ["OnshoreWindLt50kW_MWh", "OnshoreWindGe50kW_MWh"],
        "windOffshore": ["OffshoreWindLt100MW_MWh", "OffshoreWindGe100MW_MWh"],
        "solar": ["SolarPowerLt10kW_MWh", "SolarPowerGe10Lt40kW_MWh", "SolarPowerGe40kW_MWh"],
        "thermal": ["CentralPowerMWh", "LocalPowerMWh", "CommercialPowerMWh"],
    }
    frame, hashes = _danish_frame(folder, ["calibration", "week"])
    data = {}
    for zone, block in frame.groupby("PriceArea"):
        block = block.set_index("utc", verify_integrity=True).sort_index()
        fields = block[sum(groups.values(), [])]
        if (not block.index.equals(timeline.floor("h").unique())
                or not np.isfinite(fields.to_numpy()).all() or fields.lt(0).any().any()):
            raise ValueError(f"Invalid Danish production series for {zone}")
        hourly = pd.DataFrame({name: fields[cols].sum(axis=1) for name, cols in groups.items()})
        data[zone] = hourly.reindex(timeline.floor("h")).set_axis(timeline)
    return data, hashes


def _fractions(values, study, varying):
    calibration = values.loc[values.index < study[0]].sum()
    if (calibration.sum() <= 0 or not np.isfinite(values.to_numpy()).all() or values.lt(0).any().any()
            or not len(study)):
        raise ValueError("Need nonnegative zonal production and a positive calibration total")
    static = calibration / calibration.sum()
    if varying:
        observed = values.loc[study]
        return observed.div(observed.sum(axis=1).replace(0, np.nan), axis=0).fillna(static)
    return pd.DataFrame([static.to_dict()] * len(study), index=study)


def _allocate_offers(history, country, production):
    zones = list(production)
    study = history.demand.index
    national = history.offers.loc[history.offers.area.eq(country)]
    rows, capacity, allocation = [], {}, {}
    for name, offer in national.iterrows():
        if offer.fuel == "Wind onshore":
            fields = ["wind", "windOffshore"] if country == "SE" else ["wind"]
        elif offer.fuel == "Wind offshore":
            fields = ["windOffshore"]
        elif offer.fuel == "Solar":
            fields = ["solar"]
        elif offer.fuel == "Nuclear":
            fields = ["nuclear"]
        elif offer.fuel == "Hydro water reservoir":
            fields = ["hydro"]
        elif offer.fuel == "Others":
            fields = ["other", "thermal"]
        elif offer.fuel in {"Fossil gas", "Fossil hard coal", "Fossil oil", "Waste", "Biomass"}:
            fields = ["thermal"]
        else:
            raise ValueError(f"No historical production allocation for {name}")
        values = pd.DataFrame({z: frame.reindex(columns=fields, fill_value=0).sum(axis=1)
                               for z, frame in production.items()})
        varying = offer.fuel in {"Wind onshore", "Wind offshore", "Solar"}
        fractions = _fractions(values, study, varying)
        allocated = fractions.mul(history.available[name], axis=0)
        if not np.allclose(allocated.sum(axis=1), history.available[name], rtol=0, atol=1e-6):
            raise ValueError(f"Allocation changed the available power for {name}")
        allocation[name] = {"categories": fields, "method": "delivery_share" if varying else "calibration_energy_share"}
        for zone in zones:
            key = zone + "/" + name.split("/", 1)[1]
            rows.append({**offer.to_dict(), "offer": key, "area": zone})
            capacity[key] = allocated[zone]
    if not rows:
        raise ValueError(f"No national offers available for {country}")
    return pd.DataFrame(rows).set_index("offer", verify_integrity=True), pd.DataFrame(capacity), allocation


def _regional_borders(history, grid, spec, schedules, transfer_case, *, swedish_transfer=False):
    country, zones = spec["country"], spec["zones"]
    aliases = {z: c for c, areas in PRICE_ZONES.items() if c in history.demand and c != country for z in areas}
    ratings = {pair: v for pair, v in corridor_ratings(grid).items() if set(pair).intersection(zones)}
    declared = {tuple(sorted((a, aliases.get(b, b)))) for a, b in spec["borders"] + spec["fixed_external"]}
    if set(ratings) != declared:
        raise ValueError(f"Unmatched settlement corridors {sorted(set(ratings) ^ declared)}")
    rows, references, limits = [], {}, {}
    study = history.demand.index
    old = history.corridors
    unchanged = old.loc[old.origin.ne(country) & old.destination.ne(country)]
    for (a, b), rating in sorted(ratings.items()):
        key = f"{a}--{b}"
        remote = b if a in zones else a
        sibling = [pair for pair in ratings if remote in pair] if remote not in zones else []
        original = "--".join(sorted((country, remote)))
        # Retain exact paired A09 schedules from an already processed neighbour.
        if (a, b) in schedules or (b, a) in schedules:
            signed = schedules[a, b] if (a, b) in schedules else -schedules[b, a]
            reverse, forward, basis = _transfer_limits(signed.loc[signed.index < study[0]], rating,
                                                       directional=transfer_case == "directional_peak")
            fixed = False
            references[key] = signed.loc[study]
            limits[key] = "neighbour_A09_" + basis
        elif sibling and original in old.index:
            row = old.loc[original]
            fixed = bool(row.fixed_trade)
            if fixed and len(sibling) != 1:
                raise ValueError(f"Ambiguous fixed trade for {original}")
            aligned = (a in zones) == (row.origin == country)
            scale = rating / sum(ratings[p] for p in sibling)
            reverse, forward = row.reverse_limit_mw * scale, row.forward_limit_mw * scale
            if not aligned:
                reverse, forward = forward, reverse
            if len(sibling) == 1:
                references[key] = history.reference_exchange[original] * (1 if aligned else -1)
                limits[key] = "inherited_" + row.capacity_basis
            else:
                references[key] = pd.Series(np.nan, index=study)
                limits[key] = "aggregate_limit_split_by_nominal_rating"
        else:
            if remote not in zones:
                raise ValueError(f"No aggregate border for {key}")
            reverse, forward, limits[key] = _transfer_limits(pd.Series(dtype=float), rating)
            if swedish_transfer:
                forward, reverse = SVK_TRANSFER_REFERENCE["forward_reverse_mw"][key]
                limits[key] = "historical_svk_max_ntc_2024_sensitivity"
            fixed = False
            references[key] = pd.Series(np.nan, index=study)
        rows.append(dict(border=key, origin=a, destination=b, limit_mw=max(reverse, forward), fixed_trade=fixed,
                         capacity_basis=limits[key], reverse_limit_mw=reverse, forward_limit_mw=forward))
    corridors = pd.concat([unchanged, pd.DataFrame(rows).set_index("border")], verify_integrity=True)
    reference = history.reference_exchange[unchanged.index].join(pd.DataFrame(references, index=study))
    return corridors, reference, limits

def allocate_market(history, grid, grid_dir, registry, archive, crosswalk, timeline, transfer_case, *,
                    settlement_demand=False, danish_folder=None, schedules=None, swedish_transfer=False,
                    swedish_hydro=False):
    volumes, provenance = read_settlement(registry, archive, timeline)
    spec = provenance["registry"]
    country, zones = spec["country"], spec["zones"]
    study = history.demand.index
    if country not in ("SE", "DK") or country not in history.demand or study[0] <= timeline[0]:
        raise ValueError("Settlement allocation requires an unsplit Swedish or Danish market and prior calibration")
    grid, provenance["grid"] = _assign_grid(grid, grid_dir, crosswalk, spec, study[0], study[-1] + STEP)
    production = volumes
    if country == "DK":
        production, provenance["energinet_sha256"] = _danish_production(danish_folder, timeline)
    offers, available, provenance["offer_allocation"] = _allocate_offers(history, country, production)
    if country == "SE" and swedish_hydro:
        offers["price"] = offers.price.astype(float)
        provenance["reservoir_calibration_median_eur_per_mwh"] = _reservoir_bids(
            offers, history.prices, timeline[timeline < study[0]],
        )
    if country == "SE" and swedish_transfer:
        provenance["transfer_proxy"] = SVK_TRANSFER_REFERENCE
    measured = pd.DataFrame({z: v.load.loc[study] for z, v in volumes.items()})
    if measured.sum(axis=1).le(0).any():
        raise ValueError("Cannot allocate zero national settlement demand")
    demand = measured if settlement_demand else measured.div(measured.sum(axis=1), axis=0).mul(
        history.demand[country], axis=0)
    if not settlement_demand and not np.allclose(demand.sum(axis=1), history.demand[country], rtol=0, atol=1e-6):
        raise ValueError("Allocation changed national demand")
    imputed = pd.DataFrame({z: False if settlement_demand else history.demand_imputed[country] for z in zones},
                           index=study)
    corridors, references, provenance["capacity_methods"] = _regional_borders(
        history, grid, spec, schedules or {}, transfer_case, swedish_transfer=country == "SE" and swedish_transfer,
    )
    sites = grid.buses.area.value_counts()
    label = "eSett EXP15" if settlement_demand else "Energy-Charts allocated by eSett EXP15 shares"
    label += " / Energy-Charts offers allocated by " + ("eSett EXP16" if country == "SE" else "Energinet hourly shares")
    if country == "DK" and not settlement_demand:
        from euroenergy.danish_replay import LABEL

        national = history.coverage.loc[history.coverage.country.eq(country)].iloc[0]
        if national.demand_and_generation_source == LABEL:
            label = national.demand_and_generation_source + " / eSett EXP15 demand shares and Energinet production shares"
            provenance["national_load_native_minutes"] = int(national.native_load_minutes)
    coverage = history.coverage.loc[history.coverage.country.ne(country)]
    new_rows = [
        dict(country=country, model_market_area=z, market_status="modelled", delivery_timezone=spec["delivery_timezone"],
             native_load_minutes=15, demand_and_generation_source=label, load_basis="settlement" if settlement_demand
             else "reconstructed_from_settlement_shares", load_total_intervals=len(study),
             load_observed_intervals=len(study) if settlement_demand else 0,
             load_interpolated_intervals=int(imputed[z].sum()), price_series=z if z in history.prices else "",
             subzone_prices_use_area_proxy=False, grid_buses=sites[z]) for z in zones
    ]
    provenance.update(
        settlement_demand=settlement_demand, national_demand_mwh=float(history.demand[country].sum() / 4),
        observed_settlement_demand_mwh=(measured.sum() / 4).to_dict(),
        replay_demand_mwh=(demand.sum() / 4).to_dict(),
        assignment_by_bus=grid.buses.loc[grid.buses.country.eq(country), "area"].to_dict(),
    )
    other = history.offers.loc[history.offers.area.ne(country)]
    return replace(
        history, demand=history.demand.drop(columns=country).join(demand),
        demand_imputed=history.demand_imputed.drop(columns=country).join(imputed),
        offers=pd.concat([other, offers], verify_integrity=True),
        available=history.available[other.index].join(available),
        corridors=corridors, reference_exchange=references,
        coverage=pd.concat([coverage, pd.DataFrame(new_rows)], ignore_index=True),
    ), grid, provenance
