"""Command-line entry point for data acquisition and replay."""

import argparse
from datetime import datetime, timezone
import json
from zipfile import BadZipFile

from euroenergy.day_ahead import run_day_ahead_forecast, run_forecast_archive
from euroenergy.elia_replay import run_elia_grid_replay
from euroenergy.entsoe_import import import_entsoe_exports
from euroenergy.entsoe_price_snapshots import import_price_snapshots
from euroenergy.entsoe_schedule import EIC, run_swiss_dayahead_audit
from euroenergy.entsoe_units import run_unit_availability
from euroenergy.eraa_bridge import ANCHORS, import_eraa_anchor
from euroenergy.example import example
from euroenergy.flow_based_audit import run_flow_based_audit
from euroenergy.forecast_benchmark import run_forecast_benchmark
from euroenergy.forecast_development import run_de_lu_development
from euroenergy.forecast_preflight import run_forecast_preflight
from euroenergy.gfs_archive import archive_gfs_weather
from euroenergy.german_plant_sites import run_german_plant_site_audit
from euroenergy.jao_import import import_jao_final
from euroenergy.grid_scope_audit import (
    compare_swiss_ac_ratings,
    compare_swiss_grid_allocations,
    compare_swiss_grid_anchors,
    compare_swiss_grid_scopes,
)
from euroenergy.grid_zones import run_grid_zone_crosswalk
from euroenergy.history import OFFER_CASES, TRANSFER_CASES
from euroenergy.hvdc_metered import compare_hvdc_metered
from euroenergy.hvdc_replay import run_hvdc_grid_replay
from euroenergy.montenegro_schedule import run_montenegro_schedule_audit
from euroenergy.price_drivers import run_price_driver_study
from euroenergy.regional_grid import run_swiss_grid_replay
from euroenergy.replay import run_replay
from euroenergy.rte_assets import run_rte_asset_audit
from euroenergy.scarcity import run_scarcity_audit
from euroenergy.scenario_adequacy import screen_scenario_adequacy
from euroenergy.scenario_audit import audit_scenario_archive
from euroenergy.scenario_checkpoint import recover_scenario_checkpoint
from euroenergy.scenario_compare import compare_scenarios
from euroenergy.scenario_grid import run_forecast_grid_check, run_scenario_grid_check, seed_scenario_from_replay
from euroenergy.scenario_run import export_scenario_archive, run_chronological_scenario
from euroenergy.scorecard import run_scorecard
from euroenergy.site_comparison import Battery, run_site_comparison
from euroenergy.smard_prices import import_smard_prices
from euroenergy.sources import acquire
from euroenergy.swiss_balance import run_swiss_balance_audit, run_swiss_input_sensitivity
from euroenergy.swiss_price import acquire_swiss_price_data, run_swiss_price_forecast
from euroenergy.swiss_schedule import run_swiss_schedule_audit
from euroenergy.transfer_audit import run_transfer_audit
from euroenergy.the_gas import archive_the_gas_prices, import_the_gas_prices
from euroenergy.tyndp_costs import audit_tyndp_commodities
from euroenergy.tyndp_hydrogen import build_tyndp_hydrogen_scenario
from euroenergy.tyndp_prosumer import build_tyndp_prosumer_scenario
from euroenergy.tyndp_hourly import import_tyndp_hourly
from euroenergy.tyndp_kpi import compare_tyndp_kpis
from euroenergy.tyndp_reference import YEARS, import_tyndp_reference, import_tyndp_weather
from euroenergy.tyndp_scenario import build_tyndp_scenario
from euroenergy.tyndp_supply import import_tyndp_supply
from euroenergy.zonal_inputs import acquire_zonal_archive
from euroenergy.zonal_comparison import compare_settlement_replays, compare_zonal_replays
from euroenergy.zonal_flow import run_zonal_flow
from euroenergy.replay_coverage import replay_coverage
from euroenergy.settlement import acquire_settlement
from euroenergy.svk_meter import acquire_svk_meters


SOURCE_START = "2026-03-16T00:00Z"
SOURCE_END = "2026-03-30T00:00Z"
REPLAY_START = "2026-03-23T00:00Z"


