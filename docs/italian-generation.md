# Italian zonal generation and demand

The [December capture audit](benchmarks/source-inventory-italian-generation-2026.json) covers all seven Italian bidding zones from 16 March 2026 00:00 through 30 March 00:00 UTC, end exclusive. The [existing Italian replay](italian-replay.md) allocates national production using annual statistics. The new data allow a direct test of that allocation for the same calibration and study weeks.

## Source register

- ENTSO-E [generation by production type](https://transparencyplatform.zendesk.com/hc/en-us/articles/16648290299284-Actual-Generation-per-Production-Type-16-1-B-C) supplies average MW by market interval and can include estimates. We received 86 A75/A16 series. For B10 pumped storage and [B25 energy storage](https://eepublicdownloads.entsoe.eu/clean-documents/EDI/Library/cim_based/Resource_Capacity_Registry_Tool_IG_V1.1.pdf#page=20), incoming and outgoing series represent opposite directions. The national archive uses the label Battery for the B25 comparison. That label does not establish a unit's technology.
- ENTSO-E [actual load](https://transparencyplatform.zendesk.com/hc/en-us/articles/16647979768084-Actual-Total-Load-Day-ahead-Per-Bidding-Zone-6-1-A-6-1-B) excludes power absorbed by storage. A65/A16 returned 9,408 native 15-minute observations. The daily clock is UTC throughout, including the Italian spring clock change.
- [Energy-Charts public power](https://api.energy-charts.info/) supplies the national comparison. [Terna](https://dati.terna.it/en/download-center) supplies separate market load, total load and signed physical foreign flow. These retrospective datasets may share upstream measurements. None establishes availability before any auction. Preserve the source terms, XML and workbook receipts locally.

The first generation capture succeeded. On 15 December 2026 a repeat for the same delivery window returned HTTP 599 for IT-Centre-North A75 and IT-Centre-South A65. Both succeeded on a separate retry. IT-North A65 also succeeded after the earlier access issue. Complete A75 values and direction masks agree between captures. A second expansion using differences between successive block positions agreed at all 202,576 published positions across the two generation captures and one load capture.

The [source inventory](source-inventory.md) now contains 13,172 records including 591 ENTSO-E documents covering 567 distinct scopes. The seven repeat captures are corroboration within the generation records. Document coverage counts quarters with data. Each A75 record also retains series-level counts, gaps, fingerprints and direction masks through its source XML. No original publication or revision history is inferred.

## What was recovered

National sums of reported zonal series agree within 0.000001 MW on all 19,340 comparable production and charging observations. We preserve the 96,584 published zonal readings separately from 12,096 inactive directions inferred as zero. Each storage pair has exactly one published leg per quarter within its zone. Missing both legs, overlaps and duplicates fail validation.

| Storage | Additional quarters per direction | Additional generation MWh | Additional charging MWh | Quarters with both directions across zones |
| --- | ---: | ---: | ---: | ---: |
| B10 | 861 | 27,375.75 | 53,253 | 687 |
| B25 | 795 | 12,975.25 | 56,159 | 442 |

Calabria B17 waste stops at 27 March 23:00 UTC exclusive. Those 196 quarters are also missing in the national archive. Geothermal B09 stops at 18 March 08:30 UTC exclusive in every zone except Centre-North, leaving 1,118 gaps in each of six series. Centre-North covers the full window. The gaps and unreported technology-zone combinations remain unobserved. Sums use reporting zones only and scoring excludes missing values.

A65 totals match the national load in all 1,344 quarters. Terna market load differs by 0.59 MW nationally on average, with zonal MAE ranging from 11.7 to 86.4 MW. Terna total load differs by 4,244 MW nationally. Using A75 production plus Terna's reported physical net imports against A65 demand, subtracting charging changes balance MAE from 914.85 to 957.04 MW in calibration and from 943.66 to 855.86 MW in the 476 study quarters with waste data. The residual after charging is predominantly a deficit. Differences in coverage and accounting remain unresolved. No balancing adjustment is inferred from this residual.

## Reproduction

Use the [dated registers](zone-configuration.md), [audited market archive](european-price-evidence.md) and Terna March workbooks. Use fresh output directories. Both original builds produced identical records and reports.

```powershell
$lineage = 'outputs/data-foundation/input-lineage'
python -m euroenergy.italian_generation_inventory --original "$lineage/verified-zone-configuration-checked-01" --output "$lineage/italian-repeat-01"
python -m pytest -q tests/test_italian_generation.py
```

For a new acquisition, set `ENTSOE_API_KEY` in the environment. Preserve the original receipts. A new capture has new timestamps and hashes. Run the final command only if the second batch has failed requests, then pass the new root to the inventory with `--root`.

```powershell
$raw = 'data/raw/entsoe/italy-zonal-generation-new'
python -m euroenergy.italian_generation_sources --output "$raw/capture-01"
python -m euroenergy.italian_generation_sources --output "$raw/capture-02" --include-load
python -m euroenergy.italian_generation_sources --output "$raw/retry-01" --include-load --retry-from "$raw/capture-02"
```

## March experiment design

Fixed before clearing these alternatives. March is a development period. Use the same 672 quarters of 23–29 March, 47 areas, 92 corridors, trade bounds and offer prices in every run. Compare the following seven cases.

1. Reproduce the archived dispatch, prices and transfers.
2. Replace the Italian load split with A65, preserving each national total.
3. Replace only the locations of realized wind, solar and run-of-river availability with A75. Preserve every national series.
4. Also redistribute each dispatchable national ceiling in proportion to zonal peaks from 16–22 March. Keep the existing demand split.
5. Combine the two supply changes with A65 load.
6. Starting from case 5, use 110% of each zone's preceding-week peak as the dispatchable ceiling. Differences in peak timing can increase aggregate availability.
7. Starting from case 6, add observed pumped and other storage charging to A65 once. This sensitivity conditions on realized charging without optimizing storage inventories.

Leave geothermal offers in Centre-North and preserve offer identifiers. A zone without a reported series receives no weight in the alternative supply allocations. That is a modeling assumption. It gives no evidence that installed capacity is zero. Keep realized variable production separate from dispatchable generation scores. Do not fit dispatchable capacity to study output.

Report European price, spread, generation and exchange errors, unserved energy, artificial supply and absorption, runtime, local prices and spreads, zonal dispatch against reported technologies, and the seven domestic commercial exchanges against Terna schedules. Use the same Italian regional network with the original national net exchange constraint and model-scheduled HVDC in each case. Score all seven signed cuts against Terna physical flows. Keep the existing reference pending independent validation.

## March results

The [seven-case report](benchmarks/march-2026-italian-generation.json) contains individual zone prices, technology errors, schedules, signed physical flows, solver timings and file hashes. Each Italian price, spread, schedule and physical comparison uses 4,704 matched values. Zonal dispatchable generation uses 32,732 comparable cells. Another 14,784 values for realized technologies are reported separately because the model conditions on them.

| Case | Italy price €/MWh | Italy spread €/MWh | Dispatchable MW | Schedule MW | Metered flow MW | Redispatch MWh |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Reference | 57.56 | 12.32 | 223.87 | 1,015.30 | 1,005.62 | 2,659 |
| A65 load only | 57.65 | 12.22 | 224.78 | 1,041.43 | 1,017.82 | 3,002 |
| Variable generation only | 56.76 | 12.80 | 218.85 | 945.27 | 927.68 | 2,892 |
| Generation geography | **56.32** | 12.15 | **191.05** | **813.50** | 821.97 | 3,839 |
| Generation geography and A65 | 56.77 | 11.61 | 192.80 | 819.60 | **804.40** | 4,302 |
| Zonal peaks and A65 | 56.77 | **11.59** | 197.56 | 833.53 | 817.81 | 4,328 |
| Zonal peaks, A65 and charging | 59.75 | 11.98 | 198.32 | 852.44 | 834.16 | 4,395 |

The first five numeric columns give mean absolute errors. Redispatch sums upward and downward energy. Each of the two cases with conserved national supply and complete generation relocation improved all seven physical cuts. The combined case reduced flow MAE by 20.0%. The largest residuals were Centre-North to North at 1,571 MW and Centre-South to Centre-North at 1,485 MW. Published schedules themselves differ from meters by 320.77 MW on average. These comparisons use scheduled model HVDC, the same regional network, within-zone allocation and signed endpoints throughout. They leave boundary rerouting and solver-dependent paths unresolved.

| Case | European price €/MWh | Spread €/MWh | Generation MW | Exchange MW |
| --- | ---: | ---: | ---: | ---: |
| Reference | 44.105 | 18.782 | 334.26 | 1,393.02 |
| A65 load only | 44.119 | 18.742 | 334.25 | 1,393.35 |
| Variable generation only | 43.955 | 18.982 | 333.88 | 1,389.83 |
| Generation geography | **43.874** | 18.714 | 333.44 | **1,369.22** |
| Generation geography and A65 | 43.957 | 18.491 | **333.34** | 1,369.37 |
| Zonal peaks and A65 | 43.967 | **18.482** | 333.86 | 1,370.23 |
| Zonal peaks, A65 and charging | 44.525 | 18.641 | 333.51 | 1,371.16 |

The unchanged European panels contain 25,536 prices, 11,424 spreads, 197,049 production and 18,144 free exchange values. All runs left 38.47 GWh of European demand unserved, used 0.952 GWh of artificial absorption and required no artificial supply. Regional redispatch required no additional shedding or artificial balancing. The market balance residual stayed below 0.000001 MW. Maximum grid residual and national net change were below that bound. The zonal peak method increased Italian dispatchable ceilings from 33,312.4 to 35,803.9 MW. Charging added 120.50 GWh of demand. These assumptions reduced some spread errors but did not improve the best price or meter results.

Prioritize generation geography for the next price comparison and the combination with A65 for physical flows. Gas generation error remains above 900 MW in both, and generation relocation alone increased price errors in the northern and central zones. No production default has changed. These conditional historical errors have no bearing on the sealed forecast score.

## Replay commands

Run the data audit first. The original experiment reproduced all 21 market CSV hashes in a second build. Clearing took 8.3–11.2 seconds per case. Grid runs took 173–177 seconds each using four worker processes. The verification command rereads the exported traces and independently recomputes 32,928 signed flow errors and as many schedule errors. Supply the original crosswalk using `--crosswalk` if its location differs.

```powershell
$study = 'outputs/data-foundation/italian-generation'
python -m euroenergy.italian_generation_replay --output "$study/market-first"
python -m euroenergy.italian_generation_replay --output "$study/market-second"
python -m euroenergy.italian_generation_grid --market "$study/market-first" --output "$study/grid-first" --workers 4
python -m euroenergy.italian_generation_verify --first "$study/market-first" --second "$study/market-second" --grid "$study/grid-first"
python -m pytest -q tests/test_italian_generation.py tests/test_italian_generation_replay.py
```
