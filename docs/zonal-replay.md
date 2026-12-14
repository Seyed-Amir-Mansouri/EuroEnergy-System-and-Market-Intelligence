# Norwegian bidding-zone replay

## Scope

The [hydropower and municipal demand comparison](norwegian-spatial.md) tests six allocations on this replay. The combined allocation reduced NO5 to NO2 cut MAE from 453.87 to 410.80 MW with national net exchange fixed.

This historical reconstruction clears NO1, NO2, NO3, NO4 and NO5 separately within the European replay. The development period runs from 23 March 00:00 UTC to 30 March 00:00 UTC, exclusive of the end. The preceding 672 quarters provide calibration. All cases apply the same verified Utsjoki country correction. The [July and November checks](replay.md#independent-historical-checks) remain separate.

The [market registry](../data/norway-market-march-2026.json) defines the delivery validity, time zone, market time unit, control area, coupling, bidding zones and border endpoints used for this study. Those dates bound the evidence used here. The [SDAC timeline](https://www.entsoe.eu/network_codes/cacm/implementation/sdac/) and [Nordic flow-based methodology](https://nordic-rcc.net/high-level-overview-of-the-nordic-flow-based-process/) describe the market arrangements. The replay approximates commercial limits using pre-replay exchange peaks, with the reference rating fallback for missing or zero peaks. It does not reconstruct the Nordic flow-based domain. The market and physical stages use distinct limits.

## Source and timing controls

- The [ENTSO-E document types](https://transparencyplatform.zendesk.com/hc/en-us/articles/15857043092756-DocumentType) are A65 for actual load, A75 for actual generation by production type and A09 for commercial schedules. The archive records SHA-256 checksums, document creation times, revisions, native resolution, retrieval times and API parameters without the credential. Check [reuse terms](https://www.entsoe.eu/data/transparency-platform/) before distributing source data.
- The [actual load definition](https://transparencyplatform.zendesk.com/hc/en-us/articles/16647979768084-Actual-Total-Load-Day-ahead-Per-Bidding-Zone-6-1-A-6-1-B) excludes storage absorption. The model adds the reported consumption direction of pumped storage as fixed demand and treats the generation direction separately. Variable blocks extend only within their declared periods. Unresolved data gaps fail the import.
- [Production codes](https://transparencyplatform.zendesk.com/hc/en-us/articles/15856995130004-PsrType) use the reference technology assumptions, with B15 and B20 priced as other supply. Wind, solar and run-of-river availability use actual production. Dispatchable offers use the calibration peak and the reference headroom. The optional reservoir sensitivity replaces the generic reservoir offer price with each zone's median observed price during calibration. This proxy tests the influence of regional water values. It cannot establish the true value of stored water.
- The A09 directions are subtracted before aggregation. Swedish and Danish counterparts retain their national proxies in the European solve. The Great Britain schedule stays fixed at the original aggregate value on NO2–GB. External commercial exchange scores exclude fixed trades and compare native quarter-hours and hourly means separately. The six internal schedules are hourly, so the comparison first averages the four simulated values in each hour. Physical meter readings are excluded from clearing.
- All these archives are retrospective. Retrieval timestamps and document creation times cannot establish auction-time availability. Keep them out of the Germany–Luxembourg forecast inputs.

## Reproduction

Use Python 3.11 or later with the spatial extra and the [reference market and grid archive](replay.md#run-the-replay). The Norwegian [dated boundary and terminal manifests](data-sources.md#dated-bidding-zone-crosswalk-for-grid-buses) and the Fingrid country correction require local source files. The archive command requires the ENTSOE_API_KEY environment variable and writes to a new directory. Reuse an existing verified download offline by skipping that command. Keep new runs in a separate output directory.

```powershell
$registry = 'data/norway-market-march-2026.json'
$archive = 'data/raw/entsoe/norway-20260316-20260330'
$geo = 'data/raw/pilot-market-geography/norway-march-2026'
$runs = 'outputs/data-foundation/market-geography/no-march-2026'
python -m euroenergy zonal-archive --registry $registry --output $archive
if ($LASTEXITCODE -ne 0) { throw 'Source acquisition incomplete' }
python -m euroenergy grid-zone-crosswalk --grid-dir data/grid --boundaries "$geo/boundaries.csv" --electrical-assignments "$geo/electrical-terminals.csv" --at 2026-03-23T12:00Z --as-of 2026-03-22T23:59Z --output "$runs/crosswalk"
if ($LASTEXITCODE -ne 0) { throw 'Grid crosswalk failed' }
$common = @('--bus-country-assignments', "$geo/fingrid-utsjoki/replay-country-assignments.csv")
$zonal = @('--zone-registry', $registry, '--zonal-archive', $archive, '--zone-crosswalk', "$runs/crosswalk")
foreach ($case in 'national', 'split', 'reservoir') {
    $options = $common
    if ($case -ne 'national') { $options += $zonal }
    if ($case -eq 'reservoir') { $options += '--reservoir-price-proxy' }
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    python -m euroenergy replay @options --output "$runs/$case"
    if ($LASTEXITCODE -ne 0) { throw "Replay failed for $case" }
    $timer.Stop()
    $timer.Elapsed.TotalSeconds.ToString([Globalization.CultureInfo]::InvariantCulture) | Set-Content "$runs/$case/replay_seconds.txt" -Encoding ascii
    python -m euroenergy scorecard --replay-dir "$runs/$case" --border-spreads
    if ($LASTEXITCODE -ne 0) { throw "Scoring failed for $case" }
    if ($case -ne 'national') {
        python -m euroenergy zonal-compare --baseline "$runs/national" --candidate "$runs/$case" --registry $registry --archive $archive --output "$runs/$case-comparison.json"
        if ($LASTEXITCODE -ne 0) { throw "Paired comparison failed for $case" }
    }
}
```

## Development results

The archive returned all **38** requested documents. It contains five load and five generation documents at 15-minute cadence, twelve hourly domestic schedule directions and sixteen 15-minute international directions. The original November and July validation outcomes were not used. The Norwegian demand series sum to 2,865,123.47 MWh before pumping, within 0.16 MWh of the original 2,865,123.63 MWh. Adding 16,133.40 MWh of measured pumping gives 2,881,256.87 MWh.

The zonal runs covered **37 European market areas and 77 corridors**, up from 33 and 69. Of the 294 Norwegian buses after the Finnish correction, 286 used geographic assignments, two used operator evidence and six inherited a unique adjacent domestic zone. The six inferred assignments include four DC terminals and both voltage levels of NO26. These assignments carry lower confidence than confirmed terminals. The number of same-area price comparisons rose from 14,564 to 17,874 after excluding the same ten flagged quarters.

| Metric across the full development week | National control | Five zones | Five zones with reservoir price proxy |
| --- | ---: | ---: | ---: |
| Norwegian price MAE, 3,360 zone-quarters (€/MWh) | 32.25 | 32.25 | 29.73 |
| Price spread MAE on six internal borders (€/MWh) | 26.58 | 26.58 | 21.14 |
| Quarters with any modelled price separation | 0 | 0 | 658 |
| Total Norwegian generation MAE (MW) | 3,344.55 | 2,668.41 | 2,487.24 |
| Commercial exchange MAE, five international counterparts, 15 minutes (MW) | 924.56 | 823.01 | 886.47 |
| Commercial exchange MAE, six internal borders, hourly (MW) | Unrepresented | 1,459.42 | 1,395.46 |
| Single local replay including one European grid snapshot (seconds) | 12.20 | 13.14 | 12.66 |

Weights are equal across the listed zones or borders and common time intervals. The price MAEs on the 662 quarters without market diagnostics were 32.21, 32.21 and 29.70 €/MWh. Each case had 38.47 GWh of unmet demand and 0.95 GWh of artificial balance across Europe, with no Norwegian unmet demand. Each selected grid snapshot had zero post-redispatch thermal violations, zero unserved load and zero artificial balancing. The market runs change the source of supply and demand as well as geography. Only the two zonal runs isolate the reservoir offer change.

The reservoir proxy improved aggregate price and generation error but increased international exchange error relative to the plain split. On the Germany–Luxembourg border, 15-minute exchange MAE increased from 553.6 to 1,305.7 MW. NO4 price MAE remained 74.57 €/MWh. The model dispatched the full NO4 reservoir offer in every quarter despite its low offer price. Scheduled volume peaks can differ substantially from physical ratings under [Nordic flow-based coupling](https://nordic-rcc.net/flow-based/qa-post-go-live/). Treat these as development cases until Nordic constraints and independent validation are available.

## Physical flow comparison

The regional calculation takes each market run's generation, demand and external schedules, then solves a linearised DC power flow with redispatch for each quarter. It allocates generation and load equally across eligible sites within each modelled area. Each simulated international exchange becomes a fixed injection or withdrawal at the corresponding Norwegian terminals. Parallel paths share it in proportion to their nominal ratings. The solver enforces the internal branch limits. It records external rating excess separately because those injections are fixed.

Run these commands after the market cases above. Use a separate directory for the two meter directions and the two published day-ahead schedule directions. The engine reads the validation series after all the physical solves.

```powershell
$meter = 'data/raw/entsoe/no5-no2-20260323-20260330'
python -m euroenergy zonal-archive --registry $registry --meter-pair NO5 NO2 --meter-start 2026-03-23T00:00Z --output $meter
if ($LASTEXITCODE -ne 0) { throw 'Validation archive incomplete' }
foreach ($case in 'national', 'split', 'reservoir') {
    python -m euroenergy zonal-flow @common --replay-dir "$runs/$case" --zone-crosswalk "$runs/crosswalk" --zone-registry $registry --origin NO5 --destination NO2 --observations $meter --output "$runs/$case-cut"
    if ($LASTEXITCODE -ne 0) { throw "Physical replay failed for $case" }
}
```

The positive direction is NO5 to NO2. The metered series represents a bidding-zone cut. The modelled cut contains three branches. Only Mauranger–Blåfalli has explicit operator evidence at both terminals, so its flow is reported separately as a sensitivity. The [earlier terminal study](pilot-validation.md#maurangerblåfalli-metered-flow-check) used a different dispatch allocation.

| Regional comparison over 672 quarters | National control | Five zones | Five zones with reservoir price proxy |
| --- | ---: | ---: | ---: |
| Modelled cut MAE against meter (MW) | 435.46 | 451.73 | 562.72 |
| Mauranger–Blåfalli alone against cut meter (MW MAE) | 466.29 | 431.88 | 588.85 |
| Quarters with external rating excess | 643 | 660 | 657 |
| Artificial balancing (GWh) | 20.34 | 46.74 | 20.21 |
| Unserved load (GWh) | 5.68 | 6.78 | 8.49 |
| Quarters free of all three issues | 2 | 0 | 0 |

The published day-ahead exchange had **326.85 MW MAE** on the same quarters. Its hourly value was repeated only within the source hour. In the split case the scheduled NO3–Sweden exchange exceeded the represented 1,787.48 MW branch rating in 421 quarters by up to 438.52 MW. GB–NO2 and DK–NO2 also exceeded the rated model boundaries. These discrepancies concern the assumed physical routes of commercial schedules. They do not establish that the real lines were overloaded. Neither zonal configuration qualifies for use as a validated physical model.

The second retrieval reproduced all 672 metered values and all 672 expanded schedule values. In the national control, Varangerbotn (`way/257192868-220`) accounted for 11.33 GWh of artificial balance and all 5.68 GWh of unserved load. In the plain split, `NO26-400` accounted for 25.93 GWh of artificial balance and Varangerbotn for 12.27 GWh. In the reservoir case Varangerbotn accounted for 9.88 GWh of artificial balance and all 8.49 GWh of unserved load. The [operator evidence](pilot-validation.md#maurangerblåfalli-metered-flow-check) identifies a domestic transformer and lines absent from the reference Varangerbotn bus. The fixed Finnish exchange and the assumed local load therefore cannot generally balance at that bus. The per-bus totals are in each comparison's `summary.json`.

### Holding national net exchange fixed

The optional sensitivity preserves each quarter's simulated national net import. It replaces the network outside Norway with a single balance equation and lets the solver vary each external path within its nominal rating. Domestic branches and generation limits stay unchanged. After minimising redispatch and penalising unserved load and artificial balance, a second solve minimises the absolute changes to the individual path schedules at the first solution's action limits. The regional result is rejected if the national net exchange changes by more than 0.0001 MW. Flows can move between counterparties, including the fixed commercial trade with Great Britain. The exterior has no representation of neighbouring networks or their constraints.

```powershell
foreach ($case in 'national', 'split', 'reservoir') {
    python -m euroenergy zonal-flow @common --replay-dir "$runs/$case" --zone-crosswalk "$runs/crosswalk" --zone-registry $registry --origin NO5 --destination NO2 --observations $meter --preserve-net-exchange --output "$runs/$case-net"
    if ($LASTEXITCODE -ne 0) { throw "Net exchange sensitivity failed for $case" }
}
```

In `flows.csv` each signed `import_delta_mw_` column measures the change from the original schedule to the solved import. Rerouted power equals half the sum of absolute changes, counting each MW once across the sending and receiving borders. The original schedules' excesses remain visible in `schedule_excess_mw` and the report's `original_schedule_limits`.

| National net exchange fixed, 672 quarters | National control | Five zones | Five zones with reservoir price proxy |
| --- | ---: | ---: | ---: |
| Quarters within ratings and free of artificial balance and unserved load | 672 | 672 | 672 |
| Energy rerouted between external borders (GWh) | 27.92 | 128.97 | 102.96 |
| Largest transfer between external borders in a quarter (MW) | 236.90 | 3,188.04 | 783.30 |
| NO5–NO2 cut MAE against meter (MW) | 443.75 | 453.87 | 591.59 |
| Mauranger–Blåfalli alone against cut meter (MW MAE) | 473.18 | 436.58 | 617.71 |
| Regional solve time (seconds, single local runs) | 61.8 | 78.3 | 67.0 |

Across all three runs the maximum national net change was below 0.000001 MW. Every quarter required a change in at least one external schedule. In the plain split, NO3–Sweden imports changed by 586.51 MW on average in absolute terms. All three cases had higher cut MAE than their fixed-schedule counterparts. The result isolates how the boundary assumptions affect feasibility. It provides no evidence of improved meter accuracy. Retain the sensitivity for diagnosis only.
