# French regional allocation and European grid validation

The demand profiles and prior-week production shares passed the regional test in two new weeks. **Keep the existing grid allocation.** In seven July snapshots, the same profiles increased mean absolute error (MAE) against four metered borders by 237 MW. Neither result qualifies a forecast or identifies an individual generator's injection bus.

The [frozen design](../data/france-independent-2026.json) entered Git in `242aff6` after the [March comparison](french-spatial.md) and before acquisition. The [verified results](benchmarks/france-independent-2026.json) include the daily and regional errors, source digests, excluded periods, grid samples and timings for both runs. The matched runs use the same local source bytes. We did not fit parameters on these outcomes.

## Regional results

Each week has 336 native half-hours for 12 mainland regions, or 4,032 region–half-hours. All dates in the tables are UTC in 2026. Generation includes six fuel groups. Net imports equal allocated load minus generation and are compared with signed regional physical exchange. The table gives MAE in MW.

| Delivery | Allocation | Load | Generation | Net imports |
| --- | --- | ---: | ---: | ---: |
| 9–15 February | Equal sites | 796.48 | 3,927.81 | 4,097.78 |
| | Demand profiles and fuel shares | 170.02 | 615.58 | 630.03 |
| | Weekly shares for both | 184.68 | 615.58 | 634.75 |
| 8–14 June | Equal sites | 493.12 | 3,133.67 | 3,157.32 |
| | Demand profiles and fuel shares | 82.19 | 401.52 | 474.02 |
| | Weekly shares for both | 133.99 | 401.52 | 499.74 |
| 6–12 July | Equal sites | 610.20 | 3,608.23 | 3,772.49 |
| | Demand profiles and fuel shares | 156.07 | 820.24 | 900.56 |
| | Weekly shares for both | 188.40 | 820.24 | 915.13 |

