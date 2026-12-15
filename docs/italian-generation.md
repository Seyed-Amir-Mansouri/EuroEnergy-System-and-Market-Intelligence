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
