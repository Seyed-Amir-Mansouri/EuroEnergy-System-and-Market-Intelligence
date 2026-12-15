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
