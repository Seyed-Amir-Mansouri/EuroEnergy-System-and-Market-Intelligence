"""Historical observations and transparent proxy inputs for the reference run."""

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.british_settlement import demand_series, generation_versions
from euroenergy.grid import MARKET_AREA, corridor_ratings
from euroenergy.sources import COUNTRIES, PRICE_ZONES


OFFER_PRICES = {
    "Wind offshore": -2, "Wind onshore": -2, "Solar": -2, "Hydro Run-of-River": 1,
    "Geothermal": 12, "Nuclear": 18, "Biomass": 55, "Waste": 58,
    "Fossil brown coal / lignite": 75, "Fossil hard coal": 85,
    "Hydro water reservoir": 90, "Fossil gas": 95, "Fossil coal-derived gas": 100,
    "Hydro pumped storage": 115, "Battery": 120, "Fossil oil": 160,
    "Others": 125, "Marine": 5,
}
AS_OBSERVED = {"Wind offshore", "Wind onshore", "Solar", "Hydro Run-of-River", "Marine"}
VARIABLE_RENEWABLES = {"Wind offshore", "Wind onshore", "Solar"}
INFLEXIBLE_FUELS = {"Nuclear", "Waste", "Geothermal"}
GOSGEN_FIRST_FULL_OUTAGE_DAY = pd.Timestamp("2025-05-25T00:00+02:00").tz_convert("UTC")
GOSGEN_RESTART = pd.Timestamp("2026-03-23T12:00Z")
GOSGEN_NOTICE = pd.Timestamp("2026-03-23T16:10+01:00").tz_convert("UTC")
GOSGEN_ASSUMED_RAMP_HOURS = 72.0
SWISS_MARCH_END = pd.Timestamp("2026-03-31T22:00Z")
GOSGEN_NET_MW = 1_010.0
GOSGEN_MARCH_NET_MWH = 173_520.0
QUARTER_HOUR = pd.Timedelta(minutes=15)
SEPARATE_MARKETS = {"AL", "BA", "CH", "GB", "ME", "MD", "MK", "RS", "UA", "XK"}
TRANSFER_CASES = ("symmetric_peak", "directional_peak")
TIME_ZONES = {
    "AL": "Tirane", "AT": "Vienna", "BA": "Sarajevo", "BE": "Brussels",
    "BG": "Sofia", "CH": "Zurich", "CZ": "Prague", "DE": "Berlin", "DK": "Copenhagen",
    "EE": "Tallinn", "ES": "Madrid", "FI": "Helsinki", "FR": "Paris", "GB": "London",
    "GR": "Athens", "HR": "Zagreb", "HU": "Budapest", "IE": "Dublin", "IT": "Rome",
    "LT": "Vilnius", "LU": "Luxembourg", "LV": "Riga", "MD": "Chisinau",
    "ME": "Podgorica", "MK": "Skopje", "NL": "Amsterdam", "NO": "Oslo", "PL": "Warsaw",
    "PT": "Lisbon", "RO": "Bucharest", "RS": "Belgrade", "SE": "Stockholm",
    "SI": "Ljubljana", "SK": "Bratislava", "UA": "Kyiv", "XK": "Belgrade",
}
OUTSIDE_GRID = ("AD", "BY", "CY", "FO", "GI", "IS", "LI", "MC", "MT", "RU", "SM", "TR", "VA")
GB_FUELS = {
    "BIOMASS": "Biomass", "CCGT": "Fossil gas", "OCGT": "Fossil gas",
    "COAL": "Fossil hard coal", "NUCLEAR": "Nuclear", "OIL": "Fossil oil",
    "NPSHYD": "Hydro Run-of-River", "PS": "Hydro pumped storage",
    "SOLAR": "Solar", "WIND": "Wind onshore", "OTHER": "Others",
}
COUNTRY_NAMES = {
    "Albania": "AL", "Austria": "AT", "Belgium": "BE", "Bosnia and Herzegovina": "BA", "Bosnia-Herzegovina": "BA",
    "Bulgaria": "BG", "Croatia": "HR", "Czech Republic": "CZ", "Czechia": "CZ",
    "Denmark": "DK", "Estonia": "EE", "Finland": "FI", "France": "FR",
    "Germany": "DE", "Greece": "GR", "Hungary": "HU", "Ireland": "IE", "Italy": "IT",
    "Kosovo": "XK", "Latvia": "LV", "Lithuania": "LT", "Luxembourg": "LU",
    "Moldova": "MD", "Montenegro": "ME", "Netherlands": "NL", "North Macedonia": "MK",
    "Norway": "NO", "Poland": "PL", "Portugal": "PT", "Romania": "RO",
    "Serbia": "RS", "Slovakia": "SK", "Slovenia": "SI", "Spain": "ES", "Sweden": "SE",
    "Switzerland": "CH", "Ukraine": "UA", "United Kingdom": "GB",
}


