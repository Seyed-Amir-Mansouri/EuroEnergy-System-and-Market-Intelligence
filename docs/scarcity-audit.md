# Scarcity audit for Switzerland and Montenegro

The 23–29 March 2026 UTC reference replay produced all 71 of its matched scarcity prices in Switzerland and Montenegro. At these prices the model penalizes unmet demand at EUR 4,000/MWh. Every corridor touching either area had a fixed schedule from the archived commercial exchange series.

## Findings

| Area | Modelled scarcity pairs | Shortfall disappears with positive fixed net exports removed | Shortfall disappears with reported generation as a capacity floor | Shortfall disappears with both adjustments |
| --- | ---: | ---: | ---: | ---: |
| Switzerland | 59 | 55 | 23 | 59 |
| Montenegro | 12 | 12 | 0 | 12 |
| Total | 71 | 67 | 23 | 71 |

The audit reproduced the exported shortage directly as `max(0, demand + net exports − available generation)`. The export test removes positive fixed **net** exports for the area and preserves any net imports. It holds all other inputs fixed. The resulting 67 resolved pairs show where the original offer stack could serve domestic load but could not also cover the export schedule. The test is a local balance calculation. It does not re-clear neighbouring markets or propose cancelling actual exports.

Archived Swiss nuclear generation exceeded the offer cap by more than 1 MW in 51 of the 59 Swiss scarcity pairs, with a maximum gap of 833 MW. Montenegro had no generation observations above its modeled fuel caps in any of the 12 scarcity pairs. In the capacity test, each fuel's cap is raised to at least its reported output where a matched observation exists. This uses realized generation as a hindsight bound and does not establish available capacity before the auction.

