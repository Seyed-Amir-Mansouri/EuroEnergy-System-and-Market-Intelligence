# Independent Italian generation and flow checks

The [design](../data/italian-independent-2026.json) was committed at `7bbdd65` before requesting the new inputs. It uses 18–24 May and 23–29 November 2026 UTC, each with a separate seven-day calibration period. Both studies use the alternatives from the [March development replay](italian-generation.md). Results are conditional historical reconstructions. The DE-LU forecast holdout ends before the first requested interval.

## Source coverage

The [delivery audit](benchmarks/italian-independent-panel-2026.json) verifies 84 of 108 ENTSO-E documents against the required 1,344 UTC quarters per window. May has all 38 A44 prices and 16 A31 directional capacities. Late November has 30 prices and no complete capacity series. Six A44 requests initially returned HTTP 599. The second capture recovered BG, IT-North and LT for 11–24 May and FI, IT-Centre-South and LV for 16–29 November. The first Italian A75 requests for 11–24 May timed out for Centre-North and returned HTTP 599 for Sicily. Both retries succeeded. The original receipts remain alongside the successful captures.

All intervals below use UTC and exclude the ending timestamp. The [day-specific checks](benchmarks/italian-independent-day-check-2026.json) preserve the narrower requests, hashes and response details. The full [generation and load audit](benchmarks/italian-independent-allocation-2026.json) gives the individual gaps and directions.

| Source | Missing or ambiguous evidence | Consequence |
| --- | --- | --- |
| ENTSO-E A31 | All 16 Italian directions lack 18 November 23:00 through 19 November 23:00. | No complete late November commercial limits panel. |
| ENTSO-E A44 | DE-LU, FR, GR, HR, HU, NL, RO and SK lack the required series from 20 November 23:00 through 21 November 23:00. The single-day DE-LU response offered sequence 2 only. The FR acknowledgement gave code 999. | The design requires sequence 1 in DE-LU. No replacement auction or alternative delivery day was used. |
| ENTSO-E A75 | All seven zones lack readings from 19 November 09:45 through 23:00. The seven single-day requests confirmed the same 53 absent quarters. North B03 and Centre-South B01 drop out at 09:30. South B06 is missing for the entire local day. | No dispatchable technology has complete, unambiguous calibration evidence. |
| ENTSO-E A75 directions | During 16–29 November, South B05, Sicily B03 and Sardinia B06 have outgoing readings for non-storage technologies. Neither window reports waste B17. | The three outgoing series are quarantined. Unreported generation remains missing. |

Both A65 panels contain 9,408 valid zonal loads. The difference between Terna TotalLoad shares applied to the A65 national total and native A65 averaged 110.10 MW in May and 97.74 MW in November. This compares two source definitions. It does not establish which better represents nodal load. Storage retains both directions when both are fully published. A single observed direction allows an inactive counterpart only when the pair is unambiguous. Gaps in both directions remain missing.

## Allocation with observed totals

The May test compares 31,584 measured dispatchable cells across 47 zone and technology combinations. It assigns 1,685,989 MWh of observed output, holding the sum for each technology and quarter fixed. Applying 2024 Terna provincial capacity shares to all seven zones gives **95.84 MW MAE** on the reported cells. Preceding-week zonal peak shares give **49.57 MW MAE**. Eight of nine technologies improve. Gas worsens from 286.85 to 290.30 MW.

Annual shares assign 68,755 MWh outside the reporting zones. Peak shares give these locations zero weight by construction. The denominators include only measured cells, so the difference also reflects reporting coverage. Neither method identifies individual plant connections. Late November has no eligible complete series. The two-week transfer criterion remains unverified.

