"""Private regression case for two illustrative Spanish solar connections."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.routing_inventory import verified
from euroenergy.site_comparison import Battery, INPUTS, OBSERVED, run_site_comparison
from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.register_validation import design
from scripts.validation_controls import development_window
from scripts.verify_foundation import require


SITE_HASH = "338e11b988ca23a2a7b14c6445563ff0197889f4ba95743d9d35ea08c52d963b"


def close(a, b, tol, field):
    require(np.allclose(a, b, atol=tol, rtol=0), f"Unreconciled {field}")


def reconcile(rows, profile, prices, battery, summary, limits):
    """Independently replay energy and interval charges from exported operating decisions."""
    tol, cents = limits["power_or_energy"], limits["eur"]
    require(rows.index.equals(prices.index) and rows.index.equals(profile.index), "Wrong site delivery keys")
    close(rows[INPUTS], profile[INPUTS], tol, "input profiles")
    close(rows[OBSERVED], prices, 1e-8, "common prices")
    solar, charge = rows.solar_export_mw, rows.solar_charge_mw
    imported, discharge, state = rows.grid_import_mw, rows.battery_discharge_mw, rows.end_soc_mwh
    exported = solar + discharge
    require(all((field >= -tol).all() for field in
                (solar, charge, imported, discharge, rows.unused_solar_mw, state)), "Negative dispatch")
    close(solar+charge+rows.unused_solar_mw, profile.available_solar_mw, tol, "solar allocation")
    close(rows.export_mw, exported, tol, "exports")
    require((exported <= profile.export_limit_mw+tol).all() and (imported <= profile.import_limit_mw+tol).all()
            and not ((exported > tol) & (imported > tol)).any(), "Invalid grid exchange")
    power = battery.power_mw if summary["design"] == "solar_plus_battery" else 0
    require((imported+charge <= power+tol).all() and (discharge <= power+tol).all()
            and (state <= battery.energy_mwh+tol).all() and abs(state.iloc[-1]) <= tol
            and not ((imported+charge > tol) & (discharge > tol)).any(), "Invalid battery operation")
    close(state, ((imported+charge)*battery.charge_efficiency-discharge/battery.discharge_efficiency).cumsum()/4,
          tol, "stored energy")
    sales, purchases = prices*exported/4, prices*imported/4
    fees = (exported*profile.export_tariff_eur_per_mwh + imported*profile.import_tariff_eur_per_mwh)/4
    wear = discharge*battery.discharge_cost_eur_per_mwh/4
    margin = sales-purchases-fees-wear
    for name, value in dict(market_sales_eur=sales, market_purchases_eur=purchases,
                            grid_tariff_eur=fees, battery_discharge_cost_eur=wear,
                            operating_margin_eur=margin).items():
        close(rows[name], value, cents, name)
        close(summary[name], value.sum(), cents, name)
    close(summary["grid_export_mwh"], exported.sum()/4, tol, "delivered energy")
    require(solar.sum() > tol, "Undefined capture price")
    close(summary["direct_solar_capture_price_eur_per_mwh"], (prices*solar).sum()/solar.sum(), tol,
          "solar capture price")


def run(output, base=Path("outputs/data-foundation")):
    p = verified(Path("data/validation/site-v1.json"), SITE_HASH)
    start, end = development_window(p["start_utc"], p["end_exclusive_utc"], design())
    timeline = pd.date_range(start, end, inclusive="left", freq="15min")
    source = base/p["price_source"]
    require(_sha256(source) == p["price_source_sha256"], "Unexpected site price archive")
    rows = pd.read_csv(source, parse_dates=["utc_start"])
    zonal = rows[rows.observed_zone.eq(p["zone"])].set_index("utc_start", verify_integrity=True).sort_index()
    require(zonal.index.equals(timeline) and len(zonal) == p["quarters"] and zonal.native_minutes.eq(15).all()
            and zonal.geography_match.eq("same_area").all() and zonal.source_license.notna().all(),
            "Missing or ineligible settlement prices")
    output.mkdir(parents=True, exist_ok=False)
    battery = Battery(**p["battery"])
    local, prior = {}, Path(p["existing_site_study"])
    for case, meta in p["cases"].items():
        file, old = prior/meta["file"], prior/case/"site_comparison.json"
        require(_sha256(file) == meta["sha256"] and _sha256(old) == meta["prior_summary_sha256"],
                "Changed prior site inputs or results")
        previous = json.loads(old.read_bytes())
        profiles = pd.read_csv(file, parse_dates=["utc_start"])
        result = run_site_comparison(source.parent, file, output/case, p["zone"], p["start_utc"],
                                     p["end_exclusive_utc"], battery)
        intervals = pd.read_csv(output/case/"site_dispatch.csv", parse_dates=["utc_start"])
        require(len(intervals) == 4*len(timeline) and len(profiles) == 2*len(timeline), "Unexpected site rows")
        margins = {}
        for site, settings in p["sites"].items():
            profile = profiles[profiles.site.eq(site)].set_index("utc_start", verify_integrity=True).sort_index()
            export = meta["site_b_export_mw"] if site == "Site B" else settings["export_mw"]
            require(profile.available_solar_mw.max() == settings["solar_peak_mw"]
                    and profile.export_limit_mw.eq(export).all() and profile.import_limit_mw.eq(settings["import_mw"]).all()
                    and profile.import_tariff_eur_per_mwh.eq(settings["import_eur_per_mwh"]).all()
                    and profile.export_tariff_eur_per_mwh.eq(settings["export_eur_per_mwh"]).all(),
                    "Site assumptions differ")
            margins[site] = {}
            for mode in p["designs"]:
                selected = intervals[intervals.site.eq(site) & intervals.design.eq(mode)].set_index(
                    "utc_start", verify_integrity=True).sort_index()
                def match(table):
                    row, = [v for v in table["results"] if (v["site"], v["design"]) == (site, mode)]
                    return row
                summary = match(result)
                reconcile(selected, profile, zonal[OBSERVED], battery, summary, p["reconciliation"])
                margin = summary["operating_margin_eur"]
                close(margin, match(previous)["operating_margin_eur"], p["reconciliation"]["eur"],
                      "prior site margin")
                margins[site][mode] = margin
            margins[site]["incremental_weekly_margin_eur"] = (
                margins[site]["solar_plus_battery"]-margins[site]["solar"])
        local[case] = dict(margins_eur=margins, no_build_eur=0, intervals_checked=len(intervals),
                           dispatch_sha256=_sha256(output/case/"site_dispatch.csv"))
    report = dict(schema_version=1, site_design_sha256=SITE_HASH, zone=p["zone"], scope=p["scope"],
                  terms=p["terms"], cases=local, investment_qualified=False, recommendation=None)
    write(output/"site-check.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Fresh private output folder")
    args = parser.parse_args()
    print("Verified illustrative cases", list(run(args.output)["cases"]))
