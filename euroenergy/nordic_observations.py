"""Native eSett, Energinet and Svenska kraftnät observations for the two Nordic control periods."""

import json
from urllib.parse import urlencode

import pandas as pd

from euroenergy import settlement, svk_meter
from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.entsoe_evidence import STEP, _utc, _values_digest
from euroenergy.nordic_plan import NORDIC_SHA256
from euroenergy.settlement_replay import _danish_frame, _danish_production
from euroenergy.source_contract import digest, source
from euroenergy.sources import _sha256


DANISH = "ProductionConsumptionSettlement"
ENDPOINT = "https://api.energidataservice.dk/dataset/" + DANISH


def _native(window, clock, field, areas, series_id, values, *, minutes, factor, receipt, raw, retrieved,
            provider, dataset, terms, usage="validation_only", **details):
    expected = clock[::minutes // 15]
    if not values.index.equals(expected) or not values.columns.is_unique or not len(values.columns):
        raise ValueError(f"Different native observation grid or components for {series_id}")
    return source(
        field, dataset, usage, areas, raw, terms, window=window, plan_sha256=NORDIC_SHA256,
        provider=provider, series_id=series_id, eic=[BIDDING_ZONE_EIC[a] for a in areas],
        native_unit="MW" if field == "svk_physical_flow" else "MWh", native_minutes=minutes,
        native_intervals=len(expected), multiplier_to_mw=factor, components=list(values),
        normalized_mw_sha256=_values_digest(values), receipt_sha256=receipt,
        delivery_start_utc=clock[0].isoformat(), delivery_end_exclusive_utc=(clock[-1]+STEP).isoformat(),
        availability_basis="retrospective_capture", available_at_utc=None, retrieved_utc=_utc(retrieved).isoformat(),
        **details,
    )


def settlements(base, geo, window, full):
    rows, loads = [], {}
    for country in ("SE", "DK"):
        folder = base / country.lower()
        values, evidence = settlement.read_settlement(geo / (country + ".json"), folder, full)
        path = folder / "source-receipt.json"
        report = json.loads(path.read_bytes())
        if (set(report["files"]) != {name for name, _, _ in settlement._query(evidence["registry"])}
                or _sha256(path) != evidence["source_receipt_sha256"] or evidence.get("inferred_production")):
            raise ValueError("Unexpected requests or inferred production in frozen settlement volumes")
        loads[country] = pd.DataFrame({z: block.load for z, block in values.items()})
        for zone, block in values.items():
            for product in settlement.PRODUCTS:
                name = product + "-" + zone
                info = report["files"][name]
                load = product == "EXP15"
                frame = block[["load"]] if load else block.drop(columns="load")
                rows.append(_native(
                    window, full, "esett_load" if load else "esett_generation", [zone], name, frame,
                    minutes=15, factor=-4 if load else 4, receipt=evidence["source_receipt_sha256"],
                    raw=info["sha256"], retrieved=info["retrieved_utc"], provider=settlement.API,
                    dataset=info["endpoint"], terms=report["terms"], registry_sha256=evidence["registry_sha256"],
                    mba=evidence["settlement_area_codes"][product][zone],
                    options_sha256=report["files"][product + "-areas"]["sha256"],
                    unreported_components=evidence["unreported_components"][name],
                    usage="historical_reconstruction" if load or country == "SE" else "validation_only",
                ))
    return rows, loads


def swedish_flows(folder, window, meters):
    path = folder / "source-receipt.json"
    receipt = json.loads(path.read_bytes())
    files, clock = receipt["files"], meters.index
    if (set(files) != {part[0].strftime("%Y%m%dT%H%MZ.json") for part, _ in svk_meter._batches(clock)}
            or receipt["revision_history_verified"] is not False):
        raise ValueError("Unexpected Swedish meter batches or revision claim")
    hashes = {k: v["sha256"] for k, v in files.items()}
    stamps = [_utc(v["retrieved_utc"]) for v in files.values()]
    if min(stamps) < clock[-1] + STEP:
        raise ValueError("Incomplete retrospective Swedish capture")
    return [_native(
        window, clock, "svk_physical_flow", link.split("--"), link, meters[[link]], minutes=15, factor=1,
        receipt=_sha256(path), raw=digest(hashes), retrieved=max(stamps), provider=svk_meter.SOURCE,
        dataset=svk_meter.RESOURCE, terms=receipt["license"], batch_sha256=hashes,
    ) for link in meters if link.startswith("SE")]


def danish(folder, window, full, belt):
    production, hashes = _danish_production(folder, full)
    rows, totals = [], []
    for part, clock in (("calibration", full[:672]), ("week", full[672:])):
        frame, checks = _danish_frame(folder, [part])
        name = f"{DANISH}-{part}-limit500"
        path = folder / (name + ".receipt.json")
        receipt = json.loads(path.read_bytes())
        params = {"start": clock[0].strftime("%Y-%m-%dT%H:%M"),
                  "end": (clock[-1]+STEP).strftime("%Y-%m-%dT%H:%M"), "timezone": "UTC", "limit": 500}
        if receipt["url"] != ENDPOINT + "?" + urlencode(params) or checks[name] != hashes[name]:
            raise ValueError("Wrong Danish request, UTC boundaries or response")
        provenance = dict(minutes=60, receipt=_sha256(path), raw=hashes[name], retrieved=receipt["retrieved_utc"],
                          provider=ENDPOINT, dataset=DANISH, terms="review_provider_terms", part=part)
        gross = frame.pivot(index="utc", columns="PriceArea", values="GrossConsumptionMWh")
        if gross.lt(0.).any().any():
            raise ValueError("Unexpected negative gross consumption")
        totals.append(gross)
        for area, terminal, factor in (("DK1", "west_mw", -1), ("DK2", "east_mw", 1)):
            rows.append(_native(window, clock, "energinet_generation", [area], area,
                                production[area].loc[clock[::4]], factor=1,
                                usage="historical_reconstruction", **provenance))
            rows.append(_native(window, clock, "energinet_gross_consumption", [area], area,
                                gross[[area]], factor=1, **provenance))
            if part == "week":
                rows.append(_native(window, clock, "energinet_end_flow", ["DK1", "DK2"], area,
                                    belt[[terminal]], factor=factor, **provenance))
    return rows, pd.concat(totals, verify_integrity=True)
