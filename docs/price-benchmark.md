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