@dataclass(frozen=True)
class ReplayInputs:
    demand: pd.DataFrame
    demand_imputed: pd.DataFrame
    offers: pd.DataFrame
    available: pd.DataFrame
    corridors: pd.DataFrame
    reference_exchange: pd.DataFrame
    prices: dict
    coverage: pd.DataFrame
    excluded_price_units: dict = field(default_factory=dict)


@dataclass(frozen=True)
class OfferAssumptions:
    inflexible_price_eur_per_mwh: float | None = None
    renewable_headroom: float = 0.0
    dispatchable_headroom: float = 0.10
    swiss_nuclear_restart: bool = False
    swiss_lagged_inputs: bool = False
    swiss_restart_notice: bool = False


OFFER_CASES = {
    "reference": OfferAssumptions(),
    "inflexible": OfferAssumptions(inflexible_price_eur_per_mwh=-5),
    "renewable_headroom": OfferAssumptions(renewable_headroom=0.15),
    "inflexible_renewable_headroom": OfferAssumptions(inflexible_price_eur_per_mwh=-5, renewable_headroom=0.15),
    "dispatchable_headroom": OfferAssumptions(dispatchable_headroom=0.25),
    "swiss_nuclear_restart": OfferAssumptions(swiss_nuclear_restart=True),
    "swiss_lagged_inputs": OfferAssumptions(swiss_lagged_inputs=True),
    "swiss_lagged_inputs_restart_notice": OfferAssumptions(swiss_lagged_inputs=True, swiss_restart_notice=True),
}


def _offer_segments(values, calibration, study, fuel, price, assumptions):
    if fuel in AS_OBSERVED:
        headroom = assumptions.renewable_headroom if fuel in VARIABLE_RENEWABLES else 0
        capacity = values.reindex(study).fillna(0) * (1 + headroom)
        basis = "realised_production_plus_assumed_headroom" if headroom else "realised_production_proxy"
        yield "", price, capacity, basis
        return

    earlier = values.reindex(calibration)
    peak = earlier.max()
    if pd.isna(peak) or peak <= 0:
        return
    capacity = peak * (1 + assumptions.dispatchable_headroom)
    bid = assumptions.inflexible_price_eur_per_mwh
    inflexible = earlier.quantile(0.10) if bid is not None and fuel in INFLEXIBLE_FUELS else 0
    if inflexible > 0:
        yield "/inflexible", bid, inflexible, "pre_replay_generation_p10"
        yield "", price, capacity - inflexible, "dispatchable_capacity_net_of_inflexible_segment"
    else:
        basis = ("pre_replay_peak_generation_plus_10_percent" if assumptions.dispatchable_headroom == 0.10
                 else "pre_replay_peak_generation_plus_assumed_headroom")
        yield "", price, capacity, basis


def _gosgen_recovery_mw(study):
    """Average a linear recovery over each quarter-hour, using the reported monthly energy."""
    hours = pd.Timedelta(hours=1)
    available_hours = (SWISS_MARCH_END - GOSGEN_RESTART) / hours
    ramp_hours = 2 * (available_hours - GOSGEN_MARCH_NET_MWH / GOSGEN_NET_MW)
    return _linear_gosgen_recovery_mw(study, ramp_hours)


def _linear_gosgen_recovery_mw(study, ramp_hours):
    hours = pd.Timedelta(hours=1)

    def cumulative_mwh(elapsed):
        ramped = np.clip(elapsed, 0, ramp_hours)
        full_power_hours = np.clip(elapsed - ramp_hours, 0, None)
        return GOSGEN_NET_MW * (ramped ** 2 / (2 * ramp_hours) + full_power_hours)

    elapsed = (study - GOSGEN_RESTART) / hours
    step_hours = QUARTER_HOUR / hours
    recovery = (cumulative_mwh(elapsed + step_hours) - cumulative_mwh(elapsed)) / step_hours
    return pd.Series(np.clip(recovery, 0, GOSGEN_NET_MW), index=study)


