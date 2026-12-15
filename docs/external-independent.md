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
