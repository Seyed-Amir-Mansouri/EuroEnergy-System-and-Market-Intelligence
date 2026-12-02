# Swiss price forecast benchmark

## Short-term goal

Test whether load and generation availability estimates improve on previous-week price persistence. Fit on 23–26 March and score all methods on the same hourly intervals from 30 March through 5 April 2026 UTC. This week follows the March replay. It requires an archive covering the training history and the full test window.

## Methods

- Previous-day and previous-week persistence use the published price from the same Swiss local clock slot. The price-only model corrects the previous-week price with a fixed ridge regression on the difference between the two lagged prices.
- The fundamentals model adds estimated Swiss load and generation availability. It uses load and variable generation from the same local hour two days earlier. For dispatchable technologies it sums the individual output peaks from four complete local days ending two days before delivery, with the replay's 10% margin. This is a proxy for available capacity.
- Both regressions fit only on training hours, with the same fixed penalty. The fit remains fixed during scoring. Lagged prices can use prices published earlier in the test window. The inputs have no publication-vintage metadata, so this is a chronological replay rather than a reconstruction of archived auction-time snapshots.
- The audit requires observed prices throughout the requested holdout. It excludes hours that lack a common feature or lag, including local clock slots missing after the spring time change, and reports the number excluded. Error metrics use the resulting identical hourly sample.

## Development check

The available March archive covers 96 training hours from 23–26 March and 72 test hours from 27–29 March UTC. These dates are inside the previously investigated March replay. The development result therefore provides a check of the pipeline and an indication of performance on this sample.

| Model | Mean absolute error (EUR/MWh) | Root mean square error (EUR/MWh) |
| --- | ---: | ---: |
| Previous week | 18.60 | 23.31 |
| Previous day | 24.42 | 34.97 |
| Price-only regression | 18.07 | 22.81 |
| Price and fundamentals regression | 19.27 | 24.01 |

The estimated load and capacity did not improve on either the previous-week benchmark or the price-only regression. There is no independent-week result yet. The local archive lacks 167 of 168 required price observations, and retrieval of the extended archive from the public feed failed in this workspace. The benchmark stopped before scoring that window.

## Reproduce

```bash
python -m euroenergy swiss-price-forecast --archive data/market/2026-03-16T0000Z_2026-03-30T0000Z --train-start 2026-03-23T00:00Z --holdout-start 2026-03-27T00:00Z --holdout-end 2026-03-30T00:00Z --output outputs/swiss-price-forecast-development
```

For the independent week, fetch the two Swiss files and run the benchmark with the original training dates.

```bash
python -m euroenergy swiss-price-data --start 2026-03-16T00:00Z --end 2026-04-06T00:00Z
python -m euroenergy swiss-price-forecast --archive data/market/2026-03-16T0000Z_2026-04-06T0000Z --train-start 2026-03-23T00:00Z --train-end 2026-03-27T00:00Z --holdout-start 2026-03-30T00:00Z --holdout-end 2026-04-06T00:00Z --output outputs/swiss-price-forecast-holdout
```

The download command reports price coverage and hourly coverage by power series, along with the source checksums. It reuses any files already present for the requested period. If a cached file is incomplete, use a fresh directory with `--data` and point `--archive` to the new path. [Energy-Charts API](https://api.energy-charts.info/)

The forecast command writes `swiss_price_forecast.csv` with matched hourly forecasts and `swiss_price_forecast.json` with errors, coverage and source checksums.
