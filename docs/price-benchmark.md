# Day-ahead price benchmark

This benchmark tests how closely the structural market model reconstructs observed day-ahead prices from 23 to 29 March 2026 UTC. It compares the model with two benchmarks based on observed market prices from earlier delivery days. Run the benchmark after downloading the historical archive and running the replay.

```bash
python -m euroenergy download
python -m euroenergy replay
python -m euroenergy scorecard
```

The scorecard writes `price_scorecard.csv` and `price_scorecard.json` into the replay directory. The CSV has one row per model and zone, plus pooled results. The JSON records the evaluation window, source manifest checksum, matched zones and pooled metrics. For a replay in another directory or with a different source window, pass `--replay-dir`, `--source-start`, and `--source-end` as applicable.

## Comparison method

- Previous-day and previous-week persistence use the observed price at the same local clock time one or seven calendar days earlier. Missing or ambiguous reference slots are unavailable. Daylight-saving transitions use the local clock, while quarter-hour identity is tracked in UTC.
- All methods use the same pairs. A pair needs an observed price for the exact market geography, a finite structural estimate, both persistence estimates and a market interval without diagnostic supply or absorption. National or partial-area proxies are excluded.
- The pooled metrics weight each matched zone and quarter-hour equally. When a source publishes a coarser native period, its price applies to every quarter-hour within that period. The export records the source's native resolution by zone.
- The model uses realized load and renewable production and may use observed cross-market schedules at the boundary. The comparison measures historical reconstruction on a single week. An ahead-of-auction forecasting study would require time-stamped input forecasts and a larger chronological holdout.

## Reference results

Mean absolute error in EUR/MWh. Each row compares the methods on identical intervals.

| Area | Structural reconstruction | Previous day | Previous week |
| --- | ---: | ---: | ---: |
| All 22 matched zones | 64.48 | 35.51 | **33.42** |
| Spain | 60.40 | **16.24** | 21.93 |
| Portugal | 60.36 | **16.02** | 22.15 |
| France | 33.87 | 46.10 | **33.28** |

The comparison retained 14,564 zone-interval pairs and excluded 220 diagnostic pairs in the matched geography. Both persistence references were available for all retained pairs. Weekly persistence had the lowest mean absolute error in 14 zones, daily persistence in six, and the structural reconstruction in two.

The reconstruction missed all 577 observed negative-price pairs. Daily persistence identified 376 and weekly persistence identified 209. The structural model also reached its load-shortage price in some areas. These results identify two targets for the next experiment: test better supply availability and boundary capacity assumptions for scarcity intervals, and test offer behaviour in negative-price intervals. Keep the two persistence benchmarks in the evaluation.

See the [offer and capacity sensitivity study](offer-sensitivity.md) for the first tests of those mechanisms.

## Cross-border price spreads

```bash
python -m euroenergy scorecard --border-spreads
python -m euroenergy replay --offer-case swiss_nuclear_restart --output outputs/swiss-nuclear-restart
python -m euroenergy scorecard --replay-dir outputs/swiss-nuclear-restart --border-spreads
```

The optional scorecard subtracts the destination price from the origin price for each border in the market replay. It requires observed prices at both modelled geographies and compares reconstruction, daily persistence, weekly persistence and a zero-spread baseline. Each border uses the coarser of its two native price intervals. A period is scored only when every quarter-hour is eligible for all methods at both endpoints. Direction accuracy is measured on observed spreads larger than EUR 1/MWh in absolute value. An estimated spread within EUR 1/MWh counts as no price separation.

The CSV `border_spread_scorecard.csv` records errors, direction accuracy and sample sizes by border and method. The JSON `border_spread_scorecard.json` records the source manifest, the sign convention and why borders were excluded.

The reference replay matched 34 of 69 borders. The remaining 35 lacked an eligible price series at one or both endpoints. The table shows the median of the individual border MAEs in EUR/MWh.

| Exchange treatment in replay | Borders | Reconstruction | Previous day | Previous week | Zero spread |
| --- | ---: | ---: | ---: | ---: | ---: |
| Optimized | 26 | 14.51 | 19.61 | 17.43 | **14.41** |
| Fixed | 8 | 65.88 | 39.11 | 34.00 | **33.29** |

On borders with optimized exchanges, the reconstruction identified the higher-priced side in 11.8% of the 9,772 separated periods. Weekly persistence identified it in 54.0%. Weekly persistence was better at identifying the higher-priced side despite its larger median MAE.

The Swiss nuclear-restart case reduced spread MAE on all three scored Swiss borders. Both runs used the same 164 hourly periods on each border. The table compares the restart case with the reference reconstruction and the lowest-error simple benchmark on each border.

| Border | Reference | Swiss nuclear restart | Best simple benchmark |
| --- | ---: | ---: | ---: |
| Austria–Switzerland | 377.75 | 239.66 | **22.44** (zero spread) |
| Switzerland–Germany/Luxembourg | 396.79 | 259.90 | **38.89** (previous week) |
| Switzerland–France | 400.76 | 264.01 | **38.49** (previous week) |

The restart case identified the higher-priced side less often than the reference case on each of these borders. Switzerland–Italy lacked a same-area Italian price in the replay. These one-week reconstruction results measure wholesale price differences. Validation of physical congestion requires grid observations.

See the [transfer limit sensitivity](transfer-sensitivity.md) for a paired test of why the model misses separation on optimized borders.