Gösgen resumed generation on 23 March at 13:00 local time, after the 16–22 March calibration window the model used to estimate Swiss nuclear capacity. The operator reported that the plant would ramp to full power over the following days. This identifies a capacity change the static proxy could not represent. [Gösgen operator announcement](https://www.kkg.ch/de/uns/medienmitteilungen/kkg-stromproduktion-aufgenommen-755.html)

## Replay with time-varying Swiss nuclear capacity

The `swiss_nuclear_restart` case keeps the reference Swiss nuclear capacity at 1,753.73 MW before Gösgen returned. It adds a gradual recovery to Gösgen's 1,010 MW net rating after 12:00 UTC on 23 March. The recovery uses a linear ramp of 60.40 hours. The ramp and subsequent plateau integrate to the operator's reported 173,520 MWh net output through the end of March in Swiss local time. Each market interval uses the mean capacity across that quarter-hour. The source reports the restart and monthly production. The profile between those observations is a model assumption informed by hindsight. [Gösgen March operating report](https://www.kkg.ch/de/uns/medienmitteilungen/betriebsverlauf-maerz-756.html) · [Swiss Federal Office of Energy unit rating](https://api3.geo.admin.ch/rest/services/api/MapServer/ch.bfe.kernkraftwerke/2/extendedHtmlPopup?lang=en) · [ENSI outage and restart record](https://ensi.admin.ch/de/2026/03/23/ensi-erteilt-dem-kkw-goesgen-die-freigabe-zum-wiederanfahren/)

| Metric for 23–29 March 2026 UTC | Reference | Gösgen recovery |
| --- | ---: | ---: |
| Swiss scarcity intervals | 59 | 35 |
| Swiss modelled unmet demand (MWh) | 8,766 | 4,764 |
| Swiss day-ahead price MAE (EUR/MWh) | 382.09 | 248.12 |
| Montenegro scarcity intervals | 12 | 12 |
| Pooled day-ahead price MAE (EUR/MWh) | 64.48 | 58.39 |

Both cases use the same 14,564 matched price pairs and all 17,472 fixed schedule rows are identical. The Swiss count after the restart fell from 51 to 27. The eight pre-restart scarcity intervals were unaffected. Swiss price error still exceeded weekly persistence at 15.79 EUR/MWh.

All 35 remaining Swiss shortfalls disappear in the local balance calculation if positive fixed net exports are removed. A second check raises the ramp case's fuel capacity to observed generation where it was higher and holds the flows fixed. This resolves only one additional Swiss shortfall.

## Comparison with Swissgrid schedules

The Swissgrid 2026 CSV supplied all four border schedules for each of the 672 study quarter-hours. The audit converts Swiss local timestamps to UTC and orients both sources so that positive values are Swiss exports. It checks the sum of the four borders against Swissgrid's published net position. Swissgrid describes the series as intraday commercial schedules. [Swissgrid cross-border data](https://www.swissgrid.ch/en/home/operation/grid-data/cross-border-load-flows.html)

| Swiss border | Mean absolute difference (MW) | Maximum absolute difference (MW) | Intervals above 1 MW |
| --- | ---: | ---: | ---: |
| Austria | 0.11 | 0.50 | 0 |
| Germany | 0.07 | 0.50 | 0 |
| France | 32.66 | 1,700 | 20 |
| Italy | 0.03 | 0.50 | 0 |

Swissgrid shows lower imports from France in all 20 material differences. The Swiss and French reporters in the archived exchange source report the same values for those intervals after sign conversion. Four of the differences fall in the 35 original shortfall intervals. They increase Swiss net exports by approximately 500 MW each.

Holding Swiss demand and available generation fixed, the Swissgrid schedules leave the same 35 shortfall intervals among 662 non-diagnostic quarter-hours. Total modelled unmet demand rises from 4,764 to 5,263 MWh. The comparison evaluates the Swiss balance with the published schedules. A full market re-clear would also change the neighbouring balances.

## Metered power balance

Swissgrid's 2026 energy-statistics workbook supplies total Swiss control-block consumption, metered generation fed into the network and cross-border exchange, each in quarter-hour kWh. The audit converts those quantities to average MW and uses the workbook's own directional exchange columns to form its net export. Total consumption includes pumped storage, plant own-use and grid losses. The Swiss control block includes Liechtenstein and small areas across the Swiss border, so its coverage differs from national boundaries. [Swissgrid production and consumption](https://www.swissgrid.ch/en/home/operation/grid-data/generation.html) · [Swiss control-block data](https://www.swissgrid.ch/de/home/customers/topics/energy-data-ch)

The other balance combines the archived hourly load, archived generation summed by fuel, and the fixed commercial net exports used by the replay. The residual is consumption plus net exports minus generation. Both balances cover all 672 replay quarter-hours.

| Measure (MW) | Full week | 35 non-diagnostic shortfall intervals |
| --- | ---: | ---: |
| Archived balance mean absolute residual | 952.5 | 1,556.0 |
| Swissgrid workbook mean absolute residual | 4.3 | 3.4 |
| Swissgrid generation minus archived generation, mean | -337.9 | +1,334.0 |
| Archived load minus Swissgrid total consumption, mean | +698.3 | +277.9 |

In the shortfall intervals, Swissgrid reports substantially more generation than the archived fuel totals. Over the full week the gap reverses on average. A uniform capacity uplift would miss that variation. The residual also reflects the use of commercial schedules with observed power and differences in temporal and geographic coverage. These comparisons do not attribute the generation gap to an individual fuel or establish the availability known at auction time.

## Demand and generation sensitivity

The sensitivity evaluates the Gösgen recovery replay over 662 common quarter-hours after excluding 10 diagnostic intervals. Within each set of schedules, it holds net exports fixed and recomputes the Swiss balance with the original inputs, Swissgrid metered total consumption, and a floor equal to metered generation. The floor only raises the market capacity proxy where observed generation exceeded it, in 26 intervals.

| Load and generation inputs | Archived schedules, shortfalls | Archived schedules, unmet MWh | Swissgrid intraday, shortfalls | Swissgrid intraday, unmet MWh |
| --- | ---: | ---: | ---: | ---: |
| Recovery replay | 35 | 4,764 | 35 | 5,263 |
| Metered load | 24 | 3,233 | 27 | 3,295 |
| Metered generation floor | 27 | 1,786 | 27 | 2,285 |
| Both metered inputs | 8 | 30 | 10 | 39 |

The two domestic input changes remove more than 99% of modelled unmet energy under either schedule source. They introduce no new shortfall intervals in this sample. The generation floor uses realized output after delivery and does not change any fuel-specific offers. This local balance sensitivity establishes the importance of consistent Swiss input coverage. It does not re-clear neighbouring markets or validate a day-ahead forecast.

## Day-ahead schedule comparison

The day-ahead audit requests ENTSO-E scheduled commercial exchanges (`A09`, contract `A01`) in both directions for each Swiss border. It uses Italy North for the Italian boundary. ENTSO-E defines this horizon as the schedules through the day-ahead nomination cut-off, including earlier nominations. [ENTSO-E Scheduled Commercial Exchanges](https://transparencyplatform.zendesk.com/hc/en-us/articles/16583853635092-Scheduled-Commercial-Exchanges-12-1-F)

The command caches eight directional XML responses under `data/raw/entsoe/swiss-dayahead/`, grouped by replay window. It maps hourly and half-hourly quantities to the quarter-hours within their published periods and keeps missing data blank. It compares Swiss net exports and recalculates the Swiss shortfall with the replay's demand and supply assumptions. Complete comparisons require both directions at all four borders. The reports record the source hashes and use the `entsoe_dayahead_` prefix.

The live API connection failed from this workspace. The import and comparison have been verified with synthetic directional schedules. The effect on the 35 historical residual shortfalls remains open pending official day-ahead responses.

## Short-term goal — chronological Swiss input benchmark

The goal is to compare two Swiss domestic input cases on the same March replay, verify that they exclude delivery-day measurements, and check whether either case beats price persistence. This is a Swiss input experiment with archived trade schedules and other market areas held fixed.

`swiss_lagged_inputs` uses the same local quarter-hour from the previous week for Swiss load and for generation technologies previously driven by realized output. Dispatchable capacity remains a peak-plus-10% proxy. The Swiss peak uses archive intervals that ended at least one hour before the first Swiss auction cutoff. The test uses an 11:00 Swiss local cutoff on the day before delivery. [EPEX SPOT trading brochure](https://www.epexspot.com/sites/default/files/2024-02/Trading%20brochure%202024.pdf)

`swiss_lagged_inputs_restart_notice` uses the same inputs and applies the published Gösgen restart notice only after it would have been visible at the auction cutoff. The notice appeared at 16:10 Swiss time on 23 March, so the first eligible delivery day is 25 March. The ramp is a fixed 72-hour assumption based on the announcement's broad timing. It uses no realized monthly generation. [Gösgen operator notice](https://www.kkg.ch/de/uns/medienmitteilungen/kkg-stromproduktion-aufgenommen-755.html)

Swiss prices in March were hourly. The scorecard now reports native-period MAE by zone as well as quarter-hour MAE. Native scores average the simulated quarter-hour prices within each complete observation period, then compute the error. This gives 164 common Swiss hours. Shortfalls use the 662 matched quarter-hours. [EPEX SPOT Swiss auction product change](https://www.epexspot.com/sites/default/files/download_center_files/2026-11-05_EPEXSPOT_Press%20Release_Swiss%2015MTU_final_1.pdf)

| Swiss case | Shortfall intervals | Modelled unmet demand (MWh) | Hourly price MAE (EUR/MWh) |
| --- | ---: | ---: | ---: |
| Original replay | 59 | 8,766 | 384.86 |
| Gösgen recovery fitted to reported monthly output | 35 | 4,764 | 249.99 |
| Previous-week Swiss inputs and pre-auction capacity | 39 | 8,046 | 275.63 |
| Previous-week inputs plus published restart notice | 35 | 6,265 | 256.92 |
| Previous-day price persistence | — | — | 22.86 |
| Previous-week price persistence | — | — | 15.72 |

The notice reduced unmet energy by about 22% within the chronological pair. Previous-week price persistence still led. The Swiss load proxy had a 595 MW mean absolute error against the archived Swiss load. All 17,472 replay rows with a fixed trade schedule were identical across the four structural cases. Archive revision timestamps are unavailable, so the test verifies the ordering of delivery times and the restart publication time. It does not reconstruct the full set of information available before each auction. Keep the two cases as experiments and use the persistence results as the benchmark for the next forecasting goal.

The [Swiss price forecast benchmark](swiss-price-forecast.md) tests whether the load and availability estimates add predictive value to price persistence.

## Reproduce the audit

Generate the [reference replay](replay.md), then run the audit against its default output directory.

```bash
python -m euroenergy scarcity-audit --areas CH ME
```

Use `--replay-dir` for another reference output. The command writes `scarcity_audit.csv` with interval-level capacity, exports and counterfactual shortfalls, plus `scarcity_audit.json` with the counts. It excludes intervals flagged for unmodelled supply or absorption and records the number of matched country-fuel generation observations for each interval.

Run the recovery case against the same archive with these commands.

```bash
python -m euroenergy replay --offer-case swiss_nuclear_restart --output outputs/swiss-nuclear-restart
python -m euroenergy scorecard --replay-dir outputs/swiss-nuclear-restart
python -m euroenergy scarcity-audit --replay-dir outputs/swiss-nuclear-restart --areas CH ME
```

Download the Swissgrid 2026 CSV from the source above and run the schedule comparison against the same recovery replay.

```bash
python -m euroenergy swiss-schedule-audit --swissgrid-csv data/raw/swissgrid/Grenzfluesse-2026.csv
```

The command writes `swissgrid_schedule_audit.json`, `swissgrid_border_comparison.csv` and `swissgrid_shortfall_comparison.csv` under the replay directory. The JSON includes the SHA-256 checksum of the source CSV. The two CSVs retain the interval-level comparisons, including unpaired and diagnostic rows.

Download the Swissgrid 2026 energy-statistics workbook and run the balance audit against the same recovery replay.

```bash
python -m pip install -e ".[metered]"
python -m euroenergy swiss-balance-audit --swissgrid-xlsx data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx
```

The command writes `swissgrid_balance_audit.json` with the source checksums and statistics, and `swissgrid_balance_comparison.csv` with the interval-level inputs and residuals.

After both Swissgrid audits have run on the same recovery replay, run the domestic input sensitivity.

```bash
python -m euroenergy swiss-input-sensitivity
```

It writes `swiss_input_sensitivity.json` and `swiss_input_sensitivity.csv` in the replay directory. The JSON includes source report hashes, coverage and shortfalls introduced or removed by each case. The CSV contains the matched quarter-hours for all eight cases.

On a connection that can reach the ENTSO-E API, set `ENTSOE_API_KEY` in the environment and run the day-ahead audit.

```bash
python -m euroenergy swiss-dayahead-audit
```

Add `--offline` to use only cached official responses. Use `--replay-dir` when the recovery replay is stored elsewhere.

Reproduce the two chronological Swiss input cases and read the Swiss row with `model=reconstruction` in each `price_scorecard.csv`.

```bash
python -m euroenergy replay --offer-case swiss_lagged_inputs --output outputs/swiss_lagged_inputs
python -m euroenergy scorecard --replay-dir outputs/swiss_lagged_inputs
python -m euroenergy replay --offer-case swiss_lagged_inputs_restart_notice --output outputs/swiss_lagged_inputs_restart_notice
python -m euroenergy scorecard --replay-dir outputs/swiss_lagged_inputs_restart_notice
```
