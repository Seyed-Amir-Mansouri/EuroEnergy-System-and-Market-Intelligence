# Italian and European bidding-zone replay

## What the March test establishes

The development week runs from 23 March 2026 00:00 UTC to 30 March 00:00 UTC, exclusive of the end. Calibration uses the preceding 672 quarters. All runs use the same national market archive, offer assumptions and Utsjoki correction. Only the stated geography, supply allocation, demand and transfer options vary. The [reserved July and November weeks](replay.md#independent-historical-checks) remain separate. This experiment provides no evidence about the Germany–Luxembourg day-ahead forecast holdout.

The four-country case divides Norway, Sweden, Denmark and Italy into 18 bidding zones and solves 47 market balances on 92 corridors. The [coverage inventory](benchmarks/march-2026-coverage.json) reconciles all 6,737 buses. Of the 50 area codes in the March price catalog, 37 support a direct quarter-hour comparison, four are approximated and nine lack a comparison. The national control has 19, 21 and 10 respectively. The inventory also lists three expected areas outside this catalog. A supported price comparison certifies geographic and temporal coverage only.

## Matched European results

These nine runs use the original 37-zone comparison. The [subsequent archive audit](european-price-evidence.md) compares three of them with an additional supported price zone, checks dispatch against the same observations and identifies reuse restrictions. Preserve the two comparison panels separately.

The [comparison file](benchmarks/march-2026-europe.json) reports equal-weight MAE across 24,864 zone-quarters and 11,424 spread-quarters in every case. The reference panel uses the 37 directly supported zones of the four-country case and 17 internal borders from the four registries. Every case is scored against the same observed prices, including Sicily. Where only a national balance exists, all corresponding zones use the same national model price. Their simulated internal spreads are zero.

| Case | Areas | Price MAE, €/MWh | Spread MAE, €/MWh | Price MAE on 662 common quarters, €/MWh | Replay seconds |
| --- | ---: | ---: | ---: | ---: | ---: |
| National control | 33 | 49.10 | 18.09 | 49.12 | 29.8 |
| Sweden with both proxies | 36 | 43.18 | 17.72 | 43.18 | 42.0 |
| Sweden with both proxies and Italian market load | 42 | 43.17 | 17.71 | 43.17 | 55.3 |
| Joint Nordic with Swedish proxies | 41 | 44.19 | 18.75 | 44.17 | 49.0 |
| Italy, 2024 capacity shares | 39 | 49.07 | 18.12 | 49.09 | 53.8 |
| Italy, 2024 production shares | 39 | 49.02 | 18.13 | 49.05 | 54.5 |
| Italy, absolute total load | 39 | 55.94 | 18.09 | 56.07 | 55.0 |
| Italy, absolute market load | 39 | 49.08 | 18.08 | 49.11 | 41.1 |
| Four countries, Italian capacity and load shares | 47 | 44.16 | 18.78 | 44.14 | 61.9 |

The headline columns include all 672 quarters. The common subset removes the union of the ten quarters with artificial market balance. The larger cases still have 38,471.79 MWh of European market load shedding and 951.68 MWh of artificial balance, except that absolute total load raises shedding to 39,995.19 MWh. Times are individual wall-clock observations including one grid interval, excluding scorecards and full-week regional solves. Machine load varied.

### Italian intervention

The 42-area case has the lowest price and spread MAE in the European comparison. The improvement over Sweden alone is only about €0.02/MWh on prices and €0.01/MWh on spreads. Italian generation error also remains material. Keep both cases for independent testing and use the 47-area case for geographic coverage studies. No change to the default replay follows from this development ranking.

The national price proxy gives €57.78/MWh price MAE across the seven Italian zones and €12.25/MWh spread MAE across seven links. Capacity shares give €57.62 and €12.32. Production shares give €57.37 and €12.33. Market load gives €57.69 and €12.22. The absolute total-load case reaches €93.78 and €12.24. Keep this last case as a diagnostic only.

The underlying distinction is the [market perimeter](https://developer.terna.it/docs/read/apis_catalog/load/Market_Load). National replay demand was 5,282,441 MWh. Terna market load was 5,282,453.25 MWh and differed by 0.58 MW on average in absolute terms. Total load was 6,010,570.50 MWh. Its excess over market load closely tracked 728,133 MWh of self-consumption. Substituting total load without the corresponding supply introduced 1,523.40 MWh of Italian shedding. Neither the market-load run nor the national control shed Italian load.

## Source register

| Data | Resolution and dates | Interpretation and checks |
| --- | --- | --- |
| [GME geographical zones](https://gme.mercatoelettrico.org/portals/0/Documents/it-IT/20231018_ME_Zone.pdf) and [Terna reorganisation](https://lightbox.terna.it/it/insight/riorganizzazione-zone-mercato-elettrico) | Seven zones for this 16–29 March 2026 UTC study | The [registry](../data/italy-market-march-2026.json) links 20 administrative regions, assigns Umbria to Centre-South and keeps Calabria distinct. Validity dates restrict this specific reconstruction. |
| [Terna Download Center](https://dati.terna.it/en/download-center/) and [annual statistics](https://www.terna.it/it/sistema-elettrico/statistiche/pubblicazioni-statistiche) | 2024 net efficient capacity in MW and net generation in GWh | The reader checks 107 provinces and six source categories. Each table contains 450 net and 450 gross entries. Fifteen provinces each have two distinct thermal components. Preserve both, check gross/net key multiplicities and reject identical duplicates. The statistical split of national offers is inferred. |
| [Terna Total Load](https://developer.terna.it/docs/read/apis_catalog/load/Total_Load) and [Market Load](https://developer.terna.it/docs/read/apis_catalog/load/Market_Load) | March 2026, 2,972 local quarters per series, MW | Require all seven zones and the Italian total. Reconcile every study interval within 0.01 MW. Excel times are interpreted as Europe/Rome before conversion to UTC, with 92 local quarters on 29 March. Forecast columns are ignored. |
| [Terna actual generation](https://developer.terna.it/docs/read/apis_catalog/generation/Actual_Generation) and physical foreign flow | March 2026, quarter rows for six national categories and eight foreign counterparts | The generation workbook lacks a unit. The API describes hourly GWh. Calibration balance supports average GW in the quarter export. Keep the inference explicit and use generation only as a diagnostic. |
| [Terna scheduled exchanges](https://developer.terna.it/docs/read/apis_catalog/transmission/Scheduled_Internal_Exchange) and [physical internal flows](https://developer.terna.it/docs/read/apis_catalog/transmission/Physical_Internal_Flow) | 23–29 March 2026 UTC, seven cuts, MW | Positive follows the arrow in the export. Every physical cut varies within hours. The Sardinia to Centre-North schedule repeats hourly values in calibration. Quarter-weighted comparisons do not establish independent quarter-hour scheduling. Exclude all these observations from clearing and redispatch. |
| [ENTSO-E 12.1.D](https://transparencyplatform.zendesk.com/hc/en-us/articles/47308268140689-EnergyPrices-12-1-D-r3-1) and 11.1 implicit transfer capacities | March 2026 UTC, day-ahead PT15M, EUR/MWh and MW | Require unique unnumbered day-ahead observations by EIC. All six overlapping price series match the EuroEnergy archive. The seventh covers Sicily. Read both directions of eight commercial links for the seven internal corridors. The latest update timestamp for the scored week is 29 March 11:38:19 UTC. The wider two-week inventory includes 1 April updates. |

The [Terna manifest](benchmarks/march-2026-terna.json) records URLs, retrieval times, SHA-256 checksums and the calibration audit. Using the published net imports, the mean absolute generation, trade and demand imbalance was 695 MW under the GW interpretation, 28,512 MW under MW and 86,516 MW under GWh per quarter. The component calculation gives the same choice. In 236 of the 5,376 calibration observations, import minus export differs from reported net physical flow by up to 4 MW. Keep both versions. This check determines scale and does not establish a lossless physical balance.

The annual allocations cover wind, solar, thermal, geothermal, hydro and standalone storage. Thermal technologies share a regional distribution, as do the hydro types and the two wind types. These are supply proxies. They preserve available power by fuel each quarter. They do not identify plant connections, historical uptime, zonal weather or reservoir values. The model inherits Italy's national external transfer limits and optimises internal schedules within the directional ENTSO-E offers. Switzerland and Montenegro retain fixed schedules. Malta and separate Corsican demand are absent.

### Access and availability

The ENTSO-E Web API returned HTTP 599 with `uu-gateway-router/connectTimeout` twice on 14 December 2026 for Italian North actual total load, A65/A16, EIC `10Y1001A1001A73I`, from 16 March 00:00 UTC to 30 March 00:00 UTC exclusive. This establishes an access failure for that request only. Terna supplied both demand definitions. The March national actual-generation workbook lacks zonal detail. Expected and aggregate available capacity use macroareas, which cannot replace seven bidding zones. Use the 2024 source shares pending verified zonal generation. GME downloads require accepting the site's terms. No acceptance or external request to a person was made.

Original publication and revision times for these Terna downloads are unknown. Treat all inputs as retrospective. Archive receipt time is the observation time of the download. See [Terna portal conditions](https://developer.terna.it/API_Terms_of_Use) and [ENTSO-E reuse information](https://www.entsoe.eu/data/transparency-platform/). No right to redistribute the source workbooks or use them commercially is assumed. The repository contains metadata and aggregate diagnostics only.

## Grid treatment

The [boundary manifest](../data/italy-boundaries-march-2026.csv) pins geographic candidates for 583 of 592 Italian buses. Six DC terminals inherit their domestic converter zone and two AC points have only one adjacent domestic zone. The offshore junction `IT140-380` has both Sicilian and Calabrian neighbours. It carries no load or generation. The four Calabria-facing segments form its reporting cut. This choice preserves every original AC segment and assigns no operator-confirmed connection.

The [Sardinia–Corsica–Tuscany route](https://www.terna.it/en/projects/projects-common-interest/sardinia-corsica-mainland-italy-electrical-interconnection) crosses a French-coded DC junction. The regional solve retains this junction as transit only and excludes its two links from mainland France's border. The commercial through-transfer uses the weaker directional offer on the two legs via IT-SACODC. Neither SACOAC nor SACODC represents an additional geographic load or price zone. Omitted Corsican withdrawals, losses and controller behaviour limit the interpretation of this cut.

The paired regional DC solves retain the same aggregate scheduled Italian net exchange. They may redistribute individual paths within their represented ratings, minimising deviations after the energy adjustment solve. The control uses the same measurement cuts and zero-injection conventions. Each zonal case is tested both with freely controlled domestic DC transfers and with those transfers fixed to the model's commercial schedules. No meter is used to set a transfer. Feasibility counts require no regional artificial power or load shedding. This is separate from the European market's own balance checks.

### Meter and exchange results

The [first regional comparisons](benchmarks/march-2026-italian-grid.json) cover 4,704 matched observations per case. The generation column uses national net generation excluding self-consumption. The underlying reports also retain the comparison including self-consumption. External schedule errors are the average of the four optimised links to Austria, France, Greece and Slovenia. The fixed Swiss and Montenegrin links do not count as validation wins. A national model has no internal market schedules.

| Model | Generation MAE, MW | External schedules MAE, MW | Internal schedules MAE, MW | Physical MAE with free DC, MW | Physical MAE with simulated DC schedules, MW |
| --- | ---: | ---: | ---: | ---: | ---: |
| National control | 2,371 | 425 | — | 1,740 | — |
| Capacity shares | 2,344 | 437 | 990 | 1,001 | 976 |
| Production shares | 2,278 | 423 | 912 | 899 | 863 |
| Absolute total load | 2,490 | 460 | 992 | 1,004 | 983 |
| Absolute market load | 2,349 | 438 | 1,016 | 1,015 | 987 |

The [market-load follow-up](benchmarks/march-2026-italian-market-load.json) reproduced the control's 1,739.75 MW MAE and reduced it to 987.37 MW with simulated DC schedules. All 672 regional quarters were feasible. The market-load variant worsens external schedule MAE and performs less well on physical flows than annual production shares. Retain the production-share option for grid studies. Use the market-load option for market-perimeter studies with an explicit caveat on external trade.

Production shares with scheduled DC links improve the pooled meter MAE by 50.4% over the control. Centre-North to North and Centre-South to Centre-North still have 1,752 and 1,677 MW MAE respectively. The seven published schedules achieve 321 MW MAE against the same meters. The production-share case moved 41,492 MWh across external borders relative to the market allocation, holding national net imports fixed. It used 3,716 MWh of gross up plus down redispatch. The largest error in net imports was below 0.0001 MW. The physical result remains sensitive to boundary routing and plant allocation.

All first-round regional solves passed the represented ratings without artificial energy or load shedding in each of 672 quarters. These solves start from the market's served demand. They cannot reverse shedding already incurred during clearing. Production shares are useful for flow studies, with a small spread regression. An improved physical result on this development week cannot establish out-of-sample performance.

## Readiness

The combined geography is ready for historical development studies on the registered March window. The [Nordic flow discrepancies](nordic-replay.md), incomplete individual generator links, zonal supply proxies, unserved European demand and rerouting at the Italian boundary remain material. The [independent comparison design](replay.md#independent-historical-checks) is fixed. The two independent weeks still require dated inputs. Expansion to future scenarios requires distinct planning assumptions for future boundaries and transfer capacities. This study makes no change to the [pilot acceptance rules](pilot-validation.md).

## Reproduction

Install the test, metered and spatial extras. Use the same [base replay archive](replay.md), [Norwegian control](zonal-replay.md#reproduction) and [Nordic cases](nordic-replay.md) as in those guides. Their PowerShell setup defines `$common`, `$control`, `$noArgs`, `$seArgs`, `$dkArgs`, `$runs` and `Invoke-EuroEnergy`. The control directory was called `national-eur` in the recorded study. Run names in the reports come from the final directory name.

Use the March 2026 ENTSO-E file library archives under `data/raw/entsoe/`. The 12.1.D archive SHA-256 is `52a073fc8220a2ce0c544b5b79534b51419624d3e54d9266219a13aeca3d4b07`. The SHA-256 of `implicit-capacity/2026_03_OfferedTransferCapacitiesImplicit_11.1_r3.1.zip` is `167a509c28f6c02d1e46b7488be9f4b13f350b4890cd3c23eda5a02ce6c4b2a2`. Preserve original downloads. The Terna command reuses existing files, checks source receipts and retrieves missing workbooks when no receipt exists. A later portal export may have a different hash.

```powershell
$it = 'outputs/data-foundation/market-geography/italy-reproduction'
$registry = 'data/italy-market-march-2026.json'
$catalog = 'data/raw/entsoe/prices/2026_03_EnergyPrices_12.1.D_r3.1.zip'
if (Test-Path -LiteralPath $it) { throw 'Choose a new study directory' }
New-Item -ItemType Directory -Path $it | Out-Null
foreach ($row in Import-Csv -LiteralPath 'data/italy-boundaries-march-2026.csv') {
    $target = Join-Path 'data' $row.file
    if (-not (Test-Path -LiteralPath $target)) {
        New-Item -ItemType Directory -Path (Split-Path -Parent $target) -Force | Out-Null
        Invoke-WebRequest -Uri $row.source_ref -OutFile $target
    }
    if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ne $row.sha256) { throw "Changed $target" }
}
Invoke-EuroEnergy terna-archive | Set-Content -LiteralPath "$it/terna.json" -Encoding utf8
Invoke-EuroEnergy grid-zone-crosswalk --grid-dir data/grid --boundaries data/italy-boundaries-march-2026.csv --at 2026-03-23T12:00Z --as-of 2026-03-22T23:59Z --output "$it/crosswalk"
$itArgs = @('--italian-market', $registry, "$it/crosswalk")
$swedish = $seArgs + '--swedish-transfer' + '--swedish-hydro'
$italianCases = [ordered]@{
    'capacity' = $itArgs
    'production' = $itArgs + '--italian-production'
    'absolute' = $itArgs + '--italian-load' + 'total'
    'market' = $itArgs + '--italian-load' + 'market'
    'sweden-italy' = $swedish + $itArgs + '--italian-load' + 'market'
    'joint' = $noArgs + $seArgs + $dkArgs + '--swedish-transfer' + '--swedish-hydro' + $itArgs
}
foreach ($case in $italianCases.Keys) {
    $options = $common + $italianCases[$case]
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    Invoke-EuroEnergy replay @options --output "$it/$case"
    $timer.Stop()
    $timer.Elapsed.TotalSeconds.ToString([Globalization.CultureInfo]::InvariantCulture) | Set-Content -LiteralPath "$it/$case/replay_seconds.txt" -Encoding ascii
    Invoke-EuroEnergy scorecard --replay-dir "$it/$case" --border-spreads
    Invoke-EuroEnergy replay-coverage --replay-dir "$it/$case" --price-catalog $catalog --output "$it/$case/coverage.json"
}
Invoke-EuroEnergy european-compare --reference "$it/joint" --cases $control "$runs/sweden-both" "$runs/joint-both" "$it/capacity" "$it/production" "$it/absolute" "$it/market" "$it/sweden-italy" --price-catalog $catalog --output "$it/europe.json"
Invoke-EuroEnergy italian-compare --baseline $control --candidates "$it/capacity" "$it/production" "$it/absolute" "$it/market" --crosswalk "$it/crosswalk" @common --scheduled-hvdc --output "$it/italy.json"
python -m pytest -q
```

In the recorded run, `outputs/data-foundation/market-geography/it-march-2026/` holds the first three paired cases and `inventory/` holds the coverage rerun, additional market-load cases and common panel. The first coverage export missed the zero-injection Messina bus. After correcting that count, the two runs had identical SHA-256 digests for the clearing, dispatch, exchanges, price comparison, grid branches and both scorecard CSV files. The follow-up market-load comparison also recalculates the national control.