**February and June** test the spatial allocation conditional on [RTE national observations](https://odre.opendatasoft.com/explore/dataset/eco2mix-national-cons-def/information/). Gas, oil and coal form thermal generation. Of the 672 national rows per week, 336 contain observations. We reject populated observation fields in the interleaved forecast rows. The [regional observations](https://odre.opendatasoft.com/explore/dataset/eco2mix-regional-cons-def/) come from the same provider. Both products combine measured and estimated quantities. The test establishes improvement on unseen dates conditional on national totals. It cannot establish independent supplier agreement or predict national demand or generation.

**July** tests transfer to the earlier [47-area market simulation](independent-replay.md). All 672 simulated French quarters enter the comparison as 336 consecutive pairs. The French market had no unserved energy or artificial balancing. We kept each fuel's available headroom in the French grid experiment. The observed national series supplies no grid headroom and enters no physical solve.

The only calibration inputs are the seven days before each week. We use UTC half-hour demand profiles by weekday and weekend and production shares by fuel over the week. Within regions the original site weights remain proportional. The four unresolved buses retain their national shares, including 26.51 GWh of load and 37.15 GWh of generation in July. No bus was reassigned using evaluation data. Across all cases the largest change to a French total was below 0.000001 MW.

**Where errors rose.** All three primary errors improved on every UTC day when averaged over regions. February demand MAE increased by 7.4 MW in Occitanie. Net import MAE increased in Nouvelle-Aquitaine by 33.7 MW in February and 932.4 MW in July. No region regressed on a primary measure in June. Regional fit gives no information about the correct bus within a region.

The primary comparison retains all valid half-hours. Restricting observations to absolute regional balance residuals of at most 5 MW leaves 3,443, 3,300 and 3,190 pairs in February, June and July respectively. All three aggregate improvements persist. Adding reported pumping to observed demand increases candidate load MAE to 252.8, 152.1 and 197.5 MW. Under that definition demand MAE increases relative to equal sites in Occitanie and Auvergne-Rhône-Alpes in both fresh weeks.

## Metered border results

The [July routing and national energy reconciliation](france-routing.md) separates the effects of relocating generation and demand from redispatch and converter movement. It also checks the French net position on all 168 common hours.

At 12:00 UTC on each of 6–12 July we reran constrained DC dispatch for the same 6,737 buses and 9,974 branches. The first equal-site control duplicated every archived branch flow exactly. We kept the replay's zone assignments, Italian transit cuts, branch ratings, non-French bus inputs, market slack and national flexibility unchanged. We compared net exports from France using paired [ENTSO-E Transparency Platform](https://www.entsoe.eu/data/transparency-platform/) A11 observations in MW. Each eligible border had 672 native quarters in both directions. Only the seven prespecified intervals enter each score.

| Border | Model branches | Equal sites MAE (MW) | Profiles and shares MAE (MW) |
| --- | ---: | ---: | ---: |
| Belgium | 5 | 3,157.78 | 3,056.21 |
| Germany–Luxembourg | 8 | 2,463.93 | 3,545.57 |
| Spain | 6 | 1,404.73 | 1,404.73 |
| Northern Italy | 4 | 1,314.24 | 1,280.33 |
| All 28 pairs | 23 | **2,085.17** | **2,321.71** |

Both configurations overestimated exports to Germany–Luxembourg on all seven dates. The candidate increased the average modelled export there by 1,081.64 MW. Modelled exports to Great Britain fell by 1,157.71 MW and those to Switzerland rose by 363.23 MW. These last two changes are diagnostics only. Their meters were hourly and cannot be scored as instantaneous quarter-hours. The test does not isolate a cause for the shift or validate individual branch flows.

Each configuration represents 1.75 hours of operation. Both recorded zero grid shedding, zero artificial balancing and zero overload. Maximum absolute nodal residual stayed below 0.000036 MW. Upward redispatch increased from 691.97 to 824.08 MWh and downward redispatch changed by the same amount to two decimals. The seven solves took 66.79 and 66.21 seconds for the control across two runs, and 63.92 and 63.53 seconds for the candidate. The snapshot scores cannot establish a full-week flow error.

## Source availability and exclusions

The 15 December 2026 capture retained the RTE consolidated and final series under Licence Ouverte 2.0. The archive stores source URLs, queries, retrieval times, metadata, native units and SHA-256 digests. The separate evidence inventories contain 774 RTE series records and 36 directional A11 documents. All records have unknown original publication histories and are ineligible for forecasting.

| Dataset and delivery dates | Observed issue | Treatment |
| --- | --- | --- |
| RTE `eco2mix-regional-cons-def`, 17–23 August | Île-de-France, INSEE 11, had zero consumption at 16:00 UTC on 23 August. Generation plus signed exchanges and pumping minus demand was −5,270 MW. The single-record API query returned the same zero and discrepancy. | Reject the calibration week. Leave 24–30 August unscored despite a complete evaluation clock. No interpolated demand or replacement week. |
| Same series, 2–8 and 9–15 November | Both exports returned HTTP 200 with only a CSV header. The records API returned zero rows for the two weeks. The latest regional observation in this capture was 31 August at 21:30 UTC. | Neither calibration nor evaluation is available in this snapshot. Recheck a later consolidated edition separately. No provisional substitute. |
| A11, 6–12 July and 24–30 August | Initial HTTP 599 for France to Belgium and Switzerland in July and Switzerland to France in August. | Reacquired both directions of each affected pair. Retained both receipts. No mixing of directions across captures. |
| A11, 6–12 July, 24–30 August and 9–15 November | Both directions for Great Britain and Switzerland had 168 hourly values per week. | Keep their native evidence. No repetition into quarters. The four remaining pairs were complete each week. August and November lack an eligible grid comparison. |

## Reproduce

Use the [March geography](french-spatial.md#reproduce) for `$areas`, the frozen [July replay](independent-replay.md) at `outputs/data-foundation/independent-2026/july` and its electrical country assignments. The plan pins the original comparison file, including its provenance, and the 2026 bus geography. A different market archive needs its own declared comparison. Retain the original bytes for exact replication.

The following PowerShell commands use the original archive names. Use new output directories for each acquisition or experiment. The four acquisition commands are unnecessary for an existing capture. ENTSO-E acquisition reads `ENTSOE_API_KEY` from the process environment. A new capture may have updated data or different failed requests.

```powershell
$rte = 'data/raw/pilot-unit-registry/rte/france-independent-2026'
$a11 = 'data/raw/entsoe/france-independent-2026'
$areas = 'outputs/data-foundation/generation-assets/fr-regional-02'
$work = 'outputs/data-foundation/france-independent-2026/reproduction'
python -m euroenergy.french_windows --output "$rte/snapshot-01"
python -m euroenergy.french_windows --check-gaps --output "$rte/checks-01"
python -m euroenergy.french_windows --meters --output "$a11/snapshot-01"
python -m euroenergy.french_windows --meters --retry "$a11/snapshot-01" --output "$a11/retry-01"
```

With the local archives available, run the following offline. The audit compares all nine sets of bus arrays, both sets of 14 grid solutions, all scores and evidence digests. It independently sums regional bus columns and signed branch cuts. It retains each run's timings separately.

```powershell
foreach ($id in @('one', 'two')) {
    python -m euroenergy.french_independent --folder "$rte/snapshot-01" --checks "$rte/checks-01" --areas $areas --output "$work/$id/regional"
    if ($LASTEXITCODE -ne 0) { throw 'Regional allocation failed' }
    python -m euroenergy.french_grid --allocations "$work/$id/regional" --output "$work/$id/grid"
    if ($LASTEXITCODE -ne 0) { throw 'Grid replay failed' }
    python -m euroenergy.french_meters --folder "$a11/snapshot-01" --retry "$a11/retry-01" --grid "$work/$id/grid" --allocations "$work/$id/regional" --output "$work/$id/meters"
    if ($LASTEXITCODE -ne 0) { throw 'Meter comparison failed' }
}
python -m euroenergy.french_audit --first "$work/one/regional" "$work/one/grid" "$work/one/meters" --second "$work/two/regional" "$work/two/grid" "$work/two/meters" --areas $areas --folder "$rte/snapshot-01" --checks "$rte/checks-01" --archive "$a11/snapshot-01" --retry "$a11/retry-01" --output "$work/verified.json"
python -m pytest -q tests/test_french_spatial.py tests/test_french_independent.py tests/test_french_grid.py
```