The [national November audit](benchmarks/italian-independent-late-november-country-2026.json) verifies 73 of 77 sources for 16–29 November. Energy-Charts returned HTTP 400 for Albanian public power and commercial imports, and HTTP 404 for Danish and Ukrainian public power. Irish load lacks 17 November 10:00–11:00 UTC. Moldovan load lacks 29 November 10:00–14:00 UTC, exceeding the permitted interpolation length. The [British demand comparison](source-inventory.md#great-britain-in-late-november) identified 240 absent NESO half-hours for 25–29 November. Elexon data remain separate. Even complete price and capacity files would leave unresolved inputs. No reduced replay was substituted.

## Reproducing the input checks

Use the repository root and the original local snapshots. Follow the [March source instructions](italian-generation.md) for the Terna annual files and geographic inputs. Keep the ENTSO-E credential in `ENTSOE_API_KEY`. Raw XML, workbooks, settlement reports and time series remain local. The following commands show acquisition into fresh locations. Later releases can have different hashes or gaps. Never overwrite the original captures to match a benchmark.

```powershell
$it = 'outputs/data-foundation/italian-independent-2026'
$plan = 'data/italian-independent-2026.json'
python -m euroenergy.independent_inputs --italian --plan $plan
python -m euroenergy.independent_inputs --italian --plan $plan --danish-only
python -m euroenergy.italian_independent_inputs --acquire-terna
python -m euroenergy.nordic_panel --italian --acquire --attempts 1 --output "$it/panel-01.json"
python -m euroenergy.nordic_panel --italian --acquire --attempts 2 --output "$it/panel-02.json"
python -m euroenergy.italian_independent_actuals --attempt 1
python -m euroenergy.italian_independent_actuals --attempt 2
python -m euroenergy.italian_november_gaps --acquire --output "$it/day-check-01.json"
```

The two panel commands signal incomplete coverage with a nonzero exit. The second request retries transient failures only. The original second captures brought the count from 78 to 84 complete documents. The audit regenerates the May inventory from verified receipts and preserves the incomplete November evidence separately. The replay checks the original May inventory digest. On a machine with an existing inventory, use a fresh audit directory and compare hashes.

```powershell
python -m euroenergy.italian_panel_audit --output "$it/panel-audit-01"
python -m euroenergy.italian_allocation_check --attempts 2 --output "$it/allocation-repeat.json"
python -m euroenergy.italian_november_gaps --output "$it/day-check-repeat.json"
python -m euroenergy.italian_independent_inputs --national late_november --output "$it/late-november-country-repeat.json"
python -m pytest -q tests/test_italian_validation_plan.py tests/test_italian_allocation_check.py
```

## May market and grid comparison

**Both prespecified May comparisons improved.** Relocating production reduced Italian price MAE by 6.4%. Relocating production and applying A65 demand shares reduced physical flow MAE by 11.2%. Both alternatives improved every metered cut. Price spreads and scheduled trades worsened. The evidence supports further testing with the existing defaults unchanged.

The [May controls](benchmarks/italian-independent-may-controls-2026.json) cover 672 quarters each. The 33-area national control approximates 18 price zones. The 47-area reference resolves all 38 observed zones, with 92 corridors. The [three cases](benchmarks/italian-independent-may-validation-2026.json) preserve the reference offers, commercial bounds, Italian demand of 4,713,583.25 MWh and mean dispatchable ceiling of 22,640.20 MW. The geography case uses preceding-week peak shares for dispatchable supply, unchanged geothermal allocation and realized wind, solar and run-of-river generation. The combined case also replaces Terna shares with A65 shares. Only the regional flow model uses the two modeled HVDC setpoints. Terna schedules and meters enter scoring only.

| Italian MAE | Reference | Geography | Geography and A65 |
| --- | ---: | ---: | ---: |
| Price in €/MWh | 46.66 | **43.68** | 44.33 |
| Spread in €/MWh | 4.25 | 4.32 | 4.35 |
| Dispatchable generation in MW | 163.51 | 155.51 | 155.81 |
| Scheduled exchanges in MW | 684.97 | 688.07 | 691.01 |
| Metered flows in MW | 706.77 | 612.27 | **627.45** |

The bold entries are the two tests selected before acquisition. The geography-only case has the lowest May flow MAE. It cannot replace the registered combined case retrospectively. Each price, spread, schedule and flow comparison uses 4,704 readings. The generation comparison includes geothermal and covers 32,256 dispatchable cells. The 14,784 cells conditioned on realized output are separate. The combined case still misses Centre-North to North by 1,178 MW on average. Boundary rerouting rose from 42.35 to 42.87 GWh. Regional redispatch remained below 0.02 MWh in each case with zero regional unserved or artificial energy.

| European MAE | National | Reference | Geography | Geography and A65 |
| --- | ---: | ---: | ---: | ---: |
| Price in €/MWh | 43.975 | 43.013 | 42.463 | 42.584 |
| Spread in €/MWh | 12.967 | 13.178 | 13.206 | 13.217 |
| Generation in MW | 259.54 | 257.46 | 256.38 | 256.30 |
| Free commercial exchange in MW | 1,103.80 | 1,108.70 | 1,102.49 | 1,102.92 |

All quarters are included. The common European samples contain 25,536 prices, 11,424 spreads, 192,631 reported generation cells and 18,144 exchanges. All four runs leave 109.56 GWh unserved and absorb 24.9 MWh artificially with zero artificial supply. The three 47-area runs agree on the shortfall in Kosovo (53.56 GWh), Ireland (30.59), Switzerland (22.53), Moldova (2.06) and Montenegro (0.82). Kosovo has a modeled shortfall in every quarter. North Macedonia accounts for all artificial absorption. These are replay discrepancies. They do not establish interruptions to actual electricity supply.

The [repeat audit](benchmarks/italian-independent-may-verified-2026.json) matched all nine market exports and six regional flow and diagnostic exports byte for byte. It recomputed errors for 76,608 prices, 34,272 spreads, 14,112 schedules and 14,112 meter readings per run. It also checked the unserved and artificial energy by area. Market solving took 8.7–10.6 seconds per case and regional solving took 172.0–174.2 seconds with three concurrent workers. The original national and reference workflows took 42.1 and 57.7 seconds including preparation and exports.

## May geography and source checks

The [assignment audit](benchmarks/italian-independent-assignments-2026.json) accounts for 1,161 buses across Norway, Sweden, Denmark and Italy. Polygon candidates cover 1,117, network adjacency resolves 41, electrical terminals identify two and one represents a reporting cut. These assignments locate network buses and cannot verify individual generator connections. The [operator evidence](benchmarks/italian-independent-may-inputs-2026.json) verifies 38 Norwegian ENTSO-E documents and 28 eSett captures. Energinet rate limits returned HTTP 429 during acquisition of the calibration and test files for May and November. Honoring the retry delays recovered all four files with 336 records each.

The [national May audit](benchmarks/italian-independent-may-country-2026.json) verifies 74 of 77 sources for 11–24 May. Energy-Charts returned HTTP 400 for Albanian public power and commercial imports and HTTP 404 for Ukrainian public power. On 21 May Danish load lacks 08:00–11:00 and Moldovan load lacks 13:00–14:00 UTC. The existing interpolation rule covers these 16 quarters. The first two market and grid builds stopped at schedule scoring because Terna's May workbook lacks 14 scheduled values on 10 May. The [validation report](benchmarks/italian-independent-may-validation-2026.json) enumerates all five missing spans. The May reader verifies the complete monthly clock and the seven columns, reports any gaps outside the frozen windows and requires every value during calibration and evaluation. No missing schedule or meter was imputed.

## Replay commands

Prepare geography in a fresh directory after the input checks. Use the same grid, country correction and March source registers as the [other independent comparisons](independent-replay.md). The commands assume the standard repository environment and the same original receipts. Each audit output and replay directory must be new.

```powershell
$geo = 'data/local/italian-independent-2026'
python -m scripts.prepare_independent_geography --italian-may --output $geo
python -m scripts.prepare_independent_geography --italian-may --output $geo --crosswalks
python -m scripts.prepare_independent_geography --italian-may --output $geo --verify-assignments "$it/assignments-repeat.json"
python -m euroenergy.italian_independent_inputs --acquire-nordic
python -m euroenergy.italian_independent_inputs --audit-may --output "$it/may-inputs-repeat.json"
python -m euroenergy.italian_independent_inputs --national may --output "$it/may-country-repeat.json"
python -m scripts.run_independent_replay --window may --output "$it/controls" --case national-eur
python -m scripts.run_independent_replay --window may --output "$it/controls" --case joint
python -m scripts.run_independent_replay --window may --output "$it/controls" --case compare
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -m euroenergy.italian_may_replay --reference "$it/controls/may" --output "$it/first" --workers 3
python -m euroenergy.italian_may_replay --reference "$it/controls/may" --output "$it/second" --workers 3
python -m euroenergy.italian_may_verify --first "$it/first" --second "$it/second" --reference "$it/controls/may" --output "$it/verification.json"
python -m pytest -q tests/test_italian_generation_replay.py tests/test_italian_may_replay.py
```
