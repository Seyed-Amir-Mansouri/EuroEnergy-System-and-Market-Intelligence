# Independent European market and grid replays

These studies measure how well alternative market partitions reconstruct historical prices, dispatch and power flows. They use realized load, production proxies and selected commercial schedules. The national, 47-area and 42-area runs each receive the same 38 observed price zones, 17 oriented domestic spreads and 27 common commercial corridors for scoring.

The [machine-readable results](benchmarks/independent-replay-2026.json) include area support, data gaps, signed changes in price error, market diagnostics, fixed schedules, meter comparisons and source digests. The price catalog is restricted to the prespecified 38 zones. An unsupported price comparison does not imply a market has no published prices.

## Market results

The 47-area replay lowered price MAE in both weeks relative to the national control. It increased domestic spread error in both weeks. The 42-area sensitivity reported the lowest price error in both periods, but it changes Italian demand as well as market geography. These comparisons cannot isolate a single cause. All configurations remain as prespecified. Use a new period for any future confirmatory test of revised settings.

Each row covers 25,536 zone prices, 11,424 domestic spreads and 18,144 free commercial exchanges. Price and spread columns show MAE in €/MWh. Generation, generation excluding realized output proxies and free exchange columns show MAE in MW. Elapsed seconds cover market replay and one grid snapshot. Timing varies with machine load.

| Week in 2026 | Configuration | Price | Spread | Generation | Excluding proxies | Exchange | Seconds |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 6–12 July | National, 33 areas | 45.83 | 13.59 | 302.04 | 454.01 | 1,109.51 | 50.5 |
| 6–12 July | Joint, 47 areas | 43.38 | 13.70 | 317.29 | 476.93 | 1,145.86 | 75.4 |
| 6–12 July | Sweden and Italy, 42 areas | 41.91 | 13.37 | 305.30 | 458.91 | 1,135.01 | 71.5 |
| 9–15 November | National, 33 areas | 139.74 | 35.89 | 326.46 | 482.03 | 1,234.13 | 52.7 |
| 9–15 November | Joint, 47 areas | 138.06 | 36.93 | 322.46 | 476.13 | 1,186.84 | 75.9 |
| 9–15 November | Sweden and Italy, 42 areas | 136.14 | 33.61 | 314.00 | 463.63 | 1,168.31 | 66.6 |

The direct geographic matches were 20, 38 and 31 of the 38 selected price zones for the national, joint and Sweden–Italy cases respectively. National proxies remain in the common comparison. The panel omits price observations outside the frozen EIC list. Generation comparisons use 194,345 reported nonnegative country–fuel quarters in July and 195,702 in November. The non-proxy comparison removes wind, solar, marine and run-of-river generation.

**Diagnostic periods.** The July market used no artificial supply or absorption. All November cases absorbed 873 MWh artificially in Montenegro across the same 36 quarters. On the other 636 quarters, price MAE was 140.76, 139.05 and 137.12 €/MWh in the order shown. Modelled unserved demand is reported separately and remains in the price comparison under the frozen rule.

**Supply shortfalls.** All three cases left 146.30 GWh unserved in July and 34.76 GWh in November. The missing energy is fully accounted for by demand exceeding available offers plus maximum permitted net imports in areas with fixed boundary schedules. Ireland accounts for 119.40 GWh in July. In November Ireland and Moldova account for 13.44 and 11.53 GWh respectively. These are model shortfalls. Inferring real curtailment from them would require further evidence on generation, storage and boundary schedules.

**Price error.** On the 47-area panel the mean signed error was −13.05 €/MWh in July and −125.02 €/MWh in November. The largest generic technology offer is 160 €/MWh. Some Swedish reservoir offers have a separate preceding-week calibration. The joint model did not clear above 160 €/MWh on the observed panel in either week. Observed prices above that level accounted for 2,088 zone-quarters and 15.3% of absolute error in July, rising to 18,313 zone-quarters and 90.4% of absolute error in November. This is a descriptive check after scoring. It warrants separate development tests of dated fuel and carbon costs, scarcity, availability and transfer assumptions.

**Geographic differences.** In July the 47-area split reduced MAE by about 16 €/MWh in SE1, SE2 and Finland. It increased DK2 price error by 8.96 €/MWh and DK1–DK2 spread error by 12.92 €/MWh. The latter outweighed the 10.73 €/MWh improvement on NO3–NO4. The benchmark retains signed changes for every zone and domestic spread.

