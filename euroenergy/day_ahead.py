"""Clear the day-ahead market with market inputs available at a fixed cutoff."""

import hashlib
import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from euroenergy.clearing import Market
from euroenergy.flow_based import FlowBasedDomain
from euroenergy.replay import _quarter_hour
from euroenergy.sources import _sha256


DELIVERY = "utc_start"
AVAILABLE = "available_at_utc"
AVAILABILITY_BASIS = "availability_basis"
PROVENANCE = ["source_ref", "published_at_utc", "revision_id", "native_minutes"]
UNIT_CAP = "unit_capacity_mw"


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


def _snapshot(contents, filename, entity, ids, fields, timeline, cutoff, *, entity_areas=None):
    required_columns = [DELIVERY, AVAILABLE, entity, *fields]
    if entity_areas is not None:
        required_columns.append("area")
    headers = pd.read_csv(BytesIO(contents), nrows=0).columns
    with_provenance = any(name in headers for name in PROVENANCE)
    if with_provenance and not set(PROVENANCE).issubset(headers):
        raise ValueError(f"{filename} requires all four provenance columns together")
    columns = [*required_columns, *PROVENANCE] if with_provenance else required_columns
    if with_provenance and AVAILABILITY_BASIS in headers:
        columns.append(AVAILABILITY_BASIS)
    rows = pd.read_csv(
        BytesIO(contents), usecols=columns,
        dtype={name: "string" for name in [DELIVERY, AVAILABLE, entity, *PROVENANCE[:3]] if name in columns},
    )
    rows[DELIVERY] = _utc(rows[DELIVERY], f"{filename} {DELIVERY}")
    rows[AVAILABLE] = _utc(rows[AVAILABLE], f"{filename} {AVAILABLE}")
    if with_provenance:
        published = rows.published_at_utc.notna()
        capture = rows.get(AVAILABILITY_BASIS, pd.Series("", index=rows.index)).eq("documented_snapshot")
        if not (published | capture.fillna(False)).all():
            raise ValueError(f"{filename} needs a publication time or documented snapshot availability")
        rows["published_at_utc"] = _utc(
            rows.loc[published, "published_at_utc"], f"{filename} published_at_utc",
        ).reindex(rows.index)
        rows["native_minutes"] = pd.to_numeric(rows.native_minutes)
        if (rows.published_at_utc.gt(rows[AVAILABLE]).any() or rows[["source_ref", "revision_id"]].isna().any().any()
                or not np.isfinite(rows.native_minutes).all() or rows.native_minutes.le(0).any()):
            raise ValueError(f"{filename} has invalid source, publication, revision, or resolution metadata")
    rows = rows.loc[rows[DELIVERY].isin(timeline) & rows[AVAILABLE].le(cutoff)]
    if entity_areas is not None:
        rows = rows.loc[rows[entity].isin(ids)]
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
    if entity_areas is not None:
        expected_areas = rows.index.get_level_values(entity).map(entity_areas)
        if not rows.area.eq(expected_areas).fillna(False).all():
            raise ValueError(f"{filename} contains a unit in the wrong bidding zone")
    rows[fields] = rows[fields].apply(pd.to_numeric)
    if not np.isfinite(rows[fields].to_numpy(dtype=float)).all():
        raise ValueError(f"{filename} has non-finite values in the selected forecast inputs")
    return rows


def _forecast_curves(source, timeline, cutoff, areas, offers, corridors):
    demand = _snapshot(source["demand.csv"], "demand.csv", "area", areas, ["demand_mw"], timeline, cutoff)
    supply = _snapshot(source["offers.csv"], "offers.csv", "offer", offers.index,
                       ["available_mw", "offer_eur_per_mwh"], timeline, cutoff)
    transfers = _snapshot(source["corridors.csv"], "corridors.csv", "border", corridors.index,
                          ["lower_mw", "upper_mw"], timeline, cutoff)
    if demand.demand_mw.lt(0).any() or supply.available_mw.lt(0).any():
        raise ValueError("Demand and offer availability must be nonnegative")
    if transfers.lower_mw.gt(transfers.upper_mw).any():
        raise ValueError("Corridor lower bounds must not exceed their upper bounds")
    unit_caps = None
    if "unit_availability.csv" in source:
        name = "unit_availability.csv"
        contents = source[name]
        units = pd.read_csv(BytesIO(contents), usecols=["offer"], dtype="string").offer
        ids = offers.index.intersection(units)
        if ids.empty:
            raise ValueError(f"{name} contains no generation units matching declared offer IDs")
        unit_caps = _snapshot(contents, name, "offer", ids, [UNIT_CAP], timeline, cutoff, entity_areas=offers.area)
        if unit_caps[UNIT_CAP].lt(0).any():
            raise ValueError("Unit capacity limits must be nonnegative")
        baseline = supply.loc[unit_caps.index, "available_mw"]
        unit_caps["offered_mw"] = baseline
        unit_caps["effective_available_mw"] = np.minimum(baseline, unit_caps[UNIT_CAP])
        supply.loc[unit_caps.index, "available_mw"] = unit_caps.effective_available_mw
    return demand, supply, transfers, unit_caps


