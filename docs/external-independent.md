# Independent validation of European boundary exchanges

The [frozen study](../data/external-independent-2026.json) tests January 19–25 and July 20–26, 2026 in UTC. Each replay uses only its own preceding seven days for calibration. Commit `564fabf` fixed both periods and decisions before acquisition. January overlaps forecast development. Months from Terna may have been used in earlier work. Independence here applies to the external trade comparison only.

## Market inputs

Both windows passed the [price and capacity audit](benchmarks/external-independent-panel-2026.json). Each contains 1,344 quarter hours for 38 zonal day-ahead price series and 16 directional Italian transfer limits. The four initial HTTP 599 errors affected Belgian prices in both windows and Calabria and SE2 in July. Retries recovered all four. Two receipts-based audits reproduced both window inventories and the coverage report byte for byte. Historical A44 and A31 data carry no proof of original publication or complete revision history. Neither window authorizes opening the DE–LU forecast holdout.

The [assignment audit](benchmarks/external-independent-assignments-2026.json) reproduced identical bus counts in both periods. The February 2026 network is a fixed proxy, including for the earlier January dates. The two Norwegian terminal assignments use electrical evidence. Geographic and connectivity matches remain candidates. The Italian reporting cut has zero injection. These counts do not measure verified generator connections.

| Country | Buses | Geographic | Connectivity | Electrical terminals | Reporting cuts |
| --- | ---: | ---: | ---: | ---: | ---: |
| Norway | 294 | 286 | 6 | 2 | 0 |
| Sweden | 215 | 205 | 10 | 0 | 0 |
| Denmark | 60 | 43 | 17 | 0 | 0 |
| Italy | 592 | 583 | 8 | 0 | 1 |

## Reproduction

Run from the repository root with the usual local grid and geography evidence. Acquisition needs `ENTSOE_API_KEY` for ENTSO-E. Keep raw records locally under the applicable source terms. Each output must be new. The checked-in panel hashes identify the original local evidence, including retrieval metadata. New captures require a separate evidence review.

```powershell
$work = 'outputs/data-foundation/external-independent-2026'
$geo = 'data/local/external-independent-2026'
$plan = 'data/external-independent-2026.json'
python -m euroenergy.independent_inputs --external --plan $plan
python -m euroenergy.independent_inputs --external --plan $plan --danish-only
python -m euroenergy.external_validation_sources --acquire-terna
python -m euroenergy.nordic_panel --external --acquire --attempts 1 --output "$work/panel-01.json"
python -m euroenergy.nordic_panel --external --acquire --attempts 2 --output "$work/panel-02.json"
python -m euroenergy.italian_panel_audit --external --attempts 2 --output "$work/panel-audit-01"
python -m scripts.prepare_independent_geography --external --output $geo
python -m scripts.prepare_independent_geography --external --output $geo --crosswalks
python -m scripts.prepare_independent_geography --external --output $geo --verify-assignments "$work/assignments-01.json"
python -m euroenergy.external_validation_sources --acquire-nordic
```

## Winter coverage

The [January audit](benchmarks/external-independent-winter-inputs-2026.json) covers 12 January 00:00 through 26 January 00:00 UTC, end exclusive. Two offline runs reproduced the same audit. The 33-area national control ran and passed its checks. The 47-area reference, external trade cases and grid comparison remain **unscored for winter**. The design requires complete inputs for both weeks. Even a successful summer result cannot establish an improvement across both seasons.

