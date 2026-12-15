"""Reconcile published generation, trades and native-hour physical exchanges in the frozen July replay."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.french_independent import joint, save
from euroenergy.french_meters import meters
from euroenergy.french_solvers import REFERENCE, WINDOW
from euroenergy.french_window_data import read_rte
from euroenergy.french_windows import BORDERS, FINGERPRINT, ROOT, period, windows
from euroenergy.history import OFFER_PRICES
from euroenergy.sources import _sha256


CASES = ("national-eur", "sweden-italy", "joint")
PARTNERS = {"BE": "Belgium", "CH": "Switzerland", "DE-LU": "Germany", "ES": "Spain",
            "GB": "United Kingdom", "IT-NORD": "Italy"}
CHARGING = ["Hydro pumped storage consumption", "Battery Consumption"]


def _equal(left, right, tol=1e-5):
    if np.shape(left) != np.shape(right) or not np.allclose(left, right, atol=tol, rtol=0):
        raise ValueError("Unreconciled French market balance")


def _archive(data, path, expected, clock):
    if _sha256(path) != expected:
        raise ValueError("Changed base market archive")
    description = json.loads(path.read_bytes())
    french = {r["source_id"]: r for r in description["sources"] if r["geography"] == "FR"}
    result = {}
    for kind, field, unit in (("public_power", "production_types", "MW"), ("cbet", "countries", "GW")):
        name = f"{kind}/FR.json"
        entry = french[name]
        file = data / name
        if (_sha256(file) != entry["sha256"] or entry["status"] != "available" or entry["unit"] != unit
                or entry["native_minutes"] != 15 or entry["missing_native_starts"] or entry["series_with_null_values"]):
            raise ValueError("Unverified French archive, units or missing quarters")
        raw = json.loads(file.read_bytes())
        labels = [r["name"] for r in raw[field]]
        utc = pd.to_datetime(raw["unix_seconds"], unit="s", utc=True)
        if (len(labels) != len(set(labels)) or labels != entry["series"] or not utc.is_unique
                or not utc.is_monotonic_increasing or not utc[(utc >= clock[0]) & (utc <= clock[-1])].equals(clock)):
            raise ValueError("Invalid French series or delivery clock")
        values = pd.DataFrame({r["name"]: r["data"] for r in raw[field]}, index=utc).loc[clock].astype(float)
        if not np.isfinite(values.values).all():
            raise ValueError("Missing or invalid reported values")
        result[kind] = values
    return result["public_power"], result["cbet"] * 1000., french


def common_hours(series, hours):
    """Preserve native hours and average four equal-duration quarters. Reject gaps and partial hours."""
    if (hours.empty or str(hours.tz) != "UTC" or hours[0] != hours[0].floor("h")
            or not hours.equals(pd.date_range(hours[0], periods=len(hours), freq="h"))
            or not np.isfinite(series.values).all()):
        raise ValueError("Expected complete UTC hours")
    if series.index.equals(hours):
        return series.copy()
    quarters = pd.date_range(hours[0], periods=4 * len(hours), freq="15min")
    if not series.index.equals(quarters):
        raise ValueError("Only complete hours or groups of four quarters can be compared")
    return series.groupby(quarters.floor("h")).mean()


def _case(folder, files, area_names, clock, fuel, trade, load, previous_peak):
    def read(name):
        path = folder / name
        if files[name] != _sha256(path):
            raise ValueError("Changed frozen market dispatch")
        return pd.read_csv(path, parse_dates=["utc_start"])

    mix = read("generation_dispatch.csv")
    french = mix.loc[mix.area.eq("FR")]
    if (not french.country.eq("FR").all() or set(french.fuel) != set(fuel)
            or french.duplicated(["fuel", "utc_start"]).any()
            or not np.isfinite(french[["available_mw", "generation_mw"]].values).all()
            or french.generation_mw.min() < -1e-6 or (french.generation_mw - french.available_mw).max() > 1e-6):
        raise ValueError("Incompatible French fuel coverage")
    simulated = french.pivot(index="utc_start", columns="fuel", values="generation_mw").sort_index()
    if not simulated.index.equals(clock) or simulated.isna().any().any():
        raise ValueError("Incomplete French generation clock")
    nuclear = french.loc[french.fuel.eq("Nuclear")]
    if not nuclear.capacity_basis.eq("pre_replay_peak_generation_plus_10_percent").all():
        raise ValueError("Unexpected reference nuclear offers")
    _equal(nuclear.available_mw, np.full(len(clock), 1.1 * previous_peak))
    zonal = read("zonal_clearing.csv")
    demand = zonal.loc[zonal.area.eq("FR")].set_index("utc_start", verify_integrity=True).sort_index()
    if not demand.index.equals(clock):
        raise ValueError("Missing clearing timestamps")
    _equal(demand[["unserved_mw", "unmodelled_generation_mw", "unmodelled_absorption_mw"]], np.zeros((len(clock), 3)))
    _equal(demand.demand_mw, load)
    borders = read("border_exchanges.csv")
    selected = borders.loc[borders.origin.eq("FR") | borders.destination.eq("FR")].copy()
    outward = selected.origin.eq("FR")
    selected["partner"] = selected.destination.where(outward, selected.origin)
    if set(selected.partner) != set(area_names):
        raise ValueError("Inconsistent French counterparties")
    selected["partner"] = selected.partner.map(area_names)
    if not selected.fixed_trade.eq(selected.partner.isin(["CH", "GB"])).all():
        raise ValueError("Changed commercial boundary treatment")
    result = {}
    for col in ("simulated_exchange_mw", "observed_exchange_mw"):
        selected["out"] = selected[col].where(outward, -selected[col])
        frame = selected.pivot(index="utc_start", columns="partner", values="out").sort_index()[list(BORDERS)]
        if not frame.index.equals(clock) or not np.isfinite(frame.values).all():
            raise ValueError("Missing trade observations")
        result[col] = frame
    _equal(result["observed_exchange_mw"], trade)
    simulated_trade = result["simulated_exchange_mw"]
    _equal(simulated_trade[["GB", "CH"]], trade[["GB", "CH"]])
    _equal(simulated_trade.sum(axis=1), simulated.sum(axis=1) - demand.demand_mw)
    return simulated, simulated_trade


def stats(series):
    return {"mean_mw": float(series.mean()), "mae_mw": float(series.abs().mean()),
            "max_abs_mw": float(series.abs().max())}


def _summarize(simulated, simulated_trade, fuel, contributions, metered, hours):
    delta = simulated - fuel
    net = common_hours(simulated_trade, hours).sum(axis=1)
    difference = net - metered.sum(axis=1)
    parts = {"nuclear": common_hours(delta.Nuclear, hours),
             "other_generation": common_hours(delta.drop(columns="Nuclear").sum(axis=1), hours),
             **contributions}
    _equal(sum(parts.values()), difference)
    return {
        "mean_export_mw": float(net.mean()), "net_position_minus_meter": stats(difference),
        "positive_export_bias_hours": int(difference.gt(0.).sum()),
        "generation_minus_reported_mw": {k: stats(delta[k]) for k in delta},
        "nuclear_quarters_above_reported": int(delta.Nuclear.gt(1e-5).sum()),
        "mean_hourly_components_mw": {key: float(item.mean()) for key, item in parts.items()},
        "daily_net_export_bias_mw": difference.groupby(hours.strftime("%Y-%m-%d")).mean().to_dict(),
        "max_hourly_accounting_difference_mw": float((sum(parts.values()) - difference).abs().max()),
        "six_border_mae_floor_at_fixed_net_mw": float(difference.abs().mean() / len(BORDERS)),
    }


def run(root, data, rte, archive, retry, output):
    if output.exists():
        raise FileExistsError(output)
    plan = windows()[WINDOW]
    clock = pd.date_range(*period(WINDOW, "meter"), freq="15min", inclusive="left")
    hours = clock[::4]
    folder, files = joint(root, WINDOW)
    all_files = json.loads((folder.parent / "comparison.json").read_bytes())["results"]
    if set(all_files) != set(CASES):
        raise ValueError("Different market comparison")
    calibration = pd.date_range(*period(WINDOW, "calibration"), freq="15min", inclusive="left")
    market = data / "market" / f"{calibration[0]:%Y-%m-%dT%H%MZ}_{pd.Timestamp(plan['end_exclusive']):%Y-%m-%dT%H%MZ}"
    power, trades, evidence = _archive(market, folder / "base_sources.json", files["base_sources.json"],
                                       calibration.append(clock))
    previous = float(power.loc[calibration, "Nuclear"].max())
    power, trades = power.loc[clock], trades.loc[clock]
    fuel = power[sorted(set(power) & set(OFFER_PRICES))].copy()
    if fuel.min().min() < 0 or power[CHARGING].max().max() > 0 or power.Load.min() <= 0:
        raise ValueError("Unexpected sign of generation, charging or demand")
    trade = -trades[list(PARTNERS.values())].rename(columns={v: k for k, v in PARTNERS.items()})
    commercial = trade.sum(axis=1)
    sources = json.loads(REFERENCE.read_bytes())
    regional, _, region_info = read_rte(rte, WINDOW, "evaluation")
    flows, _, proof = meters(WINDOW, archive, retry, include_native_hours=True)
    if (region_info != sources["regional"]["windows"][WINDOW]["evaluation"] or set(flows) != set(BORDERS)
            or proof != {k: v for k, v in sources["meter"]["windows"][WINDOW].items() if k != "comparison"}):
        raise ValueError("Changed metered or RTE evidence")
    metered = pd.DataFrame({k: common_hours(flows[k], hours) for k in BORDERS})
    ref_nuclear = regional.nucleaire.groupby(level=0).sum()
    charging = -power[CHARGING].sum(axis=1)
    residual = fuel.sum(axis=1) - power.Load - charging - commercial
    contributions = {
        "reported_storage_consumption": common_hours(charging, hours),
        "remaining_generation_load_trade_residual": common_hours(residual, hours),
        "reported_trade_minus_meter": common_hours(commercial, hours) - metered.sum(axis=1),
    }
    report = {
        "schema_version": 1, "forecast_eligible": False, "purpose": "retrospective_net_position_diagnostic",
        "plan_sha256": FINGERPRINT, "comparison_sha256": plan["comparison_sha256"],
        "start": plan["start"], "end_exclusive": plan["end_exclusive"], "quarters": len(clock),
        "common_hours": len(hours), "borders": list(BORDERS),
        "energy_charts": evidence, "rte_source_sha256": region_info["source_sha256"],
        "a11_receipts_sha256": [proof["receipt_sha256"], proof["retry_sha256"]],
        "prior_nuclear_peak_mw": previous, "nuclear_offer_mw": previous * 1.1,
        "reported_nuclear_mw": float(power.Nuclear.mean()), "regional_nuclear_mw": float(ref_nuclear.mean()),
        "energy_charts_minus_regional_nuclear": stats(power.Nuclear.groupby(clock.floor("30min")).mean() - ref_nuclear),
        "reported_exports_mw": float(commercial.mean()), "measured_exports_mw": float(metered.sum(axis=1).mean()),
        "reported_exports_minus_meter": stats(contributions["reported_trade_minus_meter"]),
        "sum_of_partner_imports_minus_reported_total": stats(-commercial - trades["sum"]),
        "power_trade_field_minus_reported_total": stats(power["Cross border electricity trading"] - trades["sum"]),
        "cases": {},
    }
    for case in CASES:
        files_for_case = all_files[case]["sha256"]
        if files_for_case["base_sources.json"] != files["base_sources.json"]:
            raise ValueError("Alternative market inputs differ")
        aliases = {("IT" if case == "national-eur" else "IT-North") if b == "IT-NORD" else b: b for b in BORDERS}
        dispatch, scheduled = _case(folder.parent / case, files_for_case, aliases, clock, fuel, trade, power.Load, previous)
        report["cases"][case] = _summarize(dispatch, scheduled, fuel, contributions, metered, hours)
    save(output, report)
    print("Verified", len(hours), "hours across", len(BORDERS), "borders and", len(CASES), "market configurations")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--data", type=Path, default=Path("data"))
    for key in ("rte", "archive", "retry", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    run(**vars(parser.parse_args()))
