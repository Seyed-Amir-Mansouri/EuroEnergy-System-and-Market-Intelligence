# Trade with external markets

The [47-area replay](european-price-evidence.md) clears exchanges between modeled markets. Its national inputs also report eleven trading relationships with four markets outside that set. Dropping those trades leaves a large apparent shortage in some smaller areas. Including all eleven as fixed, signed positions reduced modeled unmet demand by **18.94 GWh (49.2%)** in the 23–29 March 2026 UTC development week. The change in European price MAE was less than €0.01/MWh. Artificial absorption increased.

Use the experiment for historical attribution. Retain the original reference for matched comparisons. There is no independent validation of these configurations yet. None of the realized exchanges is eligible for forecasting. All figures below refer to model results, including the shortage figures.

## Market comparison

The [market report](benchmarks/march-2026-external-trade.json) and [independent accounting checks](benchmarks/march-2026-external-trade-verification.json) cover 672 quarter-hours per case and 92 internal corridors. Price and spread MAE use the same 25,536 prices and 11,424 spreads in every case. Production and free exchange MAE use 197,049 country and fuel observations and 18,144 commercial exchanges. The eleven new fixed positions receive no credit in the free exchange metric.

| External trades included | Price MAE (€/MWh) | Spread MAE (€/MWh) | Production MAE (MW) | Free exchange MAE (MW) | Unserved (GWh) | Artificial absorption (GWh) | Solve time, two runs (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| None | 44.1048 | 18.7822 | 334.26 | 1,393.02 | 38.472 | 0.952 | 8.6 / 8.9 |
| Albania | 44.1121 | 18.7826 | 333.32 | 1,398.15 | 24.748 | 0.952 | 9.7 / 9.2 |
| Ukraine | 44.0683 | 18.7913 | 334.09 | 1,376.32 | 33.257 | 1.110 | 9.4 / 9.0 |
| Türkiye and Malta | 44.1061 | 18.7843 | 334.20 | 1,392.87 | 38.472 | 0.952 | 9.3 / 8.9 |
| Albania and Ukraine | 44.0689 | 18.7918 | 333.29 | 1,380.92 | 19.533 | 1.110 | 9.2 / 9.1 |
| All four | 44.0956 | 18.7918 | 333.24 | 1,381.71 | 19.533 | 1.110 | 9.3 / 8.9 |

All 18 CSV exports reproduced byte for byte. The original prices reproduced exactly and the largest change in baseline generation or exchange was below 2 × 10⁻¹¹ MW. No case needed artificial supply. The largest area balance discrepancy was below 3 × 10⁻¹¹ MW.

Positive trade means import into a modeled market. For each area, domestic generation plus internal and external net imports, unserved demand and artificial supply must equal original demand plus artificial absorption. The input changes neither domestic load nor the amount that can be shed. The optional market parameter requires a complete aligned electricity panel. Flow-based constraints require a separate mapping to the published net positions and cannot be combined with this option.

All internal trades at Kosovo, Montenegro and Moldova have equal lower and upper bounds in this replay. For each quarter the verifier subtracts known net imports and available generation from demand, independently of dispatch. The remaining positive deficit reproduces the solver result.

| Market | Shortage quarters before → after | Unserved MWh before → after | Interpretation |
| --- | ---: | ---: | --- |
| Kosovo | 440 → 96 | 14,285.70 → 695.78 | Imports from Albania remove most of the apparent shortfall. |
| Montenegro | 12 → 0 | 134.16 → 0 | The observed Albanian position resolves the deficit. |
| Moldova | 380 → 144 | 10,658.50 → 5,443.80 | Peak shortfall remains 302.30 MW. Surplus absorption rises from 209.79 to 368.38 MWh. |

## Source timing and geography

The [Energy-Charts API](https://api.energy-charts.info/) supplied national net commercial imports in GW for 16 March 00:00 through 30 March 00:00 UTC exclusive. Ten repeat downloads matched the original archive byte for byte. Greece reports two external partners. Five Ukrainian counter-reports also agree with the corresponding import signs reversed. Kosovo, Montenegro and Moldova report hourly. The other seven reporters supply quarter-hours. Each hourly value holds for its four quarters. The verifier reads Unix timestamps directly and checks every expanded value. The original inventory retains its original usage restrictions.

The model assigns Italian trade with Malta to Sicily using [Terna's interconnection plan](https://download.terna.it/terna/Terna_Piano_Sviluppo_2025_Esigenze_sviluppo_nuovi_progetti_8dd62eca67348ba.pdf#page=64). The Ukrainian comparison uses UA-IPS (10Y1001C--000182). Moldova remains a separate market despite [coordinated Ukraine–Moldova transfer capacity](https://www.entsoe.eu/news/2025/06/18/tsos-launch-new-process-to-calculate-net-transfer-capacity-at-the-borders-of-ukraine-and-moldova/). These links provide boundary conditions only. The experiment adds no offers or demand for the four external markets.

After clearing, compare each input with both directions of [ENTSO-E day-ahead schedules](https://transparencyplatform.zendesk.com/hc/en-us/articles/16583853635092-Scheduled-Commercial-Exchanges-12-1-F) (A09/A01) and physical flows (A11). Use complete intervals at the coarser native cadence. [Terna distinguishes commercial schedules and physical exchanges](https://dati.terna.it/en/transmission). The model leaves any difference visible.

* **Schedules.** Of 2,760 matched comparisons, nine borders agree throughout their overlap to 0.001 MW. Kosovo–Albania and Montenegro–Albania differ by 8.92 and 17.30 MW MAE respectively. Bulgaria–Türkiye A09/A01 is missing in both directions from 26 March 23:00 to 27 March 23:00 UTC exclusive. The [focused check](bulgarian-capacity.md) returned no matching data. Omit those 96 quarters from that comparison.
* **Meters.** All eleven A11 pairs cover 23 March 00:00 through 30 March 00:00 UTC exclusive. The first Malta to IT-Sicily request returned HTTP 599. The retry succeeded. Across 2,856 comparisons, the per-border MAE between reported trade and measured flow ranges from 29.93 MW on Sicily–Malta to 366.25 MW on Hungary–Ukraine. These are differences between sources. Physical dispatch is evaluated separately.
* **Availability.** The evidence records query parameters, source IDs, hashes, document revisions, retrieval times, native frequencies, missing intervals and terms. Retrieval and document creation times cannot establish original publication or complete revision history. Keep downloads local and review [provider terms](data-sources.md) before reuse.

## Reproduction

Use the [audited March inputs](european-price-evidence.md) and [Bulgaria and Greece receipts](bulgarian-capacity.md#reproduction). Keep the original raw captures. The following acquisition commands show the original sequence for empty capture folders. The second ENTSO-E request retries only unresolved documents. Set `ENTSOE_API_KEY` in the environment. If the first attempt covers everything, use `--attempts 1` for replay and verification. Revisions require reconciliation against the prior archive.

```powershell
python -m euroenergy.external_trade_sources --commercial --attempt 1
python -m euroenergy.external_trade_sources --attempt 1
python -m euroenergy.external_trade_sources --attempt 2
```

For offline reproduction with the saved receipts, choose a fresh destination.

```powershell
$work = 'outputs/data-foundation/external-trade-repeat'
python -m euroenergy.external_trade_replay --output "$work/run-01"
python -m euroenergy.external_trade_replay --output "$work/run-02"
python -m euroenergy.external_trade_verify --first "$work/run-01" --second "$work/run-02" --output "$work/verification.json"
python -m pytest -q tests/test_external_trade.py
```