| Dataset | Coverage and effect |
| --- | --- |
| [Terna Download Center](https://dati.terna.it/en/download-center) Total Load and Market Load | Each January workbook omits 14–15 January in Europe/Rome, from 13 January 23:00 to 15 January 23:00 UTC. Each lacks 192 quarters for seven zones and the Italian total, all during calibration. No values were filled. The [Total Load API](https://developer.terna.it/docs/read/apis_catalog/load/Total_Load) requires OAuth and describes the same data. No Terna token was configured. |
| ENTSO-E A65 actual load | All 1,344 quarters in each Italian zone were available. Across 8,064 overlapping zone-quarters, the mean absolute difference was 450.19 MW against Total Load and 33.02 MW against Market Load. The 1,344 A65 values in the missing period are diagnostic only. |
| Energy-Charts national inputs | 74 of 77 files available. Albania returned HTTP 400 for `public_power` and `cbet`. Ukraine returned HTTP 404 for `public_power`. Both are outside the 33-area control. The existing national load interpolation rule covered the missing Moldova hour on 23 January from 11:00 to 12:00 UTC. |
| Nordic data | The original Norwegian capture had nine HTTP 599 errors and two read timeouts. Targeted retries recovered nine documents, then the remaining two. All 38 requests passed with complete A65 load. The audit preserves request identities, dates, retry histories and settlement checks. Energinet returned HTTP 429 before delivering all 336 records for each week. |

## Source checks

Both Norwegian captures needed two separate retries. Each command authenticates its source and retains the successful documents unchanged. The first retry exits with an incomplete status if more requests remain. Run each follow-up only for unresolved transient failures.

```powershell
foreach ($name in 'winter_trade', 'summer_trade') {
    $raw = "data/raw/nordic-independent/$name"
    python -m euroenergy.zonal_retry --registry "$geo/$name/NO.json" --source "$raw/no" --output "$raw/no-retry-1" --acquire
    python -m euroenergy.zonal_retry --registry "$geo/$name/NO.json" --source "$raw/no-retry-1" --output "$raw/no-retry-2" --acquire
}
python -m euroenergy.external_validation_load --attempt 1
python -m euroenergy.external_validation_load --audit "$work/winter-italian-load-01.json"
python -m euroenergy.external_validation_sources --audit-inputs winter_trade --output "$work/winter-inputs-01.json"
python -m scripts.run_independent_replay --window winter_trade --case national-eur --output "$work/controls-01"
```

## Boundary measurements

The [January source comparison](benchmarks/external-independent-winter-bilateral-2026.json) checks 11 commercial imports on all 672 replay quarters, independent of the unavailable Italian calibration loads. It uses reporting-country signs and checks reciprocal series where available. Pooled differences weight each matched interval equally at the coarser native resolution on its link. The observed mean absolute difference was **1.24 MW** against 2,856 A09 day-ahead schedules and **205.65 MW** against 2,855 A11 meter intervals. Only Kosovo–Albania and Montenegro–Albania exceeded 1 MW against schedules. These figures compare sources and cannot establish grid model performance.

Both weeks have observations on all eight primary and six neighboring physical borders. For the other three commercial borders, the January A11 Malta-to-Sicily series lacks 23 January 20:45–21:00 UTC. That missing direction excludes the net quarter. An HTTP 599 error affected the January Albania-to-Kosovo schedule and the July Sicily-to-Malta meter. Their second attempts succeeded. The scripts keep these validation observations separate from the position inputs.

```powershell
python -m euroenergy.external_validation_sources --borders both --attempt 1
python -m euroenergy.external_validation_sources --borders both --attempt 2
foreach ($season in 'winter', 'summer') {
    python -m euroenergy.external_validation_sources --audit-borders "${season}_trade" --attempt 2 --output "$work/$season-borders-01.json"
}
python -m euroenergy.external_validation_market --window winter_trade --reference "$work/controls-01/winter_trade" --sources --output "$work/winter-bilateral-01.json"
```

## Summer market comparison

**Keep the joint reference for this experiment.** On 20–26 July, adding the eight Albanian and Ukrainian commercial positions lowered simulated shortages by 9.561 GWh. Price MAE increased by €0.0766/MWh, which fails a prespecified guard. The missing January inputs independently preclude accepting the change. These retrospective prices use observed inputs and do not estimate the error of the DE–LU forecast.

The [July load audit](benchmarks/external-independent-summer-inputs-2026.json) verified the seven Italian zones and all Nordic loads over 1,344 quarters. The July Norwegian capture had 12 HTTP 599 errors. The next attempt recovered 11 documents and the third recovered NO1 load. Energinet delivered both settlement weeks after HTTP 429 responses. From 13 July 00:00 to 27 July 00:00 UTC, Energy-Charts returned HTTP 400 for Albania's `public_power` and `cbet` and HTTP 404 for Ukraine's `public_power`. The control used the same internal countries as in January. The [July boundary audit](benchmarks/external-independent-summer-bilateral-2026.json) measured mean absolute differences of 1.93 MW against A09 and 137.20 MW against A11, each over 2,856 complete intervals.

The [control comparison](benchmarks/external-independent-summer-controls-2026.json) and [two market runs](benchmarks/external-independent-summer-market-2026.json) cover 25,536 prices across 38 zones, 11,424 spreads across 17 pairs, 196,744 country and fuel observations and 18,144 free exchanges on 27 links. All errors are mean absolute errors. Prices and spreads are in €/MWh. The final column measures artificial supply and absorption separately.

| Market case | Price | Spread | Generation (MW) | Exchange (MW) | Unserved (MWh) | Supply / absorption (MWh) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 33-area national | 58.276 | 15.299 | 278.784 | 1,089.221 | 103,121.875 | 0 / 96.7 |
| 47-area joint reference | 55.620 | 15.889 | 281.633 | 1,102.590 | 103,121.875 | 0 / 96.7 |
| Eight network positions | 55.697 | 15.888 | 281.480 | 1,105.662 | 93,561.035 | 0 / 96.7 |
| All eleven positions | 55.713 | 15.891 | 281.723 | 1,105.676 | 93,561.035 | 0 / 96.7 |

The network case reduced Moldova's shortfall from 9,870.50 to 338.00 MWh, removed 33.58 MWh in Montenegro and introduced 5.24 MWh in Kosovo. Ireland and Switzerland still accounted for 65,627.55 and 27,590.245 MWh respectively. A separate calculation reproduced the deficits for the three markets with fixed exchanges from their demand, available capacity and trade bounds.

The two original control workflows took 48.10 and 62.53 seconds. Re-clearing each of the three fixed-input markets took 9.42–10.64 seconds per case. The latter timings exclude input preparation and scorecards. All nine pairs of market exports matched. Maximum absolute market-balance error stayed below 0.000001 MW.

```powershell
$ref = "$work/controls-01/summer_trade"
python -m euroenergy.external_validation_sources --audit-inputs summer_trade --output "$work/summer-inputs-01.json"
foreach ($case in 'national-eur', 'joint', 'compare') {
    python -m scripts.run_independent_replay --window summer_trade --case $case --output "$work/controls-01"
}
python -m euroenergy.external_validation_market --window summer_trade --reference $ref --sources --output "$work/summer-bilateral-01.json"
foreach ($run in '01', '02') {
    python -m euroenergy.external_validation_market --window summer_trade --reference $ref --output "$work/summer-run-$run"
}
python -m euroenergy.external_validation_market --window summer_trade --reference $ref --runs "$work/summer-run-01" "$work/summer-run-02" --output "$work/summer-verification.json"
```

## Summer grid comparison

The [July grid audit](benchmarks/external-independent-summer-grid-2026.json) rejected the terminal placement. It raised mean absolute flow error from **269.87 to 283.01 MW** over 1,344 matched hourly measurements on eight borders. The increase was largest into Moldova, from 516.98 to 616.98 MW. Flows into Greece, Montenegro, Poland and Hungary improved. The six other Bulgarian and Greek borders worsened overall. Neither placement repeated the aggregate reduction in the [March study](external-trade.md#physical-grid-comparison).

| Placement | Eight borders, hourly MAE (MW) | Poland, 15-minute MAE (MW) | Six neighboring borders, hourly MAE (MW) | Redispatch (MWh) | Solver time, two runs (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Joint reference | 269.87 | 290.73 | 347.09 | 107,388.79 | 87.34 / 86.64 |
| Distributed across sites | 281.97 | 285.43 | 355.44 | 110,096.53 | 106.79 / 102.00 |
| Border terminals | 283.01 | 289.10 | 359.85 | 110,058.51 | 120.91 / 115.03 |

The network has 6,737 buses and 9,974 branches. The ordered endpoints, area assignments, ratings, kinds and susceptances matched March. The branch exports also contain time-specific dispatch results, so their full file hashes differ. Each placement used the same single-threaded chronological HiGHS configuration. Two independent runs reproduced every primal and dual vector for all three placements. All 2,016 distinct points passed equation, bound and optimality checks. The largest nodal imbalance was below 0.000018 MW. The site run needed one cold restart and the terminal run needed two. None of the three grid cases added unserved energy or artificial balancing to the market outcomes.

### Separate check of the Swedish DC link

At 12:00 UTC on 20 July, the [single-interval and chronological solutions](benchmarks/external-independent-summer-noon-2026.json) agreed on redispatch to within 0.000001 MW. They differed by more than 1 MW on 1,143 branches, including 90 transformers. The modeled SE4-to-SE3 link `relation/8184633-300-DC` moved from +1,200 MW to −1,200 MW. The two solutions also differed in net actions at eight buses.

Holding every chronological redispatch action and every other controllable link fixed, the diagnostic restored the archived link and both of its converters, then solved the passive AC flows again. This alternative passed balance, angle and thermal checks with the same objective and all monitored border totals unchanged. The model admits both directions at this point. Matching aggregate flows cannot establish the historical setpoint or identify a transformer-rating error. This check followed the comparison and did not alter either study case.

### Reproduce the grid check

Use the sequence solver dependencies in [the project configuration](../pyproject.toml). The grid solver constructs dispatch schedules from the verified market cases. The weekly audit reads meters after checking both solution sets.

```powershell
$shared = @('--window', 'summer_trade', '--reference', $ref, '--market', "$work/summer-run-01", '--evidence', "$work/summer-verification.json")
foreach ($mode in 'reference', 'sites', 'terminals') {
    foreach ($run in '01', '02') {
        python -m euroenergy.external_validation_grid @shared --mode $mode --output "$work/summer-grid/$mode/$run"
    }
}
python -m euroenergy.external_validation_grid @shared --runs "$work/summer-grid" --output "$work/summer-grid-comparison.json"
python -m euroenergy.external_validation_noon --root $work --output "$work/summer-noon.json"
```