def _swiss_auction_cutoffs(study):
    timezone = "Europe/Zurich"
    delivery = study.tz_convert(timezone).tz_localize(None).normalize()
    cutoff = delivery - pd.Timedelta(days=1) + pd.Timedelta(hours=11)
    return cutoff.tz_localize(timezone).tz_convert("UTC")


def _swiss_lagged_profile(frame, study, days):
    timezone = "Europe/Zurich"
    source = frame.index.tz_convert(timezone).tz_localize(None)
    unique = ~source.duplicated(keep=False)
    local_study = study.tz_convert(timezone).tz_localize(None)
    profile = frame.loc[unique].set_axis(source[unique]).reindex(local_study - pd.Timedelta(days=days))
    return profile.set_axis(study)


def _read(path):
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def _series_frame(record, payload, timeline):
    seconds = record.get("unix_seconds", [])
    if len(seconds) < 2 or not payload:
        return pd.DataFrame(index=timeline), None
    index = pd.to_datetime(seconds, unit="s", utc=True)
    if not index.is_monotonic_increasing or index.has_duplicates:
        raise ValueError("Source timestamps must be strictly increasing")
    frame = pd.DataFrame(payload, index=index, dtype=float)
    minutes = int(index.to_series().diff().dt.total_seconds().dropna().mode().min() / 60)
    if minutes < 15:
        frame = frame.resample("15min").mean()
    # Hold a coarser native value inside its stated interval only.
    tolerance = pd.Timedelta(minutes=max(minutes, 15), seconds=-1)
    return frame.reindex(timeline, method="pad", tolerance=tolerance), minutes


def _load_prices(folder, timeline, *, excluded_units=None):
    prices = {}
    for path in (folder / "price").glob("*.json"):
        record = _read(path)
        if record.get("price"):
            unit = record.get("unit")
            if not isinstance(unit, str) or "".join(unit.split()) not in {"EUR/MWh", "€/MWh"}:
                if excluded_units is not None:
                    excluded_units[path.stem] = unit
                continue
            frame, native = _series_frame(record, {"price": record["price"]}, timeline)
            prices[path.stem] = frame.price, native, record.get("license_info", "unspecified")
    return prices


def _load_exchanges(folder, timeline, origins):
    exchanges = {}
    # Keep the original country priority even when callers pass an unordered subset.
    for country in sorted(origins, key=COUNTRIES.index):
        record = _read(folder / "cbet" / f"{country}.json")
        payload = {}
        for series in record.get("countries", []):
            neighbour = COUNTRY_NAMES.get(series["name"])
            if neighbour is None:
                continue
            if neighbour in payload or neighbour == country:
                raise ValueError(f"Duplicate or self-reported trading endpoint for {country} and {neighbour}")
            payload[neighbour] = series["data"]
        frame, _ = _series_frame(record, payload, timeline)
        for neighbour in frame:
            origin = MARKET_AREA.get(country, country)
            destination = MARKET_AREA.get(neighbour, neighbour)
            if origin == destination:
                continue
            a, b = sorted((origin, destination))
            # Source trading convention is positive net import into the reporter, in GW.
            value = frame[neighbour] * (-1000 if origin == a else 1000)
            key = f"{a}--{b}"
            exchanges[key] = value if key not in exchanges else exchanges[key].combine_first(value)
    return exchanges


def _gb_history(folder, timeline):
    demand = _read(folder / "gb" / "demand.json").get("result", {}).get("records", [])
    supply = _read(folder / "gb" / "generation.json")
    if not demand or not supply:
        return pd.DataFrame(index=timeline), None
    load = demand_series(demand)
    fuel = generation_versions(supply)
    fuel = fuel.sort_values("publishTime").drop_duplicates(["startTime", "fuelType"], keep="last")
    fuel["fuel"] = fuel.fuelType.map(GB_FUELS)
    power = fuel.loc[fuel.fuel.notna()].pivot_table(
        index="startTime", columns="fuel", values="generation", aggfunc="sum",
    )
    native = pd.concat([load, power], axis=1).sort_index()
    return native.reindex(timeline, method="pad", tolerance=pd.Timedelta(minutes=29)), 30


def _interpolate_load(load, max_gap=12):
    """Interpolate complete interior gaps of at most three hours on the replay clock."""
    missing = load.isna()
    run = missing.ne(missing.shift(fill_value=False)).cumsum()
    size = missing.groupby(run).transform("size")
    candidate = load.interpolate(method="time", limit_area="inside")
    return load.where(~missing | size.gt(max_gap), candidate)