## Metered flows

All figures below are flow MAE in MW. The three market cases use an identical regional network and retain the same signed cuts. The solver preserves the national net exchange from each case's market clearing and minimizes changes to individual paths subject to feasible redispatch. Flows can therefore depend on fixed commercial schedules, modeled branch limits and regional redistribution. The scored meter series enter only after the regional solves.

### Nordic boundaries

| Direction | July national | July joint | July Sweden–Italy | November national | November joint | November Sweden–Italy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| NO5 → NO2 | 308.5 | 459.0 | 327.7 | 274.4 | 446.3 | 298.7 |
| SE1 → SE2 | 1,453.3 | 1,448.8 | 806.5 | 2,200.4 | 1,471.6 | 1,469.7 |
| SE2 → SE3 | 4,814.7 | 2,524.5 | 1,655.4 | 6,981.4 | 3,134.9 | 3,204.9 |
| SE3 → SE4 | 1,851.4 | 2,235.1 | 1,992.9 | 1,883.6 | 3,357.2 | 3,441.3 |
| DK1 → DK2, west end | 473.3 | 317.7 | 580.4 | 587.8 | 235.5 | 485.0 |
| DK1 → DK2, east end | 472.7 | 316.5 | 577.4 | 585.8 | 234.4 | 483.3 |

The Norwegian and Swedish meters have all 672 quarters per boundary and week. The two Great Belt readings cover all 168 native hours per week. No Nordic regional solve required additional unserved or artificial energy. Removing the common market diagnostics leaves all July observations, 636 November quarters and 159 complete November hours. On the reduced November sample the joint model's NO5–NO2, SE2–SE3 and Great Belt west MAEs were 446.1, 3,128.1 and 218.0 MW respectively.

Two discrepancies recur. The joint case underperforms the national control on NO5–NO2 and SE3–SE4 in both weeks. In the Swedish solve, the joint model rerouted 426.2 GWh across external borders in July and 826.7 GWh in November. The initial commercial schedules on NO4–SE2 exceeded the modeled 492 MW rating in 647 and 610 quarters respectively. In November NO3–SE2 also exceeded the represented 1,787 MW in 465 quarters. These are inconsistencies between the market and physical representations. The study cannot identify actual overloads or attribute the errors to an individual transformer. Prioritize terminal, topology and directional rating evidence on those corridors.

### Italian boundaries

Each configuration has 4,704 matched Terna observations per week across seven boundary directions. The table gives mean absolute error across all seven. In the scheduled DC variants, dedicated DC lines follow simulated market exchanges. No measured flow is fixed.

| Case | July MAE (MW) | November MAE (MW) |
| --- | ---: | ---: |
| National | 1,327.0 | 1,534.5 |
| Joint | 1,455.0 | 967.3 |
| Joint with scheduled DC | 1,435.7 | 933.2 |
| Sweden–Italy | 1,391.3 | 1,038.1 |
| Sweden–Italy with scheduled DC | 1,360.1 | 1,005.1 |

The joint case improved on the national control in November and regressed in July. From Centre-North to North the July error rose from 1,759 to 2,744 MW. From South to Centre-South the November error fell from 3,014 to 1,082 MW. Scheduling DC transfers reduced the joint Sardinia to Centre-North error from 324 to 46 MW in July and from 240 to 149 MW in November. The Sicily to Calabria error remained higher than the national control in both weeks. No Italian regional solve needed additional unserved or artificial energy.

## Source evidence and exceptions

Both independent weeks use 672 quarter-hours beginning Monday at 00:00 UTC. Each has a preceding 672-quarter calibration week. The [frozen design](../data/independent-replay-2026.json) preceded outcome inspection. The [meter design](../data/independent-meter-2026.json) preceded the independent solves. No forecast evaluation is involved. The Germany–Luxembourg holdout from 13 April through 10 May 2026 stays sealed under the [pilot rules](pilot-validation.md).

