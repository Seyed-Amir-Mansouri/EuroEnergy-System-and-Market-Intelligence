"""Command-line entry point for data acquisition and replay."""

import argparse
import json

from euroenergy.day_ahead import run_day_ahead_forecast
from euroenergy.entsoe_schedule import run_swiss_dayahead_audit
from euroenergy.example import example
from euroenergy.flow_based_audit import run_flow_based_audit
from euroenergy.grid_scope_audit import (
    compare_swiss_ac_ratings,
    compare_swiss_grid_allocations,
    compare_swiss_grid_anchors,
    compare_swiss_grid_scopes,
)
from euroenergy.history import OFFER_CASES, TRANSFER_CASES
from euroenergy.regional_grid import run_swiss_grid_replay
from euroenergy.replay import run_replay
from euroenergy.scarcity import run_scarcity_audit
from euroenergy.scorecard import run_scorecard
from euroenergy.site_comparison import Battery, run_site_comparison
from euroenergy.sources import acquire
from euroenergy.swiss_balance import run_swiss_balance_audit, run_swiss_input_sensitivity
from euroenergy.swiss_price import acquire_swiss_price_data, run_swiss_price_forecast
from euroenergy.swiss_schedule import run_swiss_schedule_audit
from euroenergy.transfer_audit import run_transfer_audit


SOURCE_START = "2026-03-16T00:00Z"
SOURCE_END = "2026-03-30T00:00Z"
REPLAY_START = "2026-03-23T00:00Z"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    download = commands.add_parser("download", help="Fetch grid and market inputs")
    replay = commands.add_parser("replay", help="Clear the market and replay a grid interval")
    day_ahead = commands.add_parser("day-ahead-forecast", help="Clear the market from pre-auction input vintages")
    swiss_grid = commands.add_parser("swiss-grid-replay", help="Replay the Swiss region and score four observed borders")
    grid_scopes = commands.add_parser("swiss-grid-compare", help="Compare Swiss border flow errors across grid setups")
    scorecard = commands.add_parser("scorecard", help="Compare reconstructed prices with persistence")
    sites = commands.add_parser("site-comparison", help="Compare solar and solar-plus-battery dispatch at candidate sites")
    transfer_audit = commands.add_parser("transfer-audit", help="Compare border outcomes from two replay transfer cases")
    flow_audit = commands.add_parser("flow-based-audit", help="Check net positions against normalized PTDF and margin inputs")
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
    replay.add_argument("--offer-case", choices=OFFER_CASES, default="reference")
    replay.add_argument("--transfer-case", choices=TRANSFER_CASES, default="symmetric_peak")
    replay.add_argument("--flow-based-domain", help="Normalized CSV of time-varying zonal PTDFs and remaining available margins")
    replay.add_argument("--alegro-limits", help="CSV of separate directional limits for ALEGrO and the rest of the BE–DE-LU border")
    replay.add_argument("--output", help="Results directory. Required for experimental market settings.")
    day_ahead.add_argument("--inputs", required=True, help="Directory containing the market and forecast inputs")
    day_ahead.add_argument("--as-of", required=True, help="UTC information cutoff before the auction")
    day_ahead.add_argument("--auction-close", required=True, help="UTC auction gate closure")
    day_ahead.add_argument("--start", required=True, help="First UTC delivery quarter-hour")
    day_ahead.add_argument("--end", required=True, help="Exclusive UTC delivery end")
    day_ahead.add_argument("--output", required=True)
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
    flow_audit.add_argument("--domain", required=True, help="Normalized flow-based domain CSV")
    flow_audit.add_argument("--positions", required=True, help="CSV with utc_start, area and net_position_mw columns")
    flow_audit.add_argument("--start", required=True)
    flow_audit.add_argument("--end", required=True, help="Exclusive audit end in UTC")
    flow_audit.add_argument("--output", required=True)
    flow_audit.add_argument("--tolerance-mw", type=float, default=1.0)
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
    elif args.command == "replay":
        experiment = (
            args.offer_case != "reference" or args.transfer_case != "symmetric_peak"
            or args.flow_based_domain or args.alegro_limits
        )
        if experiment and not args.output:
            replay.error("--output is required for experimental market settings")
        summary = run_replay(
            args.data, args.output or "outputs/europe-march-2026", args.source_start, args.source_end,
            args.start, args.end, args.grid_interval, offer_case=args.offer_case, transfer_case=args.transfer_case,
            flow_based_domain=args.flow_based_domain, alegro_limits=args.alegro_limits,
        )
        print(json.dumps(summary, indent=2))
    elif args.command == "day-ahead-forecast":
        try:
            summary = run_day_ahead_forecast(args.inputs, args.output, args.start, args.end, args.as_of,
                                             args.auction_close)
        except (OSError, ValueError) as error:
            day_ahead.exit(1, f"{error}\n")
        print(json.dumps(summary, indent=2))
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