def _transfer_limits(calibration_trade, rating, *, directional=False):
    low, high = calibration_trade.min(), calibration_trade.max()
    if directional and calibration_trade.count() >= 96 and low < 0 < high:
        return -low, high, "directional_pre_replay_trade_peaks"
    if pd.notna(low) and max(-low, high) > 0:
        peak = max(-low, high)
        return peak, peak, "observed_pre_replay_trade_peak"
    fallback = min(rating * 0.30, 2_500)
    return fallback, fallback, "30_percent_of_grid_rating_capped_at_2500_mw"


def load_history(
    folder, grid, timeline, start, offer_assumptions=OFFER_CASES["reference"], *, transfer_case="symmetric_peak",
    danish_inputs=None,
):
    if transfer_case not in TRANSFER_CASES:
        raise ValueError(f"Unknown transfer case: {transfer_case}")
    folder = Path(folder)
    excluded_units = {}
    prices = _load_prices(folder, timeline, excluded_units=excluded_units)
    study = timeline[timeline >= start]
    calibration = timeline[timeline < start]
    if not len(calibration) or not len(study):
        raise ValueError("Both a pre-replay calibration period and a replay period are required")
    recovery = None
    if offer_assumptions.swiss_nuclear_restart:
        if calibration[0] < GOSGEN_FIRST_FULL_OUTAGE_DAY:
            raise ValueError("The Swiss nuclear restart case needs calibration during the Gösgen outage")
        if not study[0] <= GOSGEN_RESTART <= study[-1] < SWISS_MARCH_END:
            raise ValueError("The Swiss nuclear restart case must include 23 March 12:00 UTC and end within March 2026")
        recovery = _gosgen_recovery_mw(study)
    if offer_assumptions.swiss_lagged_inputs:
        swiss_cutoffs = _swiss_auction_cutoffs(study)
        swiss_calibration = calibration[calibration < swiss_cutoffs.min() - pd.Timedelta(hours=1)]
        if not len(swiss_calibration):
            raise ValueError("The Swiss chronological case needs archived generation before the first auction")
        if offer_assumptions.swiss_restart_notice:
            if not GOSGEN_FIRST_FULL_OUTAGE_DAY <= swiss_calibration[0] < swiss_cutoffs.min() < GOSGEN_RESTART:
                raise ValueError("The Swiss restart notice case needs calibration during the Gösgen outage")
            if not study[0] <= GOSGEN_RESTART <= study[-1] < SWISS_MARCH_END:
                raise ValueError("The Swiss restart notice case must cover the March 2026 restart")
            recovery = _linear_gosgen_recovery_mw(study, GOSGEN_ASSUMED_RAMP_HOURS).where(swiss_cutoffs >= GOSGEN_NOTICE, 0)

    demand = {}
    demand_imputed = {}
    available = {}
    offers = []
    coverage = []
    included = []
    grid_counts = grid.buses.country.value_counts()
    for country in COUNTRIES:
        area = MARKET_AREA.get(country, country)
        record = _read(folder / "public_power" / f"{country}.json")
        series = {
            entry["name"]: entry["data"] for entry in record.get("production_types", [])
            if entry["name"] == "Load" or entry["name"] in OFFER_PRICES
        }
        frame, native = _series_frame(record, series, timeline)
        input_source = "Fraunhofer ISE Energy-Charts"
        if country == "DK" and danish_inputs is not None:
            frame, evidence = danish_inputs
            native, input_source = evidence["native_minutes"], evidence["source"]
        if country == "GB" and frame.empty:
            frame, native = _gb_history(folder, timeline)
            input_source = "NESO demand and Elexon FUELHH generation"
        load = frame.get("Load", pd.Series(np.nan, index=timeline))
        observed_load = load.reindex(study)
        replay_load = _interpolate_load(load).reindex(study)
        imputed_load = observed_load.isna() & replay_load.notna()
        lagged = country == "CH" and offer_assumptions.swiss_lagged_inputs
        offer_calibration = swiss_calibration if lagged else calibration
        if lagged:
            lagged_fuels = sorted(AS_OBSERVED & set(frame.columns))
            if "Load" not in frame:
                raise ValueError("The Swiss chronological case needs archived Swiss load")
            profiles = _swiss_lagged_profile(frame[["Load", *lagged_fuels]], study, days=7)
            if profiles.isna().any().any():
                raise ValueError("The Swiss chronological case needs complete prior-week load and generation profiles")
            replay_load = profiles.Load
            imputed_load = pd.Series(False, index=study)
        complete_load = replay_load.notna().all() and replay_load.ge(0).all()
        active = complete_load and grid_counts.get(country, 0) > 0
        actual_zones = ("DE-LU",) if country == "LU" else PRICE_ZONES.get(country, (country,))
        coverage.append({
            "country": country, "model_market_area": area,
            "market_status": "modelled" if active else "grid_only",
            "delivery_timezone": f"Europe/{TIME_ZONES[country]}",
            "native_load_minutes": native,
            "demand_and_generation_source": input_source if native else "",
            **({"load_basis": "same_local_slot_previous_week"} if lagged else {}),
            "load_observed_intervals": int(observed_load.count()),
            "load_interpolated_intervals": int(imputed_load.sum()),
            "load_total_intervals": len(study),
            "price_series": "|".join(zone for zone in actual_zones if zone in prices),
            "subzone_prices_use_area_proxy": len(actual_zones) > 1,
            "grid_buses": int(grid_counts.get(country, 0)),
        })
        if not active:
            continue
        included.append(country)
        demand[area] = demand.get(area, 0) + replay_load
        demand_imputed[area] = demand_imputed.get(area, False) | imputed_load
        for fuel, price in OFFER_PRICES.items():
            if fuel not in frame:
                continue
            values = frame[fuel].clip(lower=0)
            if lagged and fuel in AS_OBSERVED:
                values = profiles[fuel].clip(lower=0)
            for suffix, bid, capacity, basis in _offer_segments(values, offer_calibration, study, fuel, price, offer_assumptions):
                if lagged:
                    basis = "previous_week_production_profile" if fuel in AS_OBSERVED else "pre_first_auction_peak_plus_10_percent"
                if recovery is not None and country == "CH" and fuel == "Nuclear" and not suffix:
                    capacity = capacity + recovery
                    basis = "pre_auction_peak_plus_gosgen_notice_recovery" if lagged else "pre_replay_peak_plus_gosgen_recovery"
                identifier = f"{country}/{fuel}{suffix}"
                offers.append({"offer": identifier, "area": area, "fuel": fuel,
                               "country": country, "price": bid, "capacity_basis": basis})
                available[identifier] = capacity

    if not demand or not offers:
        raise ValueError("Historical inputs contain no complete market area with supply observations")
    if offer_assumptions.swiss_lagged_inputs and "CH" not in demand:
        raise ValueError("The Swiss chronological case needs Swiss market coverage")
    if recovery is not None and "CH/Nuclear" not in available:
        raise ValueError("The Swiss nuclear restart case needs archived Swiss nuclear production before the restart")
    observed_trade = _load_exchanges(folder, timeline, included)
    corridors = []
    references = {}
    for (a, b), rating in corridor_ratings(grid).items():
        if a not in demand or b not in demand:
            continue
        key = f"{a}--{b}"
        reference = observed_trade.get(key, pd.Series(np.nan, index=timeline))
        fixed = a in SEPARATE_MARKETS or b in SEPARATE_MARKETS
        reverse, forward, basis = _transfer_limits(
            reference.reindex(calibration), rating, directional=transfer_case == "directional_peak" and not fixed,
        )
        corridors.append({
            "border": key, "origin": a, "destination": b,
            "limit_mw": max(reverse, forward), "fixed_trade": fixed,
            "capacity_basis": basis, "reverse_limit_mw": reverse, "forward_limit_mw": forward,
        })
        references[key] = reference.reindex(study)
    corridor_frame = pd.DataFrame(
        corridors, columns=["border", "origin", "destination", "limit_mw",
                            "fixed_trade", "capacity_basis", "reverse_limit_mw", "forward_limit_mw"],
    ).set_index("border")
    coverage += [
        {"country": country, "market_status": "outside_source_grid", "grid_buses": 0, "price_series": ""}
        for country in OUTSIDE_GRID
    ]
    return ReplayInputs(
        pd.DataFrame(demand, index=study), pd.DataFrame(demand_imputed, index=study),
        pd.DataFrame(offers).set_index("offer"),
        pd.DataFrame(available, index=study), corridor_frame,
        pd.DataFrame(references, index=study), prices, pd.DataFrame(coverage), excluded_units,
    )
