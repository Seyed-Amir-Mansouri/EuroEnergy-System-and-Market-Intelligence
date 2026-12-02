# Pre-auction day-ahead forecast

The `day-ahead-forecast` command clears a declared market from the inputs available at a single information cutoff. For each delivery quarter-hour and each declared area, offer, and corridor, it selects the latest input available at or before that cutoff. The cutoff must precede the auction close. Supply offer prices can change by interval.

The current command uses the capacity-limited zonal solver. It accepts a normalized local archive. Source adapters, official auction calendars, flow-based domains with publication vintages, and nodal replay on forecast dispatch are separate integration steps.

## Input archive

| File | Required fields |
| --- | --- |
| `market.json` | `available_at_utc`, `areas` (list of area IDs), `offers` (offer ID to area ID), and `corridors` (border ID to the ordered pair of endpoint areas) |
| `demand.csv` | `utc_start,available_at_utc,area,demand_mw` |
| `offers.csv` | `utc_start,available_at_utc,offer,available_mw,offer_eur_per_mwh` |
| `corridors.csv` | `utc_start,available_at_utc,border,lower_mw,upper_mw` |

Use explicit UTC timestamps and a delivery start and exclusive end on quarter-hour boundaries. For each input row, `available_at_utc` is the earliest time that exact value could be used, with source publication and input arrival times taken into account. Preserve native resolution and source provenance when preparing the archive. Keep realized observations and post-auction schedules in the evaluation archive. The CLI enforces the declared timestamps. Historical validity also depends on the source adapter recording the correct vintages and the operator providing the correct auction close.

Every declared entity needs an eligible row each quarter-hour, including explicit zero capacity or availability where appropriate. A market with no corridors uses an empty object in `market.json` and a header-only `corridors.csv`. A positive corridor flow means export from the first listed area to the second. Missing inputs and tied latest vintages cause the run to fail before any results are written.

```powershell
python -m euroenergy day-ahead-forecast --inputs data/local/forecast-inputs --as-of 2026-03-22T10:00Z --auction-close 2026-03-22T11:00Z --start 2026-03-22T23:00Z --end 2026-03-23T23:00Z --output outputs/day-ahead-forecast
```

The output contains zonal price and balance results, offer dispatch, corridor flows, and a summary with the cutoff, auction close, and hashes of the input files. CSVs preserve the timestamp of each selected input. The price file flags intervals with modeled unserved load or artificial balancing in any area.

Run `python -m pytest -q tests/test_day_ahead.py` to reproduce the offline price-separation example and the cutoff tests.
