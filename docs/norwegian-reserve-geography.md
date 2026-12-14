# Norwegian reservoir geography

The [planning registry](planning-bridge.md) consistently matches NOS3 to NO5 and NOM1 to NO3 from the interconnector graph. Six earlier sensitivities applied the NO3 history to NOS3:HRI. Their measurements and model results remain valid as cross-area comparisons. For a regional proxy use NO5. The correspondence is inferred, and NVE's area-wide observations cannot establish the operating policy of one modelled reservoir.

## Source and controls

The [benchmark](benchmarks/norwegian-reserve-geography.json) lists the six earlier receipts and the source digests. The inputs come from NVE's [price-area catalogue](https://biapi.nve.no/magasinstatistikk/api/Magasinstatistikk/HentOmr%C3%A5der) and [weekly reservoir observations](https://biapi.nve.no/magasinstatistikk/api/Magasinstatistikk/HentOffentligData) captured on 4 December 2026. See [NVE's measurement methodology](https://www.nve.no/energi/analyser-og-statistikk/om-magasinstatistikken/). The observations are retrospective. Retrieval time does not establish historical publication or revision times.

The five EL areas each have 1,617 Sundays from 8 January 1995 through 28 December 2025. All 8,085 fill ratios reconcile with energy divided by capacity within 0.000001. Three NO1 ratios exceed one on 22 October 2000, 13 August 2023 and 27 August 2023. The audit preserves them and reports their dates. None enters the NO5 study.

The earlier ERAA 2028 comparison matched week numbers across a standard weather year and ISO years. The calendars, geographical coverage and asset populations differ. The following counts are descriptive and cannot establish a technical minimum.

| Week | Archived threshold | NO3 years below | NO5 years below | NO5 lowest fill |
| --- | ---: | ---: | ---: | ---: |
| 51 | 53.5% | 1 of 31 | 3 of 31 (2002, 2010, 2021) | 49.22% |
| 52 | 49.2% | 1 of 31 | 2 of 31 (2002, 2010) | 45.89% |
| 53 | 45.9% | 0 of 5 | 0 of 5 | 59.57% |

## Matched midnight experiments

Each case starts at 00:00 UTC on 1 March. The primary comparison includes all 2,976 March quarters. Another 192 quarters retain the 48-hour lookahead and check 1–2 April separately. The builder regenerates the archived NO3 series before changing the area. It preserves the 10th percentile within ISO week, linear interpolation between Sunday closes, daily 23:45 UTC interval, nameplate scaling, dated maximum and €30/MWh soft penalty. All 33 checkpoints changed in each year by up to 188,369.85 MWh. None needed capping.

| March case | Unserved GWh | NOS3 mean €/MWh | NOS3 price MAE €/MWh | EU27 price MAE €/MWh | Closing NOS3:HRI GWh |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2040 control | 72.538 | 1,714.07 | 1,676.41 | 36.8308 | 1,588.49 |
| 2040 NO3 | 0 | 91.36 | 13.71 | 36.7271 | 1,722.90 |
| 2040 NO5 | 0 | 91.36 | 13.71 | 36.7813 | 1,725.34 |
| 2041 control | 68.132 | 1,321.41 | — | — | 1,597.32 |
| 2041 NO3 | 0 | 89.61 | — | — | 2,046.80 |
| 2041 NO5 | 0 | 89.61 | — | — | 2,046.80 |

The 2040 price comparator is the published TYNDP WS065 scenario. The calculation maps each quarter to its matching hour on the 8,760-hour calendar, excluding 29 February. EU27 error weights 39 price areas by 294.733 TWh of native load. NOS3 lies outside the EU27 total. The 2041 case has no matching published reference in this comparison. These errors measure agreement between planning scenarios. They provide no evidence for day-ahead forecast acceptance.

The corrected area retained the reduction in lost load but gave a smaller EU27 price improvement in 2040. A total of 6,581 March 2040 and 9,280 March 2041 area-quarter prices changed by more than €0.000001/MWh relative to the NO3 case. On 1–2 April only the 2040 control had unserved energy (617.30 MWh). The NO5 cases still missed soft stock targets by as much as 1,450.07 and 1,152.57 GWh respectively. A soft target is a preference with a cost. Its deficit is distinct from unserved demand and from a physical storage violation.

The six runs shared all 141 opening stocks within each year. Across all committed intervals the maximum hard input difference was below 0.000001 MWh in the effective minimum. Other hard inputs matched and artificial balancing was zero. The two corrected runs passed independent physical and demand-response audits. These short experiments do not justify adopting a full-horizon storage policy. The 23:00 UTC studies for 2040, 2043, 2044 and 2045 require separate checks because their opening stocks, commitment boundaries and warm-up periods differ.

## Reproduce the midnight comparison

The commands require the archived source receipts, prior control and target configurations and compact archives, their paired physical audits, the historical seasonal comparison and the 2040 WS065 extract. Run in PowerShell from the repository root with a fresh work directory. The report checks configuration and archive hashes, compares the committed hard inputs and verifies that the replacement changed only the intended target schedule.

```powershell
$pilot = 'outputs/pilot/verification-2026-12-04'
$prior = "$pilot/tyndp-daily-demand-response/thermal-fixed-reductions/electrolyzer-source-case"
$work = 'outputs/data-foundation/market-geography/reserve-reproduction'
foreach ($year in 2040, 2041) {
    $out = "$work/no5-$year"
    python -m euroenergy.stock_reference --prior $prior --year $year --output $out
    if ($LASTEXITCODE -ne 0) { throw "Input reconstruction failed for $year" }
    python -m euroenergy scenario --inputs "$out/scenario.json" --start "$year-03-01T00:00Z" --end "$year-04-03T00:00Z" `
        --compact --planning-registry data/planning-market-2026.json --output "$out/trial"
    if ($LASTEXITCODE -ne 0) { throw "Solve failed for $year" }
    python -m euroenergy scenario-audit --scenario-dir "$out/trial" --inputs "$out/scenario.json" --output "$out/physical.json"
    if ($LASTEXITCODE -ne 0) { throw "Audit failed for $year" }
}
python -m euroenergy.stock_validation --prior $prior --work $work `
    --reference "$pilot/nt-plus-hourly/tyndp-hourly-2040/official_hourly.npz" --output "$work/benchmark.json"
```