| Dataset | Evidence and usage | Limitation |
| --- | --- | --- |
| [ENTSO-E Web API](https://web-api.tp.entsoe.eu/api) A44 and A31 | [108 archived responses](benchmarks/independent-replay-entsoe-archives-2026.json) across both windows. Each contains 1,344 in-window quarters. Match EICs, dates, currency, units, sequence and SHA-256 before use. | The API response creation and retrieval timestamps cannot establish the first publication or every revision. [File Library access log](benchmarks/independent-replay-entsoe-access-2026.json) |
| [National market inputs](data-sources.md) | Fraunhofer ISE Energy-Charts power and commercial exchanges, NESO demand and Elexon generation for Great Britain. Native clocks retained in the inventory. | Historical reconstruction uses realized inputs. National transfer bounds include previous-week trade peaks and rating proxies. Some trades are fixed. |
| [Nordic registry and settlement](nordic-replay.md) | Norwegian A65 load, A75 generation and A09 schedules. Swedish and Danish eSett EXP15 consumption shares. Swedish EXP16 production. Danish Energinet production shares. | Swedish transfer maxima and hydro medians remain proxies. The Danish national series required a source change in November. |
| [Terna](https://dati.terna.it/en/download-center) | June, July and November 2026 load and physical flows in local Italian time. The 2024 GenerationPlants allocation is unchanged. | The 47-area case distributes the national load using TotalLoad shares. The 42-area case uses MarketLoad. Their difference combines market and demand assumptions. |
| [Physical data](zonal-replay.md) | Separate Norwegian A11 flows, Svenska kraftnät flows, Energinet Great Belt ends and Terna PhysInternalFlow. Regional runs hold each simulation's national net exchange constant and allow rerouting. | These are conditional regional DC comparisons. Validation targets never constrain the solver. Energinet production and Great Belt observations come from distinct fields in the same archive. |

The dated registries preserve the four market partitions, market time unit and commercial links from the original hypothesis. In each window A44 verifies the identity and clock of all 18 split price zones. A31 verifies 16 Italian directional capacity series including the two SACOI legs. Variable blocks stop at the end of their stated period. A missing fixed point, invalid quantity, duplicate or unverified delivery date aborts import. Only preceding-week prices reach Swedish reservoir calibration. Study prices are attached after clearing and independently rechecked against the original XML before comparison.

Assignments cover 294 Norwegian, 215 Swedish, 60 Danish and 592 Italian buses. The 2022 polygons remain geographic candidates used in both reconstructions. The [Fingrid–Statnett agreement](https://www.fingrid.fi/globalassets/dokumentit/fi/kantaverkko/kantaverkon-kehittaminen/osa-pohjoismaista-sahkojarjestelmaa/appendix-1-9-to-soa-annex-os-v4.pdf#page=20), [Fingrid's description of the Finland–Norway link](https://www.fingrid.fi/en/news/news/2023/change-in-the-handling-of-transmission-capacity-between-finland-and-norway-from-early-2024/) and [Statnett's market boundaries](https://www.statnett.no/for-aktorer-i-kraftbransjen/systemansvaret/for-aktorer-i-kraftmarkedet/) support the Utsjoki country correction and the Blåfalli and Mauranger terminal treatment. These sources cannot certify every mapped bus, every generating unit or the historical network snapshot.

### Acquisition log

All intervals below are UTC. A date range includes its last calendar day unless an end time is given. Source files remain unmodified. Keep captured receipts with the inputs and review provider terms before redistribution.

- **Sweden.** eSett EXP16 lacked SE3 offshore wind in 1,064 quarters from 1 July 22:00 to 12 July 23:45 and SE4 nuclear in 188 quarters from 2 November 00:00 to 3 November 22:45. In every case the other nonnegative reported components summed exactly to the decimal MWh total. Each residual is recorded as an inferred zero. This rule cannot fill a nonzero residual, multiple partially missing categories, or a wholly unreported category.
- **Norway.** The ENTSO-E A09 schedule from NO2 to NO5 for 6–12 July returned HTTP 599 in the first meter capture. A separate retry obtained all four directional A09 and A11 documents. The failed receipt remains available. Only A11 is used as the measured flow.
- **Denmark.** Energinet ProductionConsumptionSettlement returned HTTP 429 for 6–12 July and the 2–8 and 9–15 November requests. Retries honored the provider's delay and recovered 336 zone-hour records per week. DK1 and DK2 endpoints are compared separately against hourly means of four simulated quarters.
- **Albania and Ukraine.** For both 29 June–12 July and 2–15 November 2026, Energy-Charts returned HTTP 400 for Albania's public_power and cbet requests, and HTTP 404 for Ukraine's public_power request. Both remain grid-only. The responses establish an access gap for these requests. They do not establish nonpublication.
- **Moldova.** The Energy-Charts public_power archive omitted 45 hourly starts from 29 June 00:00 through 30 June 20:00. This restricts calibration. It does not remove any July scoring quarters.

### November Danish substitution

Energy-Charts public_power for Denmark returned 224 of 1,344 expected quarters. The gap begins 4 November 2026 at 08:00 and extends to 16 November 00:00 exclusive. A75/A16 generation by type for DK1 and DK2 ended at the same time. Requests restricted to the missing interval returned HTTP 200 with acknowledgement 999 and no series in either zone. Danish eSett EXP16 reports only an aggregate in the other category. This cannot identify missing generation by fuel.

Before November scoring, [the common source adapter](../euroenergy/danish_replay.py) pinned both Danish A65/A16 hourly load documents and two Energinet settlements. The 336 hourly sums of DK1 and DK2 provide national load, then the split case uses eSett EXP15 consumption shares as designed. All 224 overlapping quarter values agree with the original national source within 0.05 MW. On the same 56 hours, eSett aggregate consumption differed from the original national series by 285 MW MAE.

All cases use hourly Energinet production as the realized onshore wind, offshore wind and solar proxy throughout this November window. On the 56 overlapping hourly means, the differences from Energy-Charts were 58, 302 and 85 MW MAE respectively. Each hour's value is held only inside that hour. The national dispatchable peak rule uses the 224 available calibration quarters. Missing Danish generation by fuel stays excluded from generation scoring. These limitations affect every November case and preclude a claim of fully matched input quality across seasons.

## Readiness

Use the frozen studies to compare how market partitions change simulated prices, dispatch and grid flows. The national case remains a control. The joint case represents all four priority partitions. Keep the Sweden–Italy case separate because it changes the load definition. The market balance residual recomputed from exports was below 0.000000001 MW in all six runs.

The following limitations constrain use in decisions.

- **High prices and supply adequacy.** Large November underpricing and modeled shortages in areas with fixed trades rule out a claim of calibrated market prices. Use the March development data for changes to offers and boundary conditions, then reserve new validation periods before examining outcomes.
- **Physical interpretation.** Historic station and generator assignments, demand distribution and transfer ratings still require independent evidence. The conditional DC solutions support discrepancy analysis. They cannot establish actual loading on each network element.
- **Forecast readiness.** The retrospective A44 documents establish the delivery record. Neither the actual auction closure on each delivery date nor a complete original publication and revision history follows from these records. The forecast release decision remains separate.

## Reproduction

Run from the repository root with the [replay prerequisites](replay.md), Shapely, openpyxl and the original local network, geographic sources and 2024 Terna GenerationPlants workbook. The [Norwegian setup](zonal-replay.md#reproduction) supplies the geographic evidence files. The [A44 and A31 audit](replay.md#independent-web-api-archives) identifies both capture-01 directories and their exact hashes. Fresh API responses can carry different creation times or revisions. Capture new versions separately. The pinned workflow rejects replacements.

The following commands describe acquisition into empty folders. Skip completed archives and geographic preparations. Keep the ENTSO-E API key in the local environment and out of logs. The Energy-Charts downloader spaces requests by endpoint. Allow time for provider throttling. Verify individual receipts before proceeding.

```powershell
$plan = 'data/independent-replay-2026.json'
$geo = 'data/local/independent-2026'
$raw = 'data/raw/nordic-independent'
python -m scripts.prepare_independent_geography --output $geo
python -m scripts.prepare_independent_geography --output $geo --crosswalks
python -m euroenergy.independent_inputs --plan $plan --root data
python -m euroenergy.independent_inputs --plan $plan --root data --danish-only
python -m euroenergy terna-archive --independent
$windows = (Get-Content -Raw $plan | ConvertFrom-Json).windows
foreach ($w in 'july','november') {
    $from = ([datetimeoffset]$windows.$w.start).UtcDateTime.ToString('yyyy-MM-ddTHH:mmZ')
    $until = ([datetimeoffset]$windows.$w.end_exclusive).UtcDateTime.ToString('yyyy-MM-ddTHH:mmZ')
    python -m euroenergy zonal-archive --registry "$geo/$w/NO.json" --output "$raw/$w/no"
    python -m euroenergy settlement-archive --registry "$geo/$w/SE.json" --output "$raw/$w/se"
    python -m euroenergy settlement-archive --registry "$geo/$w/DK.json" --output "$raw/$w/dk"
    python -m euroenergy svk-meters --start $from --end $until --output "$raw/$w/se-meters"
    python -m euroenergy zonal-archive --registry "$geo/$w/NO.json" --output "$raw/$w/no-meters" --meter-pair NO5 NO2 --meter-start $from
}
python -m euroenergy zonal-archive --registry "$geo/november/DK.json" --output "$raw/november/dk-entsoe"
```

For the recorded July retry use the same meter command with `--output "$raw/july/no-meters-retry-1"` and `--meter-start 2026-07-06T00:00Z`. The loader uses the complete retry folder when present. Never merge partial responses from different attempts.

To rebuild from the captured inputs offline, set a fresh output directory. Each replay includes one European grid snapshot twelve hours after the start. Reported run times exclude scoring and the subsequent regional grid studies. Timings are local wall-clock observations subject to concurrent activity.

```powershell
$out = 'outputs/data-foundation/independent-check'
foreach ($w in 'july','november') {
    foreach ($case in 'national-eur','sweden-italy','joint','compare') {
        python -m scripts.run_independent_replay --window $w --case $case --output $out
        if ($LASTEXITCODE -ne 0) { throw "Replay failed for $w $case" }
    }
    foreach ($country in 'DK','SE','NO','IT') {
        python -m scripts.run_independent_meters --window $w --country $country --output $out
        if ($LASTEXITCODE -ne 0) { throw "Meter check failed for $w $country" }
    }
}
python -m scripts.report_independent_replay --root $out --output "$out/report.json"
python -m pytest -q -rs --tb=short
```

Each case writes a source inventory, native price evidence, market dispatch, price and spread scores, coverage and elapsed seconds. The common comparison verifies original observations, market energy balances and the fixed panel before regional processing. Regional output retains each signed trace, boundary adjustment, feasibility flag and timing. Run-specific hashes and elapsed times may differ on reproduction. Compare numerical results on the same recorded inputs.

## Compatibility checks

The [reproduction record](benchmarks/replay-compatibility-2026.json) checks two separate workflows. The March [price-driver study](pilot-validation.md#controlled-price-driver-results) reruns the original 14 cases over 672 quarters. It compares all four output files with the earlier capture, matches 22,176 baseline prices to the replay and checks reported differences and interactions for 310,464 zone-quarters. Fixed transfers must match the source schedules in every case.

The second check reads the [continuous TYNDP scenario](pilot-validation.md#revised-continuous-scenario-through-2050) from its existing archive. It verifies market balance, bounds and storage continuity over all committed quarters, then checks the input, archive and index digests against the earlier audit. The 120 planning areas in this scenario are separate from the historical bidding-zone partitions. Passing this check establishes archive compatibility. It cannot validate 2050 price accuracy or establish that a 47-area historical partition can be extended unchanged to 2050.

The fresh audit matched the original physical report over 8,794 windows, 844,224 quarters, 141 stores and 173,852 weighted demand-response limits. Maximum market balance error was below 0.000000003 MW. The run required no artificial supply or absorption, but accumulated 69.56 TWh of modelled unserved demand. The scenario therefore remains unsuitable for a claim of calibrated supply adequacy.

From the repository root, use a fresh output directory with the earlier local reference studies available. Here `$out` is the directory from the preceding example.

```powershell
$long = 'outputs/data-foundation/commodities/other-non-res'
python -m euroenergy price-drivers --replay-dir outputs/europe-march-2026 --cases data/price-driver-cases.json --output "$out/march-drivers"
python -m euroenergy scenario-audit --scenario-dir "$long/continuous-2026-2050-resumed" --inputs "$long/continuous-inputs/scenario.json" --output "$out/scenario-audit.json"
python -m scripts.audit_replay_compatibility --root $out --output "$out/compatibility.json"
```
