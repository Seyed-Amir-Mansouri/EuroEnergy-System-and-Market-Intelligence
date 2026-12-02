# Solar and battery site comparison

The site comparison runs solar-only and solar-plus-battery dispatch for at least two candidate connections in the same bidding zone. All candidates use the same observed day-ahead price series. Each site has its own solar availability, connection limits and energy-based grid charges.

## Inputs and run

Use the `price_comparison.csv` from a [historical replay](replay.md). The command uses finite observed prices for the exact bidding zone and preserves the source's native resolution in the summary.

Supply a separate CSV of site profiles with a record for every requested UTC quarter-hour and each site. This example shows the schema for one interval. A zero import limit disables grid charging.

```csv
utc_start,site,available_solar_mw,import_limit_mw,export_limit_mw,import_tariff_eur_per_mwh,export_tariff_eur_per_mwh
2026-03-23T12:00Z,Site A,8,0,3.2,8,6
2026-03-23T12:00Z,Site B,7.1,2.5,5,7,4
```

```bash
python -m euroenergy site-comparison --zone ES --profiles outputs/site-profiles.csv --start 2026-03-23T00:00Z --end 2026-03-30T00:00Z --battery-power-mw 2 --battery-energy-mwh 4 --output outputs/site-comparison
```

By default the battery has 95% charge efficiency, 95% discharge efficiency and a EUR 2/MWh discharge cost. The optimizer starts and finishes with an empty battery. It enforces solar availability, shared export capacity, battery power, stored energy and one direction at a time for battery operation and grid exchange.

## Interpretation

`site_dispatch.csv` records interval dispatch and cash-flow components. `site_comparison.csv` summarizes energy, operating margin and the capture price of solar sold directly. Battery discharge may include energy from grid charging. `site_comparison.json` records battery assumptions, price source attribution and input checksums.

This is a historical operating-margin benchmark with perfect price and solar foresight. It includes market sales, energy purchases, energy-based grid charges and the modeled discharge cost. Investment appraisal requires capital and fixed operating costs, contractual charges, and a representative range of market and production scenarios. Run sensitivity cases with the same prices and asset settings and change only the connection terms or site resource being tested.