def _outage_month(value):
    month = datetime.strptime(value, "%Y-%m").replace(tzinfo=timezone.utc)
    if month.strftime("%Y-%m") != value:
        raise argparse.ArgumentTypeError("Use YYYY-MM for the outage archive")
    return month


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    download = commands.add_parser("download", help="Fetch grid and market inputs")
    settlements = commands.add_parser("settlement-archive", help="Retrieve Nordic eSett settlement volumes")
    settlements.add_argument("--registry", required=True)
    settlements.add_argument("--output", required=True)
    svk = commands.add_parser("svk-meters", help="Collect Swedish internal border meters for validation")
    svk.add_argument("--start", required=True)
    svk.add_argument("--end", required=True)
    svk.add_argument("--output", required=True)
    zone_data = commands.add_parser("zonal-archive", help="Acquire historical load, generation and zonal schedules")
    zone_data.add_argument("--registry", required=True, help="Dated market geography JSON")
    zone_data.add_argument("--output", required=True, help="New directory for official XML and receipt")
    zone_data.add_argument("--meter-pair", nargs=2, metavar=("ORIGIN", "DESTINATION"),
                           help="Acquire only validation meter and schedule directions for a domestic border")
    zone_data.add_argument("--meter-start", help="First UTC quarter of the separate validation archive")
    terna_data = commands.add_parser("terna-archive", help="Download or check historical Terna workbooks")
    terna_data.add_argument("--folder", default="data/raw/terna")
    terna_study = terna_data.add_mutually_exclusive_group()
    terna_study.add_argument("--independent", action="store_true", help="Archive June, July and November 2026")
    terna_study.add_argument("--nordic", action="store_true", help="Archive August and October 2026")
    italian_check = commands.add_parser("italian-compare", help="Compare paired Italian replays with Terna")
    italian_check.add_argument("--root", default="data")
    italian_check.add_argument("--baseline", required=True)
    italian_check.add_argument("--candidates", required=True, nargs="+")
    italian_check.add_argument("--registry", default="data/italy-market-march-2026.json")
    italian_check.add_argument("--crosswalk", required=True)
    italian_check.add_argument("--bus-country-assignments")
    italian_check.add_argument("--scheduled-hvdc", action="store_true")
    italian_check.add_argument("--output", required=True)
    zone_check = commands.add_parser("zonal-compare", help="Score national and multi-zone historical runs together")
    zone_check.add_argument("--baseline", required=True, help="National replay results directory")
    zone_check.add_argument("--candidate", required=True, help="Multi-zone replay results directory")
    zone_check.add_argument("--registry", required=True, help="Dated market geography JSON")
    zone_check.add_argument("--archive", required=True, help="Historical inputs from zonal-archive or settlement-archive")
    zone_check.add_argument("--settlement", action="store_true", help="Compare eSett allocations against the control")
    zone_check.add_argument("--output", required=True, help="New comparison JSON path")
    norway = commands.add_parser("norway-spatial", help="Prepare Norwegian demand and hydro site weights for March")
    norway.add_argument("--root", default="data")
    norway.add_argument("--zone-registry", default="data/norway-market-march-2026.json")
    norway.add_argument("--zone-crosswalk", required=True)
    norway.add_argument("--bus-country-assignments", required=True)
    norway.add_argument("--radius-km", type=float, default=5.0)
    norway.add_argument("--output", required=True)
    zone_flow = commands.add_parser("zonal-flow", help="Verify a regional DC model against a metered domestic cut")
    zone_flow.add_argument("--replay-dir", required=True)
    zone_flow.add_argument("--grid-dir", default="data/grid")
    zone_flow.add_argument("--zone-registry", required=True)
    zone_flow.add_argument("--zone-crosswalk", required=True)
    zone_flow.add_argument("--observations", required=True, help="ENTSO-E XML or Svenska kraftnät validation archive")
    zone_flow.add_argument("--origin", required=True)
    zone_flow.add_argument("--destination", required=True)
    zone_flow.add_argument("--bus-country-assignments")
    zone_flow.add_argument("--norway-spatial", help="Site weights prepared by norway-spatial")
    zone_flow.add_argument("--spatial-demand", choices=("all", "nonindustrial"), help="Use Elhub site proxies")
    zone_flow.add_argument("--spatial-hydro", action="store_true", help="Use NVE capacity shares")
    zone_flow.add_argument("--preserve-net-exchange", action="store_true",
                           help="Test rated boundary paths with fixed national net exchange")
    zone_flow.add_argument("--exclude-isolated-terminals", action="store_true",
                           help="Test rerouting border schedules away from buses without domestic branches")
    zone_flow.add_argument("--output", required=True)
    coverage = commands.add_parser("replay-coverage", help="Audit European historical market and price coverage")
    coverage.add_argument("--replay-dir", required=True)
    coverage.add_argument("--price-catalog", help="ENTSO-E 12.1.D ZIP for a separate inventory of price metadata")
    coverage.add_argument("--output", required=True, help="New JSON report")
    panel = commands.add_parser("european-compare", help="Compare European prices on one observed zonal panel")
    panel.add_argument("--reference", required=True, help="Multi-zone replay defining the observed panel")
    panel.add_argument("--cases", required=True, nargs="+")
    panel.add_argument("--price-catalog", required=True)
    panel.add_argument("--data", default="data", help="Base archive for verified dispatch comparisons")
    panel.add_argument("--plan", help="Require the fixed historical weeks, configurations and comparison panels")
    panel.add_argument("--output", required=True)
    replay = commands.add_parser("replay", help="Clear the market and replay a grid interval")
    drivers = commands.add_parser("price-drivers", help="Compare controlled price-formation scenarios")
    scenario = commands.add_parser("scenario", help="Simulate a continuous quarter-hour scenario with storage")
    recover = commands.add_parser("scenario-recover", help="Recover committed results from an interrupted compact scenario")
    extract = commands.add_parser("scenario-export", help="Export a window of a compact scenario archive to CSV")
    audit = commands.add_parser("scenario-audit", help="Verify committed dispatch and constraints in a compact scenario archive")
    compare = commands.add_parser("scenario-compare", help="Compare paired compact scenarios by market area")
    adequacy = commands.add_parser("scenario-adequacy", help="Screen a compact scenario for local supply shortfalls")
    seed = commands.add_parser("scenario-seed", help="Build illustrative scenario inputs from a replay day or week")
    scenario_grid = commands.add_parser("scenario-grid-check", help="Check solved scenario intervals on the nodal grid")
    grid_zones = commands.add_parser("grid-zone-crosswalk", help="Audit dated geographic and electrical bidding-zone assignments")
    rte_assets = commands.add_parser("rte-asset-audit", help="Reconcile RTE plant, storage and electrical site identifiers")
    german_plants = commands.add_parser("german-plant-site-audit", help="Screen German plant coordinates against grid sites")
    tyndp = commands.add_parser("tyndp-reference", help="Import TYNDP 2026 electricity market demand and transfer limits")
    tyndp_weather = commands.add_parser("tyndp-weather", help="Import TYNDP 2026 PECD factors and hydro data")
    tyndp_supply = commands.add_parser("tyndp-supply", help="Import TYNDP 2026 generation and storage capacities")
    tyndp_costs = commands.add_parser("tyndp-commodity-audit", help="Validate dated TYNDP fuel and carbon assumptions")
    the_gas = commands.add_parser("the-gas-prices", help="Archive or normalize the THE gas-day index")
    tyndp_case = commands.add_parser("tyndp-scenario", help="Assemble a TYNDP electricity-market dispatch case")
    hydrogen_case = commands.add_parser("tyndp-hydrogen-scenario", help="Add an input-based hydrogen market to a TYNDP case")
    prosumer_case = commands.add_parser("tyndp-prosumer-scenario", help="Split residential nodes and distribution tariffs in a TYNDP case")
    tyndp_hourly = commands.add_parser("tyndp-hourly", help="Import the official hourly NT+ dispatch dashboard")
    tyndp_kpi = commands.add_parser("tyndp-kpi", help="Compare a modeled calendar year with published TYNDP KPIs")
    eraa = commands.add_parser("eraa-anchor", help="Import ERAA near-term demand, transfer limits and capacity")
    day_ahead = commands.add_parser("day-ahead-forecast", help="Clear the market from pre-auction input vintages")
    unit_availability = commands.add_parser("unit-availability", help="Apply published outage notices to registered units")
    forecast_grid = commands.add_parser("forecast-grid-check", help="Check a pre-auction forecast on the nodal grid")
    forecast_archive = commands.add_parser("forecast-archive", help="Run a calendar of pre-auction forecasts")
    entsoe_import = commands.add_parser("entsoe-import", help="Import timestamped ENTSO-E prices or day-ahead load")
    entsoe_snapshots = commands.add_parser("entsoe-price-snapshots", help="Import dated ENTSO-E A44 price captures")
    capture = commands.add_parser("de-lu-capture", help="Observe one Berlin delivery day at ENTSO-E and Nord Pool")
    capture.add_argument("--archive", required=True, help="Local archive for append-only observations")
    capture.add_argument("--delivery-date", required=True, help="Berlin delivery date, YYYY-MM-DD")
    audit_prices = commands.add_parser("de-lu-capture-audit", help="Verify paired price captures offline")
    audit_prices.add_argument("--archive", required=True)
    audit_prices.add_argument("--from-date", required=True, help="First Berlin delivery date")
    audit_prices.add_argument("--through-date", required=True, help="Last Berlin delivery date, inclusive")
    audit_prices.add_argument("--as-of-utc", help="Include only completed capture attempts by this UTC instant")
    audit_prices.add_argument("--output", required=True)
    smard_import = commands.add_parser("smard-prices", help="Import German day-ahead prices for holdout scoring")
    forecast_preflight = commands.add_parser("forecast-preflight", help="Check archive coverage before a forecast backtest")
    benchmark = commands.add_parser("forecast-benchmark", help="Backtest pre-auction prices on a chronological holdout")
    development = commands.add_parser("forecast-development", help="Compare DE-LU models using recorded archive times")
    forecast_weather = commands.add_parser("forecast-weather-gfs", help="Archive original GFS weather fields for DE-LU")
    swiss_grid = commands.add_parser("swiss-grid-replay", help="Replay the Swiss region and score four observed borders")
    grid_scopes = commands.add_parser("swiss-grid-compare", help="Compare Swiss border flow errors across grid setups")
    scorecard = commands.add_parser("scorecard", help="Compare reconstructed prices with persistence")
    sites = commands.add_parser("site-comparison", help="Compare solar and solar-plus-battery dispatch at candidate sites")
    transfer_audit = commands.add_parser("transfer-audit", help="Compare border outcomes from two replay transfer cases")
    montenegro = commands.add_parser("montenegro-schedule-audit", help="Audit the archived Italy–Montenegro schedules")
    hvdc = commands.add_parser("hvdc-grid-replay", help="Measure the grid cost of following an archived HVDC schedule")
    hvdc_metered = commands.add_parser("hvdc-metered-compare", help="Score HVDC flows against measured ENTSO-E power")
    elia = commands.add_parser("elia-grid-replay", help="Compare modeled Belgian border flows with Elia measurements")
    flow_audit = commands.add_parser("flow-based-audit", help="Check net positions against normalized PTDF and margin inputs")
    jao = commands.add_parser("jao-import", help="Normalize a JAO Core Final Computation CSV or ZIP")
    scarcity = commands.add_parser("scarcity-audit", help="Check the supply and trade balance at scarcity prices")
    swiss = commands.add_parser("swiss-schedule-audit", help="Compare fixed Swiss schedules with the Swissgrid CSV")
    balance = commands.add_parser("swiss-balance-audit", help="Compare Swiss demand and generation with metered energy")
    sensitivity = commands.add_parser("swiss-input-sensitivity", help="Test Swiss shortfalls with metered demand and a generation floor")
    forecast_data = commands.add_parser("swiss-price-data", help="Fetch Swiss price and power series and check hourly coverage")
    forecast = commands.add_parser("swiss-price-forecast", help="Test a fixed-fit Swiss price model on a chronological holdout")
    dayahead = commands.add_parser("swiss-dayahead-audit", help="Compare Swiss replay exchanges with ENTSO-E day-ahead schedules")
    commands.add_parser("example", help="Run the illustrative offline case")
    for command in (download, replay, scorecard, scarcity, balance):
        command.add_argument("--data", default="data", help="Local data directory")
        command.add_argument("--source-start", default=SOURCE_START)
        command.add_argument("--source-end", default=SOURCE_END)
    download.add_argument("--workers", type=int, default=6)
    replay.add_argument("--start", default=REPLAY_START)
    replay.add_argument("--end", default=SOURCE_END)
    replay.add_argument("--grid-interval")
    replay.add_argument("--bus-country-assignments", help="Dated operator evidence correcting physical bus countries")
    replay.add_argument("--zone-registry", help="Dated market geography JSON for a split market")
    replay.add_argument("--planning-registry", help="Verify and label historical market to planning node links")
    replay.add_argument("--zonal-archive", help="Historical ENTSO-E inputs from zonal-archive")
    replay.add_argument("--zone-crosswalk", help="Dated grid-zone-crosswalk output for the split market")
    replay.add_argument("--settlement-market", action="append", nargs=3, default=[],
                        metavar=("REGISTRY", "ARCHIVE", "CROSSWALK"), help="Allocate a market using eSett volumes")
    replay.add_argument("--settlement-demand", action="store_true", help="Use absolute eSett consumption in each area")
    replay.add_argument("--danish-folder", help="Energinet production settlement weeks with receipts")
    replay.add_argument("--swedish-transfer", action="store_true", help="Test Svenska kraftnät's 2024 maximum NTCs")
    replay.add_argument("--swedish-hydro", action="store_true", help="Test zonal calibration medians for Swedish hydro")
    replay.add_argument("--italian-market", nargs=2, metavar=("REGISTRY", "CROSSWALK"),
                        help="Split Italy using Terna demand and ENTSO-E directional limits")
    replay.add_argument("--validate-prices", action="store_true",
                        help="Cross-check and expand March 2026 zone prices after clearing")
    replay.add_argument("--independent-inputs", action="store_true",
                        help="Use the fixed July or November ENTSO-E price and Italian capacity archives")
    replay.add_argument("--italian-production", action="store_true", help="Allocate by 2024 net production")
    replay.add_argument("--italian-load", choices=("shares", "market", "total"),
                        help="Allocate national demand by share (default) or use measured market or total load")
    replay.add_argument("--reservoir-price-proxy", action="store_true",
                        help="Use the zonal calibration median for reservoir offers in the split market")
    replay.add_argument("--hvdc-ratings", help="CSV of dated HVDC operating ratings for the grid interval")
    replay.add_argument("--day-ahead-exchanges", help="CSV of published directional exchanges to fix in the historical replay")
    replay.add_argument("--offer-case", choices=OFFER_CASES, default="reference")
    replay.add_argument("--transfer-case", choices=TRANSFER_CASES, default="symmetric_peak")
    replay.add_argument("--flow-based-domain", help="Normalized CSV of time-varying zonal PTDFs and remaining available margins")
    replay.add_argument("--alegro-limits", help="CSV of separate directional limits for ALEGrO and the rest of the BE–DE-LU border")
    replay.add_argument("--output", help="Results directory. Required for experimental market settings.")
    drivers.add_argument("--replay-dir", required=True)
    for source_import in (tyndp, tyndp_weather, tyndp_supply):
        source_import.add_argument("--archive-root", required=True, help="Directory with the original TYNDP 2026 ZIP files")
        source_import.add_argument("--year", type=int, choices=YEARS, required=True)
        source_import.add_argument("--output", required=True)
    tyndp_costs.add_argument("--archive-root", required=True, help="Directory holding the published TYNDP workbooks")
    tyndp_costs.add_argument("--supply-root", help="Optional directory holding all four dated supply imports")
    tyndp_costs.add_argument("--output", required=True, help="Directory for audited commodity and thermal inputs")
    the_source = the_gas.add_mutually_exclusive_group(required=True)
    the_source.add_argument("--archive-root", help="Cache directory for an original closed-period XML response")
    the_source.add_argument("--manifest", help="Use original checksummed XML captures offline")
    the_gas.add_argument("--start", required=True, help="First gas day, YYYY-MM-DD")
    the_gas.add_argument("--end", required=True, help="Last gas day, inclusive, YYYY-MM-DD")
    the_gas.add_argument("--as-of", help="UTC cutoff for when the capture was available")
    the_gas.add_argument("--output", required=True, help="Directory for the gas index and capture audit")
    for source_import in (tyndp, tyndp_weather):
        source_import.add_argument("--weather", required=True, help="Source weather scenario ID, for example WS003")
    for weather_command in (tyndp_supply, tyndp_hourly, tyndp_kpi):
        weather_command.add_argument("--weather", help="Published weather scenario ID, for example WS092")
    tyndp.add_argument("--prosumer-loads", action="store_true",
                       help="Import zonal prosumer demand used to apportion national net exchanges")
    tyndp.add_argument("--source-prosumer-and-ev", action="store_true",
                       help="Import prosumer and passenger EV loads from source assumptions")
    tyndp_case.add_argument("--reference-root", required=True, help="Directory with normalized TYNDP reference cases")
    tyndp_case.add_argument("--years", nargs="+", type=int, choices=YEARS, default=YEARS)
    tyndp_case.add_argument("--weather", action="append", default=[],
                           help="Published weather ID for its planning year. Repeat to select other years.")
    tyndp_case.add_argument("--eraa-bridge", action="store_true", help="Prepend the normalized 2026 and 2028 ERAA anchors")
    tyndp_case.add_argument("--eraa-hydro-archive",
                            help="Use the reviewed ERAA dashboard ZIP to split 2026 DE00 and LUV1 pumped storage")
    tyndp_loads = tyndp_case.add_mutually_exclusive_group()
    tyndp_loads.add_argument("--condition-on-nt-plus", action="store_true",
                            help="Use published hourly NT+ fixed loads and nuclear dispatch limits")
    tyndp_loads.add_argument("--source-prosumer-and-ev", action="store_true",
                            help="Use source prosumer load and an energy-matched passenger EV profile")
    tyndp_case.add_argument("--hourly-root", help="Use normalized hourly dashboard cases from a separate directory")
    tyndp_case.add_argument("--weekly-reservoir-checkpoints", action="store_true",
                           help="Apply published weekly reservoir levels in the first hour of each source week")
    tyndp_case.add_argument("--daily-demand-response", action="store_true",
                           help="Include TYNDP demand-response bands with published daily activation limits")
    tyndp_case.add_argument("--weighted-daily-demand-response", action="store_true",
                           help="Include daily demand-response limits weighted by the share of available capacity used")
    tyndp_case.add_argument("--output", required=True)
    hydrogen_case.add_argument("--inputs", required=True, help="Single-year input-based NT+ electricity case")
    hydrogen_case.add_argument("--archive-root", required=True, help="Directory holding the original TYNDP ZIP files")
    hydrogen_case.add_argument("--year", type=int, required=True, choices=YEARS)
    hydrogen_case.add_argument("--weather", required=True)
    hydrogen_case.add_argument("--dedicated-factors", help="Matched PECD factors to estimate dedicated renewable generation")
    hydrogen_case.add_argument("--synthetic-fuels", action="store_true", help="Include synthetic fuel demand, imports and carbon limits")
    hydrogen_case.add_argument("--hybrid-heat", action="store_true", help="Dispatch weather-dependent heat pumps and backup boilers")
    hydrogen_case.add_argument("--output", required=True)
    prosumer_case.add_argument("--inputs", required=True, help="Single-year input-based TYNDP scenario")
    prosumer_case.add_argument("--reference", required=True, help="Matching source prosumer and EV reference import")
    prosumer_case.add_argument("--archive-root", required=True, help="Directory holding the original TYNDP ZIP files")
    prosumer_case.add_argument("--year", type=int, required=True, choices=YEARS)
    prosumer_case.add_argument("--weather", required=True)
    prosumer_case.add_argument("--output", required=True)
    tyndp_hourly.add_argument("--archive", required=True)
    tyndp_hourly.add_argument("--year", type=int, choices=YEARS, required=True)
    tyndp_hourly.add_argument("--output", required=True)
    tyndp_kpi.add_argument("--scenario-dir", required=True)
    tyndp_kpi.add_argument("--inputs", required=True)
    tyndp_kpi.add_argument("--workbook", required=True)
    tyndp_kpi.add_argument("--hourly-reference", help="Compare prices and dispatch with an imported hourly NT+ dashboard")
    tyndp_kpi.add_argument("--year", type=int, choices=YEARS, required=True)
    tyndp_kpi.add_argument("--overlap-only", action="store_true", help="Score an incomplete UTC year on the overlap")
    tyndp_kpi.add_argument("--start", help="First UTC quarter of an explicit comparison period")
    tyndp_kpi.add_argument("--end", help="Exclusive UTC end of an explicit comparison period")
    tyndp_kpi.add_argument("--price-error-breakdown", action="store_true",
                           help="Report native-load-weighted price errors by zone and published price band")
    tyndp_kpi.add_argument("--output", required=True)
    eraa.add_argument("--archive-root", required=True, help="Directory with the original ERAA ZIP files")
    eraa.add_argument("--year", type=int, choices=ANCHORS, required=True)
    eraa.add_argument("--output", required=True)
    drivers.add_argument("--cases", required=True, help="JSON file describing individual and combined changes")
    drivers.add_argument("--flow-based-domain")
    drivers.add_argument("--grid-dir", help="Grid directory for an optional physical check")
    drivers.add_argument("--grid-interval", help="Single UTC delivery interval for the physical check")
    drivers.add_argument("--output", required=True)
    scenario.add_argument("--inputs", required=True, help="Scenario JSON including dated market and weather assumptions")
    scenario.add_argument("--planning-registry", help="Check all dated electricity transfer profiles and label zones")
    scenario.add_argument("--start", required=True)
    scenario.add_argument("--end", required=True, help="Exclusive UTC end of the scenario")
    scenario.add_argument("--lookahead-hours", type=int, default=48)
    scenario.add_argument("--no-cache", action="store_true", help="Solve repeated windows independently for benchmarking")
    scenario.add_argument("--resume-from", help="Resume a compact scenario from a saved solver checkpoint")
    scenario.add_argument("--variant", action="append", default=[], help="Apply a named change from the scenario JSON")
    scenario.add_argument("--output", required=True)
    seed.add_argument("--replay-dir", required=True)
    seed.add_argument("--template-date", required=True, help="UTC midnight starting the replay day or Monday-starting week")
    seed.add_argument("--template-days", choices=(1, 7), type=int, default=1)
    seed.add_argument("--start", required=True, help="First valid UTC quarter-hour for the scenario")
    seed.add_argument("--output", required=True, help="Scenario configuration file")
    scenario.add_argument("--compact", action="store_true", help="Write an exact window archive with a UTC index")
    recover.add_argument("--staging-dir", required=True, help="Interrupted scenario's staging directory")
    recover.add_argument("--inputs", required=True, help="Original scenario configuration file")
    recover.add_argument("--output", required=True, help="New checkpoint directory for --resume-from")
    extract.add_argument("--scenario-dir", required=True, help="Compact scenario archive directory")
    extract.add_argument("--planning-registry", help="Verify planning profiles and export historical zone references")
    extract.add_argument("--inputs", required=True, help="Original scenario configuration file")
    extract.add_argument("--start", required=True)
    extract.add_argument("--end", required=True, help="Exclusive UTC end of the export window")
    extract.add_argument("--output", required=True)
    audit.add_argument("--scenario-dir", required=True, help="Completed compact scenario archive directory")
    audit.add_argument("--inputs", required=True, help="Original scenario configuration file")
    audit.add_argument("--planning-registry", help="Check dated market and planning identities in the archive")
    audit.add_argument("--output", required=True, help="Audit report JSON file")
    compare.add_argument("--baseline", required=True, help="Baseline compact scenario archive directory")
    compare.add_argument("--candidate", required=True, help="Alternative compact scenario archive directory")
    compare.add_argument("--start", help="First UTC quarter to compare. Required when the archive periods differ.")
    compare.add_argument("--end", help="Exclusive UTC end of the comparison. Required when the archive periods differ.")
    compare.add_argument("--carrier", choices=("electricity", "hydrogen", "synthetic fuel", "heat"), default="electricity",
                         help="Energy carrier for a comparison involving coupled scenarios")
    compare.add_argument("--output", required=True)
    adequacy.add_argument("--scenario-dir", required=True, help="Compact scenario archive directory")
    adequacy.add_argument("--inputs", required=True, help="Original scenario configuration file")
    adequacy.add_argument("--output", required=True)
    scenario_grid.add_argument("--scenario-dir", required=True)
    scenario_grid.add_argument("--inputs", required=True, help="Original scenario configuration file")
    scenario_grid.add_argument("--grid-dir", required=True)
    window = scenario_grid.add_mutually_exclusive_group(required=True)
    window.add_argument("--at", help="UTC quarter-hour to check")
    window.add_argument("--start", help="First UTC quarter-hour in a continuous grid check")
    scenario_grid.add_argument("--end", help="Exclusive UTC end of the grid check started with --start")
    scenario_grid.add_argument("--hvdc-ratings", help="CSV of dated HVDC operating ratings for the grid window")
    scenario_grid.add_argument("--output", required=True)
    grid_zones.add_argument("--grid-dir", required=True, help="Prebuilt transmission network directory")
    grid_zones.add_argument("--boundaries", required=True, help="CSV manifest of dated, checksummed zone boundaries")
    grid_zones.add_argument("--at", required=True, help="UTC time at which the boundaries must apply")
    grid_zones.add_argument("--as-of", help="Optional UTC cutoff for when the boundary data was available")
    grid_zones.add_argument("--electrical-assignments", help="CSV manifest of verified electrical assignments for exact AC buses")
    grid_zones.add_argument("--output", required=True, help="Directory for the crosswalk CSV and receipt")
    rte_assets.add_argument("--manifest", required=True, help="JSON manifest of checksummed RTE registers and publications")
    rte_assets.add_argument("--as-of", help="Optional UTC cutoff for when the source bytes were available")
    rte_assets.add_argument("--output", required=True, help="Directory for the asset, identifier and coverage outputs")
    german_plants.add_argument("--grid-dir", required=True, help="Prebuilt transmission network directory")
    german_plants.add_argument("--manifest", required=True, help="Checksummed plant list and location source manifest")
    german_plants.add_argument("--as-of", help="Optional UTC cutoff for when the source bytes were available")
    german_plants.add_argument("--max-km", type=float, default=5, help="Maximum plant-to-site distance")
    german_plants.add_argument("--min-separation-km", type=float, default=1, help="Minimum gap to the second nearest site")
    german_plants.add_argument("--output", required=True, help="Directory for the candidate and coverage outputs")
    day_ahead.add_argument("--inputs", required=True, help="Directory containing the market and forecast inputs")
    day_ahead.add_argument("--as-of", required=True, help="UTC information cutoff before the auction")
    day_ahead.add_argument("--auction-close", required=True, help="UTC auction gate closure")
    day_ahead.add_argument("--start", required=True, help="First UTC delivery quarter-hour")
    day_ahead.add_argument("--end", required=True, help="Exclusive UTC delivery end")
    day_ahead.add_argument("--flow-based-domain", help="CSV of timestamped Core domain revisions")
    day_ahead.add_argument("--unit-availability", help="CSV of timestamped capacity limits keyed by generation unit")
    day_ahead.add_argument("--output", required=True)
    unit_availability.add_argument("--archive-root", required=True, help="Directory with the generation-outages ZIPs")
    unit_availability.add_argument("--register", required=True, help="Original ENTSO-E Production and Generation Units export")
    unit_availability.add_argument("--area", required=True, help="Model bidding-zone ID")
    unit_availability.add_argument("--as-of", required=True, help="UTC information cutoff before delivery")
    unit_availability.add_argument("--start", required=True)
    unit_availability.add_argument("--end", required=True)
    unit_availability.add_argument("--output", required=True)
    registry_evidence = unit_availability.add_mutually_exclusive_group(required=True)
    registry_evidence.add_argument("--registry-snapshot-utc", help="Documented capture time of the register")
    registry_evidence.add_argument("--verified-registry-update-times", action="store_true",
                                   help="Use times checked against the original register publications")
    forecast_grid.add_argument("--forecast-dir", required=True, help="Output directory from day-ahead-forecast")
    forecast_grid.add_argument("--grid-dir", required=True)
    forecast_grid.add_argument("--start", help="First UTC interval, defaults to the first forecast interval")
    forecast_grid.add_argument("--end", help="Exclusive UTC end, defaults to the end of forecast delivery")
    forecast_grid.add_argument("--hvdc-ratings", help="CSV of dated HVDC operating ratings for the grid window")
    forecast_grid.add_argument("--output", required=True)
    forecast_archive.add_argument("--calendar", required=True, help="CSV of auction cutoffs and input folders")
    forecast_archive.add_argument("--output", required=True)
    entsoe_import.add_argument("--kind", choices=("prices", "load"), required=True)
    entsoe_import.add_argument("--area", required=True, help="Model bidding-zone ID")
    entsoe_import.add_argument("--area-code", help="ENTSO-E EIC code for an area without a built-in mapping")
    entsoe_import.add_argument("--price-sequence", type=lambda value: value if value == "unnumbered" else int(value),
                               help="Select an identified positive auction sequence or unnumbered")
    entsoe_import.add_argument("--allow-coarser-prices", action="store_true",
                               help="Expand PT30M and PT60M prices to quarters and retain their native resolution")
    entsoe_import.add_argument("--input", nargs="+", required=True, help="Original File Library exports")
    entsoe_import.add_argument("--output", required=True, help="Normalized revision CSV")
    evidence = entsoe_import.add_mutually_exclusive_group(required=True)
    evidence.add_argument("--verified-update-times", action="store_true",
                          help="Use row update times verified against original publications")
    evidence.add_argument("--snapshot-utc", help="Documented UTC time when all supplied values were accessible")
    entsoe_snapshots.add_argument("--manifest", required=True, help="CSV of verified capture times, files and checksums")
    entsoe_snapshots.add_argument("--area", required=True, help="Bidding zone to import")
    entsoe_snapshots.add_argument("--area-code", help="ENTSO-E EIC code for an area without a built-in mapping")
    entsoe_snapshots.add_argument("--price-sequence", type=int, required=True, help="Identified day-ahead price sequence")
    entsoe_snapshots.add_argument("--start", required=True, help="First permitted UTC delivery quarter")
    entsoe_snapshots.add_argument("--end", required=True, help="Exclusive permitted UTC delivery end")
    entsoe_snapshots.add_argument("--output", required=True, help="Normalized revision CSV")
    smard_import.add_argument("--input", required=True, help="English SMARD quarter-hour price CSV")
    smard_import.add_argument("--output", required=True, help="UTC evaluation prices CSV")
    forecast_preflight.add_argument("--calendar", required=True, help="CSV of auction cutoffs and input folders")
    forecast_preflight.add_argument("--operator-evidence", help="Reviewed DE-LU closure and price evidence index")
    forecast_preflight.add_argument("--forecasts", help="Generated forecast CSV for the DE-LU evaluation preflight")
    forecast_preflight.add_argument("--actual-revisions", required=True, help="CSV of observed prices with publication times")
    forecast_preflight.add_argument("--evaluation-prices", help="Optional separate observed prices for holdout scoring")
    forecast_preflight.add_argument("--feature-archive", help="Optional versioned features to verify at each auction cutoff")
    forecast_preflight.add_argument("--start", required=True, help="First UTC interval to check")
    forecast_preflight.add_argument("--end", required=True, help="Exclusive UTC end of the delivery window")
    forecast_preflight.add_argument("--selection-start", help="UTC start for checking pre-holdout model-selection labels")
    forecast_preflight.add_argument("--holdout-start", help="UTC holdout start for the model-selection label cutoff")
    forecast_preflight.add_argument("--area", required=True, help="Bidding zone to check")
    forecast_preflight.add_argument("--min-lead-minutes", type=int, default=0,
                                    help="Minimum number of minutes between forecast cutoff and auction close")
    forecast_preflight.add_argument("--output", required=True, help="JSON readiness report file")
    benchmark.add_argument("--forecasts", required=True, help="Combined day-ahead forecast CSV")
    benchmark.add_argument("--release-preflight", help="Successful preflight for the DE-LU acceptance period")
    benchmark.add_argument("--actual-revisions", required=True, help="CSV of observed prices with publication times")
    benchmark.add_argument("--evaluation-prices", help="Optional separate observed prices for holdout scoring")
    benchmark.add_argument("--holdout-start", required=True)
    benchmark.add_argument("--holdout-end", required=True)
    benchmark.add_argument("--training-start", help="First UTC delivery interval eligible for training")
    benchmark.add_argument("--required-area", help="Bidding zone that must be present in the holdout")
    benchmark.add_argument("--min-lead-minutes", type=int, default=0,
                           help="Minimum number of minutes between forecast cutoff and auction close")
    benchmark.add_argument("--market-timezone", default="UTC",
                           help="IANA time zone for calendar features and daily spreads")
    candidate_choice = benchmark.add_mutually_exclusive_group()
    candidate_choice.add_argument("--candidate", help="Model declared for holdout acceptance (defaults to structural)")
    candidate_choice.add_argument("--selection-start", help="UTC start of pre-holdout model selection in --required-area")
    benchmark.add_argument("--borders", help="CSV of origin and destination areas for spread scoring")
    benchmark.add_argument("--commercial", help="Optional archived vendor price forecasts with publication times")
    benchmark.add_argument("--feature-archive", help="Optional versioned numeric market or weather features")
    benchmark.add_argument("--persistence-weather-features", nargs="+", default=(),
                           help="Enable weather-adjusted persistence with these archived feature names")
    benchmark.add_argument("--boosted-weather-residual", action="store_true",
                           help="Also test boosted price residuals using the archived persistence weather features")
    benchmark.add_argument("--weather-price-blend", action="store_true",
                           help="Also test a blend of weather-adjusted persistence and a direct boosted forecast")
    benchmark.add_argument("--weather-analog-price", action="store_true",
                           help="Also test the weather price blend with prices from similar earlier delivery days")
    benchmark.add_argument("--weather-analog-holiday", action="append", default=[],
                           help="Treat a local YYYY-MM-DD date as non-working for weather analogs")
    benchmark.add_argument("--output", required=True)
    development.add_argument("--archive-root", required=True, help="Directory with original ENTSO-E ZIPs")
    development.add_argument("--evaluation-prices", required=True, help="CSV of observed prices for development scoring")
    development.add_argument("--include-outages", action="store_true", help="Test features from ENTSO-E generation notices")
    for command in (development, unit_availability):
        command.add_argument("--outage-revision-month", action="append", type=_outage_month, default=[],
                             metavar="YYYY-MM", help="Include an extra UTC outage archive to track moved revisions. Repeatable.")
    development.add_argument("--walk-forward", action="store_true", help="Test daily refits within the development period")
    development.add_argument("--include-merit-order", action="store_true", help="Test a DE-LU market-clearing proxy fitted on earlier vintages")
    development.add_argument("--merit-calibration-end", help="Exclusive UTC end of the proxy's offer-curve fitting period")
    development.add_argument("--feature-archive", help="Test additional features on the common development intervals")
    development_prices = development.add_mutually_exclusive_group()
    development_prices.add_argument("--price-sequence", type=int, help="Use an explicitly identified day-ahead price sequence")
    development_prices.add_argument("--price-revisions", help="Use a normalized pre-holdout price revision CSV")
    development.add_argument("--output", required=True)
    forecast_weather.add_argument("--archive-root", required=True, help="Cache for original GRIB fields and S3 receipts")
    forecast_weather.add_argument("--start", required=True, help="First delivery quarter in UTC")
    forecast_weather.add_argument("--end", required=True, help="Exclusive end in UTC")
    forecast_weather.add_argument("--workers", type=int, default=4)
    forecast_weather.add_argument("--output", required=True)
    swiss_grid.add_argument("--data", default="data", help="Local data directory")
    swiss_grid.add_argument("--replay-dir", default="outputs/europe-march-2026")
    swiss_grid.add_argument("--schedules", required=True, help="Swissgrid commercial exchange CSV")
    swiss_grid.add_argument("--metered", required=True, help="Swissgrid energy statistics workbook")
    swiss_grid.add_argument("--resolution", type=int, choices=(15, 60), default=60, help="Physical replay minutes per period")
    swiss_grid.add_argument("--network-scope", choices=("regional", "europe"), default="regional",
                            help="Physical network footprint for the Swiss border comparison")
    swiss_grid.add_argument("--swiss-cantons", help="Canton boundary GeoJSON for metered Swiss spatial allocation")
    swiss_grid.add_argument("--canton-component", choices=("both", "generation", "demand"), default="both",
                            help="Swiss market quantities to distribute using canton shares")
    swiss_grid.add_argument("--anchor-swiss-schedules", action="store_true",
                            help="Prefer Swiss commercial schedules subject to a redispatch budget")
    swiss_grid.add_argument("--anchor-redispatch-allowance-pct", type=float, default=0.0,
                            help="Extra redispatch allowed as a percentage of the minimum")
    swiss_grid.add_argument("--ac-rating-factor", type=float, default=1.0,
                            help="Multiply AC line and transformer limits in the European physical replay")
    swiss_grid.add_argument("--hvdc-links", help="CSV of supplemental HVDC links for the European physical replay")
    swiss_grid.add_argument("--workers", type=int, default=1)
    swiss_grid.add_argument("--start", help="Optional aligned UTC study start")
    swiss_grid.add_argument("--end", help="Optional exclusive UTC study end")
    swiss_grid.add_argument("--redispatch-day", action="append", default=[], help="Published redispatch date in Swiss local time")
    swiss_grid.add_argument("--output", required=True)
    grid_reference = grid_scopes.add_mutually_exclusive_group(required=True)
    grid_reference.add_argument("--regional", help="Regional grid replay output directory")
    grid_reference.add_argument("--uniform-europe", help="Full grid replay using uniform Swiss allocation")
    grid_reference.add_argument("--unanchored-europe", help="Full grid replay without a Swiss schedule anchor")
    grid_reference.add_argument("--baseline-ac-ratings", help="Full grid replay with original AC ratings")
    grid_scopes.add_argument("--europe", required=True, help="European grid replay output directory")
    grid_scopes.add_argument("--output", required=True)
    scorecard.add_argument("--replay-dir", default="outputs/europe-march-2026")
    scorecard.add_argument("--border-spreads", action="store_true", help="Also score spreads between directly connected price zones")
    sites.add_argument("--replay-dir", default="outputs/europe-march-2026")
    sites.add_argument("--profiles", required=True, help="CSV of solar output, connection limits and tariffs by site")
    sites.add_argument("--zone", required=True, help="Shared observed market bidding zone")
    sites.add_argument("--start", required=True)
    sites.add_argument("--end", required=True, help="Exclusive study end in UTC")
    sites.add_argument("--battery-power-mw", type=float, required=True)
    sites.add_argument("--battery-energy-mwh", type=float, required=True)
    sites.add_argument("--charge-efficiency", type=float, default=0.95)
    sites.add_argument("--discharge-efficiency", type=float, default=0.95)
    sites.add_argument("--discharge-cost-eur-per-mwh", type=float, default=2.0)
    sites.add_argument("--output", required=True)
    transfer_audit.add_argument("--reference", required=True, help="Reference replay directory")
    transfer_audit.add_argument("--experiment", required=True, help="Experiment replay directory")
    transfer_audit.add_argument("--output", required=True, help="Comparison output directory")
    montenegro.add_argument("--replay-dir", required=True)
    montenegro.add_argument("--market-data", required=True, help="Market archive folder containing sources.json")
    montenegro.add_argument("--official-cache", help="Cache directory for directional ENTSO-E day-ahead XML")
    montenegro.add_argument("--fetch-official", action="store_true", help="Request missing ENTSO-E XML")
    montenegro.add_argument("--output", required=True)
    hvdc.add_argument("--replay-dir", required=True)
    hvdc.add_argument("--grid-dir", required=True)
    hvdc.add_argument("--branch", required=True, help="ID of the single physical HVDC link crossing the market border")
    hvdc.add_argument("--start", required=True)
    hvdc.add_argument("--end", required=True, help="Exclusive end in UTC")
    hvdc.add_argument("--hvdc-ratings", help="CSV of dated HVDC operating ratings")
    hvdc.add_argument("--dayahead-xml", nargs=2, metavar=("FORWARD_XML", "REVERSE_XML"),
                      help="Apply directional ENTSO-E A09/A01 schedules to the archived market injections")
    hvdc.add_argument("--entsoe-zones", nargs=2, choices=sorted(EIC), metavar=("ORIGIN", "DESTINATION"),
                      help="Source bidding zones in the replay's positive direction")
    hvdc.add_argument("--headroom-area", help="Compare fixed schedules with and without spare generation in this market area")
    hvdc.add_argument("--headroom-fraction", type=float, help="Fraction of upward redispatch headroom retained (default 0)")
    hvdc.add_argument("--workers", type=int, default=1)
    hvdc.add_argument("--output", required=True)
    hvdc_metered.add_argument("--grid-replay", required=True, help="Free-flow and schedule-fixed HVDC replay directory")
    hvdc_metered.add_argument("--forward-xml", required=True, help="A11 physical flow in the replay's positive direction")
    hvdc_metered.add_argument("--reverse-xml", required=True, help="A11 physical flow in the opposite direction")
    hvdc_metered.add_argument("--entsoe-zones", nargs=2, choices=sorted(EIC), metavar=("ORIGIN", "DESTINATION"),
                              help="Source bidding zones in the replay's positive direction")
    hvdc_metered.add_argument("--output", required=True)
    elia.add_argument("--replay-dir", required=True)
    elia.add_argument("--grid-dir", required=True)
    elia.add_argument("--metered", required=True, help="Original ods026 physical-flow JSON export")
    elia.add_argument("--day-ahead", required=True, help="Original ods015 day-ahead commercial schedule JSON export")
    elia.add_argument("--start", required=True, help="First delivery quarter in UTC")
    elia.add_argument("--end", required=True, help="Exclusive end in UTC")
    elia.add_argument("--output", required=True)
    elia.add_argument("--workers", type=int, default=1)
    elia.add_argument("--day-ahead-guidance-pct", type=float,
                      help="Guide flows toward day-ahead schedules with this additional redispatch allowance")
    flow_audit.add_argument("--domain", required=True, help="Normalized flow-based domain CSV")
    flow_audit.add_argument("--positions", required=True, help="CSV with utc_start, area and net_position_mw columns")
    flow_audit.add_argument("--start", required=True)
    flow_audit.add_argument("--end", required=True, help="Exclusive audit end in UTC")
    flow_audit.add_argument("--output", required=True)
    flow_audit.add_argument("--tolerance-mw", type=float, default=1.0)
    jao.add_argument("--input", required=True, help="JAO Core Final Computation CSV, ZIP, JSON or JSON.gz")
    jao.add_argument("--output", required=True)
    jao_availability = jao.add_mutually_exclusive_group()
    jao_availability.add_argument("--captured-at-utc", help="Documented UTC snapshot time for the exact exported domain")
    jao_availability.add_argument("--publication-monitoring",
                                  help="Core monitoring JSON used with the exported domain's modification timestamp")
    jao.add_argument("--hourly-capacity", action="store_true", help="Apply each native hourly Core matrix to its four quarters")
    scarcity.add_argument("--replay-dir", default="outputs/europe-march-2026")
    scarcity.add_argument("--areas", nargs="+", default=["CH", "ME"], help="Model market areas to audit")
    swiss.add_argument("--swissgrid-csv", required=True, help="Swissgrid annual cross-border commercial schedule CSV")
    swiss.add_argument("--replay-dir", default="outputs/swiss-nuclear-restart")
    balance.add_argument("--swissgrid-xlsx", required=True, help="Swissgrid annual energy statistics workbook")
    balance.add_argument("--replay-dir", default="outputs/swiss-nuclear-restart")
    sensitivity.add_argument("--replay-dir", default="outputs/swiss-nuclear-restart")
    forecast_data.add_argument("--data", default="data", help="Local data directory")
    forecast_data.add_argument("--start", required=True, help="First UTC hour in the archive")
    forecast_data.add_argument("--end", required=True, help="Exclusive UTC end of the coverage check")
    forecast.add_argument("--archive", required=True, help="Market archive folder containing the Swiss price and power files")
    forecast.add_argument("--train-start", required=True)
    forecast.add_argument("--train-end", help="Exclusive training end. Defaults to the holdout start.")
    forecast.add_argument("--holdout-start", required=True)
    forecast.add_argument("--holdout-end", required=True)
    forecast.add_argument("--output", required=True)
    dayahead.add_argument("--replay-dir", default="outputs/swiss-nuclear-restart")
    dayahead.add_argument("--cache-dir", default="data/raw/entsoe/swiss-dayahead")
    dayahead.add_argument("--offline", action="store_true", help="Read cached official XML responses only")
    args = parser.parse_args()
    if args.command == "example":
        print(json.dumps(example(), indent=2))
    elif args.command == "download":
        receipts = acquire(args.data, args.source_start, args.source_end, args.workers)
        for outcome in ("available", "unavailable"):
            print(f"{outcome.capitalize()}: {sum(r['status'] == outcome for r in receipts)}")
        for receipt in receipts:
            if receipt["status"] == "unavailable":
                print(f"{receipt['path']}: {receipt['detail']}")
    elif args.command == "european-compare":
        from euroenergy.european_comparison import compare_europe

        report = compare_europe(args.reference, args.cases, args.price_catalog, args.output,
                                data=args.data, plan_path=args.plan)
        print(json.dumps({"zones": len(report["observed_zones"]), "borders": len(report["domestic_spreads"]),
                          "quarters": report["quarters"]}))
    elif args.command == "replay-coverage":
        try:
            result = replay_coverage(args.replay_dir, args.output, price_catalog=args.price_catalog)
        except (OSError, KeyError, ValueError) as error:
            coverage.exit(1, f"{error}\n")
        print(json.dumps({key: result[key] for key in ("market_areas", "zone_counts", "catalog_zone_counts")}))
    elif args.command == "italian-compare":
        from euroenergy.italian_validation import compare_italy

        report = compare_italy(args.root, args.baseline, args.candidates, args.registry, args.crosswalk, args.output,
                               country_assignments=args.bus_country_assignments, hvdc=args.scheduled_hvdc)
        print(json.dumps({"quarters": report["quarters"], "runs": list(report["results"])}))
    elif args.command == "terna-archive":
        from euroenergy.terna import acquire, acquire_independent, generation_check

        if args.independent or args.nordic:
            workbooks = acquire_independent(args.folder, nordic=args.nordic)
            print(json.dumps(workbooks, indent=2))
            if any("issue" in record for record in workbooks.values()):
                terna_data.exit(1, "Some monthly workbooks remain unavailable. See the individual entries.\n")
            return

        print(json.dumps({"workbooks": acquire(args.folder), "calibration": generation_check(args.folder)}, indent=2))
    elif args.command == "norway-spatial":
        from euroenergy.norwegian_spatial import build_norwegian_weights
        try:
            result = build_norwegian_weights(
                args.root, args.zone_registry, args.zone_crosswalk,
                args.bus_country_assignments, args.output, args.radius_km,
            )
        except (OSError, KeyError, ValueError, ImportError) as error:
            norway.exit(1, f"{error}\n")
        print(json.dumps(result, indent=2))
    elif args.command == "zonal-flow":
        try:
            result = run_zonal_flow(
                args.replay_dir, args.grid_dir, args.zone_registry, args.zone_crosswalk, args.observations,
                args.origin, args.destination, args.output, country_assignments=args.bus_country_assignments,
                preserve_net=args.preserve_net_exchange,
                exclude_isolated=args.exclude_isolated_terminals,
                norway_spatial=args.norway_spatial, spatial_demand=args.spatial_demand, spatial_hydro=args.spatial_hydro,
            )
        except (OSError, KeyError, ValueError) as error:
            zone_flow.exit(1, f"{error}\n")
        print(json.dumps(result, indent=2))
    elif args.command == "zonal-compare":
        try:
            compare = compare_settlement_replays if args.settlement else compare_zonal_replays
            result = compare(args.baseline, args.candidate, args.registry, args.archive, args.output)
        except (OSError, KeyError, ValueError) as error:
            zone_check.exit(1, f"{error}\n")
        print(json.dumps(result, indent=2))
    elif args.command in ("settlement-archive", "svk-meters"):
        try:
            if args.command == "svk-meters":
                receipt = acquire_svk_meters(args.start, args.end, args.output)
            else:
                receipt = acquire_settlement(args.registry, args.output)
        except (OSError, KeyError, ValueError) as error:
            parser.exit(1, f"{error}\n")
        issues = {name: row["issue"] for name, row in receipt["files"].items() if "issue" in row}
        print(json.dumps({"documents": len(receipt["files"]), "issues": issues}, indent=2))
        if issues:
            parser.exit(1, "Incomplete archive. See source-receipt.json for affected requests.\n")
    elif args.command == "zonal-archive":
        try:
            receipt = acquire_zonal_archive(args.registry, args.output, meter_pair=args.meter_pair,
                                            meter_start=args.meter_start)
        except (OSError, KeyError, ValueError) as error:
            zone_data.exit(1, f"{error}\n")
        issues = {name: row["issue"] for name, row in receipt["files"].items() if "issue" in row}
        print(json.dumps({"documents": len(receipt["files"]), "issues": issues}, indent=2))
        if issues:
            zone_data.exit(1, "Incomplete archive. See source-receipt.json for the affected requests.\n")
    elif args.command == "replay":
        experiment = (
            args.offer_case != "reference" or args.transfer_case != "symmetric_peak"
            or args.flow_based_domain or args.alegro_limits or args.hvdc_ratings or args.day_ahead_exchanges
            or args.bus_country_assignments or args.zone_registry or args.zonal_archive or args.zone_crosswalk
            or args.reservoir_price_proxy or args.settlement_market or args.settlement_demand or args.danish_folder
            or args.swedish_transfer or args.swedish_hydro
            or args.italian_market or args.italian_production or args.italian_load or args.validate_prices
            or args.independent_inputs
        )
        if experiment and not args.output:
            replay.error("--output is required for experimental settings")
        summary = run_replay(
            args.data, args.output or "outputs/europe-march-2026", args.source_start, args.source_end,
            args.start, args.end, args.grid_interval, offer_case=args.offer_case, transfer_case=args.transfer_case,
            flow_based_domain=args.flow_based_domain, alegro_limits=args.alegro_limits, hvdc_ratings=args.hvdc_ratings,
            day_ahead_exchanges=args.day_ahead_exchanges, bus_country_assignments=args.bus_country_assignments,
            zone_registry=args.zone_registry, zonal_archive=args.zonal_archive, zone_crosswalk=args.zone_crosswalk,
            reservoir_price_proxy=args.reservoir_price_proxy,
            settlement_markets=args.settlement_market, settlement_demand=args.settlement_demand,
            danish_folder=args.danish_folder,
            swedish_transfer=args.swedish_transfer, swedish_hydro=args.swedish_hydro,
            italian_market=args.italian_market, italian_production=args.italian_production, italian_load=args.italian_load,
            validate_prices=args.validate_prices, independent_inputs=args.independent_inputs,
            planning_registry=args.planning_registry,
        )
        print(json.dumps(summary, indent=2))
    elif args.command == "scenario-seed":
        try:
            summary = seed_scenario_from_replay(args.replay_dir, args.template_date, args.start, args.output,
                                                template_days=args.template_days)
        except (OSError, ValueError, KeyError) as error:
            seed.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "scenario-grid-check":
        if (args.start is None) != (args.end is None):
            scenario_grid.error("--start and --end must be supplied together")
        try:
            summary = run_scenario_grid_check(
                args.scenario_dir, args.inputs, args.grid_dir, args.at or args.start, args.output,
                end_exclusive=args.end, hvdc_ratings=args.hvdc_ratings,
            )
        except (OSError, ValueError, KeyError) as error:
            scenario_grid.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "grid-zone-crosswalk":
        try:
            summary = run_grid_zone_crosswalk(
                args.grid_dir, args.boundaries, args.output, args.at, as_of=args.as_of,
                electrical_assignments=args.electrical_assignments,
            )
        except (OSError, ValueError, KeyError) as error:
            grid_zones.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "rte-asset-audit":
        try:
            summary = run_rte_asset_audit(args.manifest, args.output, as_of=args.as_of)
        except (OSError, ValueError, KeyError) as error:
            rte_assets.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "german-plant-site-audit":
        try:
            summary = run_german_plant_site_audit(
                args.grid_dir, args.manifest, args.output, as_of=args.as_of,
                max_km=args.max_km, min_separation_km=args.min_separation_km,
            )
        except (OSError, ValueError, KeyError) as error:
            german_plants.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "scenario":
        try:
            summary = run_chronological_scenario(
                args.inputs, args.output, args.start, args.end, lookahead_hours=args.lookahead_hours,
                use_cache=not args.no_cache, variants=args.variant, compact=args.compact, resume_from=args.resume_from,
                planning_registry=args.planning_registry,
            )
        except (OSError, ValueError, KeyError) as error:
            scenario.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "scenario-export":
        try:
            summary = export_scenario_archive(args.scenario_dir, args.inputs, args.output, args.start, args.end,
                                              planning_registry=args.planning_registry)
        except (OSError, ValueError, KeyError) as error:
            extract.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "scenario-recover":
        try:
            summary = recover_scenario_checkpoint(args.staging_dir, args.inputs, args.output)
        except (OSError, ValueError, KeyError) as error:
            recover.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "scenario-audit":
        try:
            summary = audit_scenario_archive(args.scenario_dir, args.inputs, args.output,
                                             planning_registry=args.planning_registry)
        except (BadZipFile, OSError, ValueError, KeyError) as error:
            audit.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "scenario-compare":
        try:
            summary = compare_scenarios(args.baseline, args.candidate, args.output, start=args.start, end=args.end,
                                        carrier=args.carrier)
        except (OSError, ValueError, KeyError) as error:
            compare.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "scenario-adequacy":
        try:
            summary = screen_scenario_adequacy(args.scenario_dir, args.inputs, args.output)
        except (OSError, ValueError, KeyError) as error:
            adequacy.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "price-drivers":
        try:
            summary = run_price_driver_study(
                args.replay_dir, args.cases, args.output, flow_based=args.flow_based_domain,
                grid_dir=args.grid_dir, grid_interval=args.grid_interval,
            )
        except (OSError, ValueError, KeyError) as error:
            drivers.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "day-ahead-forecast":
        try:
            summary = run_day_ahead_forecast(args.inputs, args.output, args.start, args.end, args.as_of,
                                             args.auction_close, flow_based=args.flow_based_domain,
                                             unit_availability=args.unit_availability)
        except (OSError, ValueError) as error:
            day_ahead.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "unit-availability":
        try:
            summary = run_unit_availability(
                args.archive_root, args.register, args.output, args.start, args.end, args.as_of, area=args.area,
                registry_snapshot_utc=args.registry_snapshot_utc,
                verified_registry_update_times=args.verified_registry_update_times,
                revision_months=args.outage_revision_month,
            )
        except (OSError, ValueError, KeyError) as error:
            unit_availability.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "forecast-grid-check":
        try:
            summary = run_forecast_grid_check(
                args.forecast_dir, args.grid_dir, args.output, start=args.start, end_exclusive=args.end,
                hvdc_ratings=args.hvdc_ratings,
            )
        except (OSError, ValueError, KeyError) as error:
            forecast_grid.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "forecast-archive":
        try:
            summary = run_forecast_archive(args.calendar, args.output)
        except (OSError, ValueError, KeyError) as error:
            forecast_archive.exit(1, f"{error}\n")
        print(json.dumps({key: value for key, value in summary.items() if key != "daily"}, indent=2))
    elif args.command == "entsoe-import":
        try:
            summary = import_entsoe_exports(
                args.input, args.output, kind=args.kind, area=args.area, area_code=args.area_code,
                verified_update_times=args.verified_update_times, snapshot_utc=args.snapshot_utc,
                price_sequence=args.price_sequence, allow_coarser_prices=args.allow_coarser_prices,
            )
        except (OSError, ValueError) as error:
            entsoe_import.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command in ("de-lu-capture", "de-lu-capture-audit"):
        from euroenergy import prospective_prices
        online = args.command == "de-lu-capture"
        selected = capture if online else audit_prices
        try:
            if online:
                result = prospective_prices.capture_prices(args.archive, args.delivery_date)
            else:
                result = prospective_prices.audit_prices(args.archive, args.from_date, args.through_date, args.output,
                                                          as_of_utc=args.as_of_utc)
        except (OSError, KeyError, TypeError, ValueError) as error:
            selected.exit(1, f"{error}\n")
        print(json.dumps(result, indent=2))
        if result.get("issues") or result.get("missing_final_paired_dates"):
            selected.exit(1)
    elif args.command == "entsoe-price-snapshots":
        try:
            summary = import_price_snapshots(
                args.manifest, args.output, args.start, args.end, area=args.area,
                sequence=args.price_sequence, area_code=args.area_code,
            )
        except (OSError, ValueError) as error:
            entsoe_snapshots.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "smard-prices":
        try:
            summary = import_smard_prices(args.input, args.output)
        except (OSError, ValueError, KeyError) as error:
            smard_import.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "forecast-preflight":
        try:
            summary = run_forecast_preflight(
                args.calendar, args.actual_revisions, args.output, args.start, args.end,
                area=args.area, min_lead_minutes=args.min_lead_minutes, evaluation_path=args.evaluation_prices,
                feature_archive=args.feature_archive,
                selection_start=args.selection_start, holdout_start=args.holdout_start,
                operator_evidence=args.operator_evidence, forecasts=args.forecasts,
            )
        except (OSError, ValueError, KeyError) as error:
            forecast_preflight.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
        if not summary["ready"]:
            forecast_preflight.exit(1)
    elif args.command == "forecast-benchmark":
        try:
            summary = run_forecast_benchmark(args.forecasts, args.actual_revisions, args.output,
                                             args.holdout_start, args.holdout_end, candidate=args.candidate,
                                             borders=args.borders, commercial=args.commercial,
                                             feature_archive=args.feature_archive, training_start=args.training_start,
                                             required_area=args.required_area, min_lead_minutes=args.min_lead_minutes,
                                             market_timezone=args.market_timezone, selection_start=args.selection_start,
                                             evaluation_path=args.evaluation_prices,
                                             persistence_weather_features=args.persistence_weather_features,
                                             boosted_weather_residual=args.boosted_weather_residual,
                                             weather_price_blend=args.weather_price_blend,
                                             weather_analog_price=args.weather_analog_price,
                                             weather_analog_holidays=args.weather_analog_holiday,
                                             release_preflight=args.release_preflight)
        except (OSError, ValueError, KeyError) as error:
            benchmark.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "forecast-development":
        try:
            summary = run_de_lu_development(args.archive_root, args.evaluation_prices, args.output,
                                            include_outages=args.include_outages, walk_forward=args.walk_forward,
                                            revision_months=args.outage_revision_month,
                                            include_merit_order=args.include_merit_order,
                                            feature_archive=args.feature_archive, price_sequence=args.price_sequence,
                                            price_revisions=args.price_revisions,
                                            merit_calibration_end=args.merit_calibration_end)
        except (OSError, ValueError, KeyError) as error:
            development.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "forecast-weather-gfs":
        try:
            summary = archive_gfs_weather(args.archive_root, args.output, args.start, args.end, workers=args.workers)
        except (OSError, ValueError, KeyError) as error:
            forecast_weather.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
        if summary["issues"]:
            forecast_weather.exit(1)
    elif args.command == "swiss-grid-replay":
        try:
            summary = run_swiss_grid_replay(
                args.data, args.replay_dir, args.schedules, args.metered, args.output, resolution=args.resolution,
                workers=args.workers, start=args.start, end=args.end, redispatch_days=args.redispatch_day,
                network_scope=args.network_scope, swiss_cantons=args.swiss_cantons, canton_component=args.canton_component,
                anchor_swiss_schedules=args.anchor_swiss_schedules,
                anchor_redispatch_allowance_pct=args.anchor_redispatch_allowance_pct,
                ac_rating_factor=args.ac_rating_factor, hvdc_links=args.hvdc_links,
            )
        except (OSError, ValueError) as error:
            swiss_grid.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "swiss-grid-compare":
        try:
            if args.regional is not None:
                summary = compare_swiss_grid_scopes(args.regional, args.europe, args.output)
            elif args.uniform_europe is not None:
                summary = compare_swiss_grid_allocations(args.uniform_europe, args.europe, args.output)
            elif args.baseline_ac_ratings is not None:
                summary = compare_swiss_ac_ratings(args.baseline_ac_ratings, args.europe, args.output)
            else:
                summary = compare_swiss_grid_anchors(args.unanchored_europe, args.europe, args.output)
        except (OSError, ValueError) as error:
            grid_scopes.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "scorecard":
        print(json.dumps(run_scorecard(
            args.data, args.replay_dir, args.source_start, args.source_end, border_spreads=args.border_spreads,
        ), indent=2))
    elif args.command == "site-comparison":
        try:
            battery = Battery(
                args.battery_power_mw, args.battery_energy_mwh, args.charge_efficiency,
                args.discharge_efficiency, args.discharge_cost_eur_per_mwh,
            )
            summary = run_site_comparison(
                args.replay_dir, args.profiles, args.output, args.zone, args.start, args.end, battery,
            )
        except (OSError, ValueError) as error:
            sites.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "transfer-audit":
        try:
            summary = run_transfer_audit(args.reference, args.experiment, args.output)
        except ValueError as error:
            transfer_audit.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "montenegro-schedule-audit":
        try:
            summary = run_montenegro_schedule_audit(
                args.replay_dir, args.market_data, args.output, official_cache=args.official_cache,
                fetch=args.fetch_official,
            )
        except (OSError, ValueError, KeyError) as error:
            montenegro.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "hvdc-grid-replay":
        try:
            summary = run_hvdc_grid_replay(
                args.replay_dir, args.grid_dir, args.branch, args.start, args.end, args.output,
                hvdc_ratings=args.hvdc_ratings, workers=args.workers,
                headroom_area=args.headroom_area, headroom_fraction=args.headroom_fraction,
                dayahead_xml=args.dayahead_xml, entsoe_zones=args.entsoe_zones,
            )
        except (OSError, ValueError, KeyError) as error:
            hvdc.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "hvdc-metered-compare":
        try:
            summary = compare_hvdc_metered(
                args.grid_replay, args.forward_xml, args.reverse_xml, args.output, entsoe_zones=args.entsoe_zones,
            )
        except (OSError, ValueError, KeyError) as error:
            hvdc_metered.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "elia-grid-replay":
        try:
            summary = run_elia_grid_replay(
                args.replay_dir, args.grid_dir, args.metered, args.day_ahead, args.start, args.end, args.output,
                workers=args.workers, day_ahead_guidance_pct=args.day_ahead_guidance_pct,
            )
        except (OSError, ValueError, KeyError) as error:
            elia.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command in ("tyndp-reference", "tyndp-weather"):
        source_import, run_import = (tyndp, import_tyndp_reference) if args.command == "tyndp-reference" else (
            tyndp_weather, import_tyndp_weather,
        )
        try:
            options = ({"prosumer_loads": args.prosumer_loads, "source_demand": args.source_prosumer_and_ev}
                       if args.command == "tyndp-reference" else {})
            summary = run_import(args.archive_root, args.output, args.year, args.weather, **options)
        except (OSError, ValueError, KeyError) as error:
            source_import.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "tyndp-supply":
        try:
            summary = import_tyndp_supply(args.archive_root, args.output, args.year, weather=args.weather)
        except (OSError, ValueError, KeyError) as error:
            tyndp_supply.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "tyndp-commodity-audit":
        try:
            summary = audit_tyndp_commodities(args.archive_root, args.output, supply_root=args.supply_root)
        except (OSError, ValueError, KeyError) as error:
            tyndp_costs.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "the-gas-prices":
        try:
            manifest = args.manifest or archive_the_gas_prices(args.archive_root, args.start, args.end)
            summary = import_the_gas_prices(manifest, args.output, args.start, args.end, as_of=args.as_of)
        except (OSError, ValueError, KeyError) as error:
            the_gas.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "tyndp-scenario":
        try:
            summary = build_tyndp_scenario(args.reference_root, args.output, args.years,
                                           eraa_hydro_archive=args.eraa_hydro_archive,
                                           eraa_bridge=args.eraa_bridge, conditioned=args.condition_on_nt_plus,
                                           hourly_root=args.hourly_root, weekly_checkpoints=args.weekly_reservoir_checkpoints,
                                           daily_demand_response=args.daily_demand_response,
                                           weighted_daily_demand_response=args.weighted_daily_demand_response,
                                           weather_scenarios=args.weather, source_demand=args.source_prosumer_and_ev)
        except (OSError, ValueError, KeyError) as error:
            tyndp_case.exit(1, f"{error}\n")
        print(json.dumps({key: value for key, value in summary.items() if key != "annual_inputs"}, indent=2))
    elif args.command == "tyndp-hydrogen-scenario":
        try:
            summary = build_tyndp_hydrogen_scenario(args.inputs, args.archive_root, args.output, args.year, args.weather,
                                                   dedicated_factors=args.dedicated_factors, synthetic_fuels=args.synthetic_fuels,
                                                   hybrid_heat=args.hybrid_heat)
        except (OSError, ValueError, KeyError) as error:
            hydrogen_case.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "tyndp-prosumer-scenario":
        try:
            summary = build_tyndp_prosumer_scenario(
                args.inputs, args.reference, args.archive_root, args.output, args.year, args.weather,
            )
        except (OSError, ValueError, KeyError) as error:
            prosumer_case.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "tyndp-hourly":
        try:
            summary = import_tyndp_hourly(args.archive, args.output, args.year, weather=args.weather)
        except (OSError, ValueError, KeyError) as error:
            tyndp_hourly.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "tyndp-kpi":
        try:
            summary = compare_tyndp_kpis(args.scenario_dir, args.inputs, args.workbook, args.year, args.output,
                                         hourly_reference=args.hourly_reference, overlap_only=args.overlap_only,
                                         price_error_breakdown=args.price_error_breakdown, start=args.start, end=args.end,
                                         weather=args.weather)
        except (OSError, ValueError, KeyError) as error:
            tyndp_kpi.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "eraa-anchor":
        try:
            summary = import_eraa_anchor(args.archive_root, args.output, args.year)
        except (OSError, ValueError, KeyError) as error:
            eraa.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "jao-import":
        try:
            summary = import_jao_final(args.input, args.output, captured_at_utc=args.captured_at_utc,
                                       hourly_capacity=args.hourly_capacity,
                                       publication_monitoring=args.publication_monitoring)
        except (OSError, ValueError, KeyError) as error:
            jao.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "flow-based-audit":
        try:
            summary = run_flow_based_audit(
                args.domain, args.positions, args.output, args.start, args.end, tolerance_mw=args.tolerance_mw,
            )
        except (OSError, ValueError) as error:
            flow_audit.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    elif args.command == "scarcity-audit":
        summary = run_scarcity_audit(args.data, args.replay_dir, args.source_start, args.source_end, args.areas)
        print(json.dumps(summary, indent=2))
    elif args.command == "swiss-schedule-audit":
        print(json.dumps(run_swiss_schedule_audit(args.swissgrid_csv, args.replay_dir), indent=2))
    elif args.command == "swiss-balance-audit":
        summary = run_swiss_balance_audit(args.data, args.replay_dir, args.source_start, args.source_end, args.swissgrid_xlsx)
        print(json.dumps(summary, indent=2))
    elif args.command == "swiss-input-sensitivity":
        print(json.dumps(run_swiss_input_sensitivity(args.replay_dir), indent=2))
    elif args.command == "swiss-price-data":
        try:
            summary = acquire_swiss_price_data(args.data, args.start, args.end)
        except ValueError as error:
            forecast_data.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
        if summary["status"] != "available":
            forecast_data.exit(1)
    elif args.command == "swiss-price-forecast":
        try:
            summary = run_swiss_price_forecast(
                args.archive, args.output, args.train_start, args.holdout_start, args.holdout_end,
                train_end=args.train_end,
            )
        except ValueError as error:
            forecast.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
    else:
        try:
            summary = run_swiss_dayahead_audit(args.replay_dir, args.cache_dir, offline=args.offline)
        except ValueError as error:
            dayahead.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
