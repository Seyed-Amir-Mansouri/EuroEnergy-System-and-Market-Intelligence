"""Clear the day-ahead market with market inputs available at a fixed cutoff."""

import hashlib
import json
from io import BytesIO
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.clearing import Market
from euroenergy.replay import _quarter_hour


DELIVERY = "utc_start"
AVAILABLE = "available_at_utc"


def _utc(values, label):
    if not values.str.endswith(("Z", "+00:00"), na=False).all():
        raise ValueError(f"{label} requires explicit UTC timestamps")
    return pd.to_datetime(values, format="ISO8601", utc=True)


def _market_structure(contents, cutoff):
    metadata = json.loads(contents)
    if not isinstance(metadata, dict):
        raise ValueError("market.json must be an object")
    stamp = _utc(pd.Series([metadata.get(AVAILABLE)], dtype="string"), f"market.json {AVAILABLE}").iat[0]
    if stamp > cutoff:
        raise ValueError("Market structure was unavailable at the forecast cutoff")
    areas, offers, corridors = (metadata.get(key) for key in ("areas", "offers", "corridors"))
    if not isinstance(areas, list) or not isinstance(offers, dict) or not isinstance(corridors, dict):
        raise ValueError("market.json needs an areas list and offers and corridors objects")
    ids = [*areas, *offers, *corridors]
    if (not all(isinstance(item, str) and item.strip() == item and item for item in ids)
            or not areas or not offers or len(set(areas)) != len(areas)):
        raise ValueError("Use unique, nonempty market area IDs and at least one named offer")
    if any(not isinstance(area, str) or area not in areas for area in offers.values()):
        raise ValueError("Every offer must reference a declared area")
    if any(not isinstance(route, list) or len(route) != 2 or route[0] == route[1]
           or any(area not in areas for area in route) for route in corridors.values()):
        raise ValueError("Every corridor must link two distinct declared areas")
    offers = pd.Series(offers, name="area").rename_axis("offer").to_frame()
    corridors = pd.DataFrame.from_dict(corridors, orient="index", columns=["origin", "destination"]).rename_axis("border")
    return areas, offers, corridors, stamp


def _snapshot(contents, filename, entity, ids, fields, timeline, cutoff):
    rows = pd.read_csv(
        BytesIO(contents), usecols=[DELIVERY, AVAILABLE, entity, *fields],
        dtype={DELIVERY: "string", AVAILABLE: "string", entity: "string"},
    )
    rows[DELIVERY] = _utc(rows[DELIVERY], f"{filename} {DELIVERY}")
    rows[AVAILABLE] = _utc(rows[AVAILABLE], f"{filename} {AVAILABLE}")
    rows = rows.loc[rows[DELIVERY].isin(timeline) & rows[AVAILABLE].le(cutoff)]
    if not rows[entity].isin(ids).all():
        raise ValueError(f"{filename} contains an undeclared {entity} at the forecast cutoff")
    keys = [DELIVERY, entity]
    latest = rows.groupby(keys)[AVAILABLE].transform("max")
    rows = rows.loc[rows[AVAILABLE].eq(latest)]
    if rows.duplicated(keys).any():
        raise ValueError(f"{filename} has tied latest vintages at the forecast cutoff")
    required = pd.MultiIndex.from_product([timeline, ids], names=keys)
    rows = rows.set_index(keys).reindex(required)
    missing = rows[AVAILABLE].isna()
    if missing.any():
        sample = ", ".join(f"{period.isoformat()} {name}" for period, name in rows.index[missing][:3])
        raise ValueError(f"{filename} lacks {missing.sum()} pre-cutoff inputs, including {sample}")
    rows[fields] = rows[fields].apply(pd.to_numeric)
    if not np.isfinite(rows[fields].to_numpy(dtype=float)).all():
        raise ValueError(f"{filename} has non-finite values in the selected forecast inputs")
    return rows


def run_day_ahead_forecast(inputs, output, first, end, as_of, auction_close):
    first, end = map(_quarter_hour, (first, end))
    cutoff = _utc(pd.Series([as_of], dtype="string"), "Forecast cutoff").iat[0]
    gate = _utc(pd.Series([auction_close], dtype="string"), "Auction close").iat[0]
    if not cutoff < gate < first < end:
        raise ValueError("Expected a forecast cutoff before the auction close, followed by delivery")
    timeline = pd.date_range(first, end, freq="15min", inclusive="left", name=DELIVERY)
    names = ("market.json", "demand.csv", "offers.csv", "corridors.csv")
    source = {name: (Path(inputs) / name).read_bytes() for name in names}
    areas, offers, corridors, structure_time = _market_structure(source["market.json"], cutoff)

    demand = _snapshot(source["demand.csv"], "demand.csv", "area", areas, ["demand_mw"], timeline, cutoff)
    supply = _snapshot(source["offers.csv"], "offers.csv", "offer", offers.index,
                       ["available_mw", "offer_eur_per_mwh"], timeline, cutoff)
    transfers = _snapshot(source["corridors.csv"], "corridors.csv", "border", corridors.index,
                          ["lower_mw", "upper_mw"], timeline, cutoff)
    if demand.demand_mw.lt(0).any() or supply.available_mw.lt(0).any():
        raise ValueError("Demand and offer availability must be nonnegative")
    if transfers.lower_mw.gt(transfers.upper_mw).any():
        raise ValueError("Corridor lower bounds must not exceed their upper bounds")

    market = Market(areas, offers.assign(price=0.0), corridors)
    prices, dispatch, exchanges = [], [], []
    for period in timeline:
        load, generation = demand.loc[period], supply.loc[period]
        trade = transfers.loc[period] if len(corridors) else transfers.droplevel(DELIVERY)
        try:
            result = market.clear(load.demand_mw, generation.available_mw, trade.lower_mw, trade.upper_mw,
                                  offer_prices=generation.offer_eur_per_mwh)
        except ValueError as error:
            raise ValueError(f"{period.isoformat()}: {error}") from error
        prices.append(result.areas.rename(columns={"simulated_price_eur_per_mwh": "forecast_price_eur_per_mwh"})
                      .join(load[[AVAILABLE]]).assign(utc_start=period).reset_index())
        dispatch.append(offers.join(generation).join(result.dispatch).assign(utc_start=period).reset_index())
        exchanges.append(corridors.join(trade).join(result.exchanges).assign(utc_start=period).reset_index())

    prices = pd.concat(prices, ignore_index=True)
    diagnostic = prices[["unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw"]].gt(1e-5).any(axis=1)
    prices["diagnostic_interval"] = diagnostic.groupby(prices[DELIVERY]).transform("any")
    summary = {
        "study": "day_ahead_forecast",
        "as_of_utc": cutoff.isoformat(),
        "auction_close_utc": gate.isoformat(),
        "market_structure_available_at_utc": structure_time.isoformat(),
        "start": first.isoformat(),
        "end_exclusive": end.isoformat(),
        "intervals": len(timeline),
        "market_areas": areas,
        "offers": len(offers),
        "corridors": len(corridors),
        "diagnostic_intervals": int(prices.loc[prices.diagnostic_interval, DELIVERY].nunique()),
        "source_sha256": {name: hashlib.sha256(contents).hexdigest() for name, contents in source.items()},
    }

    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    prices.to_csv(output / "day_ahead_prices.csv", index=False)
    pd.concat(dispatch, ignore_index=True).to_csv(output / "day_ahead_dispatch.csv", index=False)
    pd.concat(exchanges, ignore_index=True).to_csv(output / "day_ahead_exchanges.csv", index=False)
    (output / "day_ahead_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
