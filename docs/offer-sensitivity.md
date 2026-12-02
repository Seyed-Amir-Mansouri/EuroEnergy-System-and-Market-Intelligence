# Offer and capacity sensitivity

The reference replay missed all 577 observed negative-price zone-intervals and produced 71 prices at its EUR 4,000/MWh shortage penalty. Spain and Portugal accounted for 406 of the observed negative pairs. Switzerland and Montenegro accounted for all 71 modelled scarcity pairs. The experiment tests whether low-priced supply and the use of pre-replay output as a dispatchable capacity proxy explain these errors.

## Cases

| Replay case | Supply assumption |
| --- | --- |
| `reference` | One offer per fuel. Dispatchable capacity is the pre-replay generation peak plus 10%. Realized renewable production is the renewable availability proxy. |
| `inflexible` | Nuclear, waste and geothermal get a low-priced tranche at EUR -5/MWh. Tranche volume equals the 10th percentile of each technology's pre-replay generation. The remainder keeps its original price. Total capacity is preserved. |
| `renewable_headroom` | Increase the wind and solar availability proxies by 15%. |
| `inflexible_renewable_headroom` | Apply both the inflexible tranche and the 15% wind and solar uplift. |
| `dispatchable_headroom` | Raise dispatchable capacity to the pre-replay generation peak plus 25%. |

These are fixed sensitivity assumptions. The low-priced tranche represents a willingness to produce at a negative price and can still be curtailed. The uplift tests the impact of a larger availability proxy. ACER discusses negative offers and how inflexible production and some support schemes can contribute to low prices. [ACER wholesale market integration report](https://www.acer.europa.eu/sites/default/files/documents/Publications/ACER-2025-Electricity-market-integration.pdf)

Market topology, corridor bounds and demand inputs are identical across cases. No offer parameter uses observed prices from the replay window. The model still uses realized market fundamentals for reconstruction.

## Results for 23–29 March 2026 UTC

All cases and both persistence benchmarks cover the same 14,564 quarter-hour pairs across 22 zones. A negative-price hit means both the estimate and observed price are below zero. Scarcity counts model prices at the shortage penalty.

| Method | Price MAE (EUR/MWh) | Negative-price hits (of 577) | Predicted negative intervals | Modelled scarcity pairs | Exchange MAE (MW) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Reference structural model | 64.48 | 0 | 0 | 71 | 1,156 |
| Inflexible offers | 64.42 | 0 | 12 | 71 | 1,181 |
| Renewable headroom | 61.70 | 0 | 0 | 71 | 1,160 |
| Inflexible offers and renewable headroom | 61.43 | 18 | 54 | 71 | 1,180 |
| Dispatchable headroom | 47.16 | 0 | 0 | 10 | 1,243 |
| Previous-day persistence | 35.51 | 376 | 671 | — | — |
| Previous-week persistence | 33.42 | 209 | 458 | — | — |

Roughly 92% of the dispatchable headroom case's error reduction came from intervals at the reference model's shortage penalty. The case reduced modelled unmet demand from 38,472 to 13,959 MWh, while exchange error rose by about 8%. Combining the inflexible tranche with renewable headroom produced nine correct negative-price intervals each in Spain and Portugal. Of its 54 predicted negative intervals, 36 were false alarms.

An earlier check on 20–22 March used capacity information from 16–19 March. Across 6,336 matched pairs, dispatchable headroom lowered price MAE from 52.79 to 48.80 EUR/MWh and reduced scarcity pairs from eight to two. The combined inflexible and renewable case yielded a 51.16 EUR/MWh MAE and caught 12 of 203 negative-price pairs. Previous-day persistence led at 29.23 EUR/MWh. The archive has insufficient preceding history for weekly persistence in this window.

The reference remains the default. The results justify testing published installed capacity, outage information, and border capacities before changing the dispatchable assumptions. OMIE's historical supply and demand curves give a way to test actual low-priced bid volumes in Iberia. [ENTSO-E installed capacity](https://transparencyplatform.zendesk.com/hc/en-us/articles/16648300912916-Installed-Generation-Capacity-Aggregated-14-1-A) · [OMIE day-ahead curves](https://www.omie.es/en/file-access-list?realdir=curva_pbc_uof)

The [scarcity audit](scarcity-audit.md) traces the reference spikes to fixed net exports and a stale Swiss nuclear capacity limit.

## Reproduce the benchmark week

Use the [historical archive](replay.md), then run the following in PowerShell. Use `--start 2026-03-20T00:00Z --end 2026-03-23T00:00Z` and a different output directory to rerun an earlier structural case. The scorecard command requires enough data for both persistence benchmarks.

```powershell
$offerCases = 'reference', 'inflexible', 'renewable_headroom', 'inflexible_renewable_headroom', 'dispatchable_headroom'
foreach ($offerCase in $offerCases) {
    $replayOutput = "outputs/offer-sensitivity/$offerCase"
    python -m euroenergy replay --offer-case $offerCase --output $replayOutput
    python -m euroenergy scorecard --replay-dir $replayOutput
}
```