def run_day_ahead_forecast(inputs, output, first, end, as_of, auction_close, *, flow_based=None, unit_availability=None):
    first, end = map(_quarter_hour, (first, end))
    cutoff = _utc(pd.Series([as_of], dtype="string"), "Forecast cutoff").iat[0]
    gate = _utc(pd.Series([auction_close], dtype="string"), "Auction close").iat[0]
    if not cutoff < gate < first < end:
        raise ValueError("Expected a forecast cutoff before the auction close, followed by delivery")
    timeline = pd.date_range(first, end, freq="15min", inclusive="left", name=DELIVERY)
    names = ("market.json", "demand.csv", "offers.csv", "corridors.csv")
    source = {name: (Path(inputs) / name).read_bytes() for name in names}
    if unit_availability is not None:
        source["unit_availability.csv"] = Path(unit_availability).read_bytes()
    areas, offers, corridors, structure_time = _market_structure(source["market.json"], cutoff)
    demand, supply, transfers, unit_caps = _forecast_curves(source, timeline, cutoff, areas, offers, corridors)

    market = Market(areas, offers.assign(price=0.0), corridors)
    domain = None
    if flow_based is not None:
        source["flow_based.csv"] = Path(flow_based).read_bytes()
        domain = FlowBasedDomain.from_vintages(source["flow_based.csv"], timeline, market.flow_based_areas, cutoff)
    prices, dispatch, exchanges, constraints = [], [], [], []
    for period in timeline:
        load, generation = demand.loc[period], supply.loc[period]
        trade = transfers.loc[period] if len(corridors) else transfers.droplevel(DELIVERY)
        try:
            result = market.clear(
                load.demand_mw, generation.available_mw, trade.lower_mw, trade.upper_mw,
                offer_prices=generation.offer_eur_per_mwh, flow_based=domain.at(period) if domain else None,
            )
        except ValueError as error:
            raise ValueError(f"{period.isoformat()}: {error}") from error
        prices.append(result.areas.rename(columns={"simulated_price_eur_per_mwh": "forecast_price_eur_per_mwh"})
                      .join(load.drop(columns="demand_mw")).assign(utc_start=period).reset_index())
        dispatch.append(offers.join(generation).join(result.dispatch).assign(utc_start=period).reset_index())
        exchanges.append(corridors.join(trade).join(result.exchanges).assign(utc_start=period).reset_index())
        if result.flow_based is not None:
            constraints.append(result.flow_based.assign(utc_start=period, available_at_utc=domain.available_at[period]).reset_index())

    prices = pd.concat(prices, ignore_index=True)
    diagnostic = prices[["unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw"]].gt(1e-5).any(axis=1)
    prices["diagnostic_interval"] = diagnostic.groupby(prices[DELIVERY]).transform("any")
    prices = prices.assign(as_of_utc=cutoff, auction_close_utc=gate)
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
        "market_offer_areas": offers.area.to_dict(),
        "corridors": len(corridors),
        "diagnostic_intervals": int(prices.loc[prices.diagnostic_interval, DELIVERY].nunique()),
        "versioned_input_tables": [name for name, table in (
            ("demand.csv", demand), ("offers.csv", supply), ("corridors.csv", transfers),
        ) if "source_ref" in table],
        "source_sha256": {name: hashlib.sha256(contents).hexdigest() for name, contents in source.items()},
    }

    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    tables = {
        "day_ahead_prices.csv": prices,
        "day_ahead_dispatch.csv": pd.concat(dispatch, ignore_index=True),
        "day_ahead_exchanges.csv": pd.concat(exchanges, ignore_index=True),
    }
    if constraints:
        tables["day_ahead_flow_based.csv"] = pd.concat(constraints, ignore_index=True)
    if unit_caps is not None:
        cap_columns = [DELIVERY, "offer", "area", AVAILABLE, UNIT_CAP, "offered_mw", "effective_available_mw"]
        tables["day_ahead_unit_availability.csv"] = unit_caps.reset_index()[
            [*cap_columns, *[name for name in PROVENANCE if name in unit_caps]]
        ]
        summary["unit_availability"] = {
            "units": int(unit_caps.index.get_level_values("offer").nunique()),
            "constrained_offer_intervals": int(unit_caps.offered_mw.gt(unit_caps.effective_available_mw).sum()),
        }
        if "source_ref" in unit_caps:
            summary["versioned_input_tables"].append("unit_availability.csv")
    for name, table in tables.items():
        table.to_csv(output / name, index=False)
    summary["output_sha256"] = {name: hashlib.sha256((output / name).read_bytes()).hexdigest() for name in tables}
    (output / "day_ahead_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def _read_auction_calendar(raw):
    calendar = pd.read_csv(BytesIO(raw), dtype="string")
    required = ["start_utc", "end_utc", "as_of_utc", "auction_close_utc", "inputs"]
    if not set(required).issubset(calendar) or calendar[required].isna().any().any() or calendar.empty:
        raise ValueError(f"Forecast calendar requires rows with {', '.join(required)}")
    for column in required[:-1]:
        calendar[column] = _utc(calendar[column], f"Calendar {column}")
    return calendar.sort_values("start_utc", ignore_index=True)


def run_forecast_archive(calendar_path, output):
    """Run declared auctions and retain their prices, dispatch, and selected inputs."""
    calendar_path = Path(calendar_path)
    raw = calendar_path.read_bytes()
    calendar = _read_auction_calendar(raw)
    root = calendar_path.parent
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    tables = {
        "day_ahead_prices.csv": "forecasts.csv", "day_ahead_dispatch.csv": "forecast_dispatch.csv",
        "day_ahead_exchanges.csv": "forecast_exchanges.csv", "day_ahead_flow_based.csv": "forecast_flow_based.csv",
        "day_ahead_unit_availability.csv": "forecast_unit_availability.csv",
    }
    identifiers = {name: "string" for name in (DELIVERY, "area", "offer", "border", "constraint", *PROVENANCE[:3])}
    seen, daily, written = set(), [], set()
    with TemporaryDirectory(prefix="forecast-", dir=output.parent) as work:
        work = Path(work)
        for i, record in calendar.iterrows():
            flow_path = record.get("flow_based_domain")
            unit_path = record.get("unit_availability")
            with TemporaryDirectory(prefix=f"auction-{i}-", dir=work) as bucket:
                bucket = Path(bucket)
                auction = run_day_ahead_forecast(
                    root / record["inputs"], bucket, record.start_utc, record.end_utc,
                    record.as_of_utc, record.auction_close_utc,
                    flow_based=root / flow_path if pd.notna(flow_path) else None,
                    unit_availability=root / unit_path if pd.notna(unit_path) else None,
                )
                daily.append(auction)
                for source, target in tables.items():
                    path = bucket / source
                    if not path.is_file():
                        continue
                    rows = pd.read_csv(path, dtype=identifiers)
                    if target == "forecasts.csv":
                        keys = set(rows[[DELIVERY, "area"]].itertuples(index=False, name=None))
                        if len(keys) != len(rows) or seen & keys:
                            raise ValueError("Forecast calendar must produce one forecast per area and delivery interval")
                        seen.update(keys)
                    if source != "day_ahead_flow_based.csv":
                        columns = [name for name in rows if name not in PROVENANCE]
                        rows = rows.reindex(columns=[*columns, *PROVENANCE])
                    rows.assign(as_of_utc=auction["as_of_utc"], auction_close_utc=auction["auction_close_utc"]).to_csv(
                        work / target, index=False, mode="a", header=target not in written,
                    )
                    written.add(target)
        result = {
            "study": "pre_auction_forecast_archive", "forecasts": len(daily),
            "calendar_sha256": hashlib.sha256(raw).hexdigest(),
            "output_sha256": {name: _sha256(work / name) for name in sorted(written)},
            "area_intervals": len(seen), "daily": daily, "exports": sorted(written),
        }
        name = "forecast_archive.json"
        (work / name).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        output.mkdir(parents=True, exist_ok=True)
        for path in (*sorted(written), name):
            (work / path).replace(output / path)
    return result
