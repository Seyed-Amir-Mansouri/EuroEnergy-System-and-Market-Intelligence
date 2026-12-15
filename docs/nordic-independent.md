# Independent Nordic reconstruction

The [comparison design](../data/nordic-independent-2026.json) was frozen in `82802b6` before collecting these observations. It tests the price and physical flow hypotheses developed in [March](nordic-domain.md) and [the Swedish demand comparison](swedish-demand.md). The [July and November comparisons](independent-replay.md) retain their original definitions and results.

All periods start at 00:00 UTC and include the last date shown. Each week has 672 quarter hours. The last Sunday in October contains 100 local quarters in Stockholm. Both occurrences of the repeated hour keep their UTC identities.

| Calibration in 2026 | Evaluation in 2026 | Market constraints | Projectable border quarters | Unavailable |
| --- | --- | ---: | ---: | ---: |
| 17–23 August | 24–30 August | 81,520 | 24,864 | 0 |
| 12–18 October | 19–25 October | 71,092 | 24,324 | 540 |

## August results

The [18-case report](benchmarks/august-2026-nordic-replay.json) contains the national and joint controls, both Swedish load treatments, three Norwegian offer methods and three transfer models. It includes the two hypotheses named before collection. No parameters or defaults were chosen using these outcomes.

The first two columns of errors are in €/MWh. Other errors are in MW. The price panel has 25,536 observations and 11,424 spreads. The generation panel has 197,427 country and fuel observations, or 132,285 after removing realized production proxies. Exchanges cover 18,144 free commercial observations. The physical comparison uses 8,064 signed border observations. Dashes indicate that the national model has no matching Nordic projection.

| Model | Price MAE | Spread MAE | Generation MAE | Excluding proxies | Exchange MAE | Meter MAE |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| National control | 78.63 | 17.60 | 268.69 | 401.00 | 1,149.32 | — |
| Joint transport reference | 77.73 | 17.88 | 265.59 | 396.37 | 1,150.00 | 590.21 |
| Prespecified price case | 73.27 | 12.14 | 263.40 | 393.11 | 1,146.57 | 542.54 |
| Prespecified meter case | 76.64 | 17.11 | 256.39 | 382.64 | 1,103.16 | 414.85 |

- **Price hypothesis.** Norwegian reservoir blocks, settlement shares and retained external limits reduced European price MAE by €4.46/MWh relative to the joint reference. Nordic price error fell from €49.56 to €37.15/MWh. The case increased NO2 exchange projection errors against Germany–Luxembourg and western Denmark.
- **Meter hypothesis.** Fixed offers, observed Swedish load and retained external limits reduced quarterly physical MAE by 175.37 MW relative to the joint reference. The same network and offers with settlement shares gave 420.90 MW. The incremental improvement from Swedish load was 6.05 MW. It reassigned 43.91 GWh among Swedish areas without changing the national total. Great Belt hourly errors rose from 268.7 to 409.2 MW at the western end and from 266.8 to 407.9 MW at the eastern end.
- **Market feasibility.** All runs left 105.29 GWh of modeled demand unserved. In the joint control, Ireland accounted for 60.36 GWh and Moldova for 38.42 GWh. There was no artificial supply or absorption. The diagnostic exclusion therefore leaves all 672 quarters. The largest recomputed area balance error was below 0.00000002 MW. The transport reference violated 10,415 Nordic constraints when assessed retrospectively. Neither prespecified flow-based case violated any.
- **Projection check.** Applying the coefficients to JAO's published positions reproduced its 49,728 directional flows within 0.000006 MW. The resulting projections still differed from independent meters by 95.51 MW MAE. Published positions and flows were used only for evaluation. Border projection residuals and market balances are separate quantities.
- **Timing.** The national and joint controls took 38.1 and 49.6 seconds including one grid snapshot. Re-clearing and verifying 672 quarters took 11.7 seconds for the transport reference, 19.2 seconds for the price case and 17.4 seconds for the meter case. These local runs overlapped other work. Acquisition, scoring and file export are outside the re-clearing times.

## Native observations and grid assignments

The [cross-source check](source-inventory.md#nordic-observations-and-national-controls) rebuilds the two evaluation weeks without filling any missing load. The table shows mean absolute differences in MW against Energy-Charts national demand. These differences measure agreement between sources that can share upstream observations. They do not measure forecast accuracy.

| Zonal sum compared with national demand | 24–30 August | 19–25 October | Common intervals, August / October |
| --- | ---: | ---: | --- |
| Norway, ENTSO-E A65 | 0.024 | 0.025 | 672 / 672 quarters |
| Sweden, ENTSO-E A65 | 0 | 0 | 672 / 672 quarters |
| Sweden, eSett EXP15 | 265.75 | 382.14 | 672 / 672 quarters |
| Denmark, eSett EXP15 | 202.24 | 315.35 | 672 / 656 quarters |
| Denmark, Energinet gross consumption | 365.05 | 299.21 | 168 / 164 hours |

Swedish A65 preserves the national total in every quarter. Using A65 in place of eSett shares moves **43.91 GWh** between Swedish areas in August and **50.30 GWh** in October. Each movement counts once, as half the sum of absolute zonal differences in MWh. The August result reproduces the published allocation. October measures input disagreement only. The Danish alternatives differ enough from national load that substituting either series would change the comparison.

The [ENTSO-E inventory](benchmarks/nordic-independent-entsoe-2026.json) verifies 76 A44 day-ahead price documents and 32 A31 Italian capacity documents, with 1,344 native quarter hours each. These include the calibration weeks. The importer checks the document and receipt hashes, zone identifiers, units, auction sequence, revisions and every delivery interval. It uses only the preceding week for price calibration.

The [bus audit](benchmarks/nordic-independent-geography-2026.json) checks both periods against the operating replay network. The counts below are identical in both windows. The electrical corrections put Utsjoki in Finland and preserve the two Norwegian terminal assignments. The Messina cut is a zero-injection reporting choice. The separate French SACOI transit bus is outside these country counts. A complete computational mapping leaves the polygon and inferred assignments unconfirmed.

| Country | Buses | Electrical terminal evidence | Polygon candidates | Connectivity inferences | Reporting cuts |
| --- | ---: | ---: | ---: | ---: | ---: |
| Norway | 294 | 2 | 286 | 6 | 0 |
| Sweden | 215 | 0 | 205 | 10 | 0 |
| Denmark | 60 | 0 | 43 | 17 | 0 |
| Italy | 592 | 0 | 583 | 8 | 1 |

Use the [earlier replay prerequisites](independent-replay.md#reproduction) and the original local geographic sources. The first command runs offline. Add `--acquire` for missing ENTSO-E files and set `ENTSOE_API_KEY` locally. Use `--attempts 2` on a later pass to retain and retry transient failures. A new response can have a new identity and cannot replace a pinned snapshot. Build registries and crosswalks into a fresh directory only. The final verification can be repeated independently.

```powershell
$geo = 'data/local/nordic-independent-2026'
$out = 'outputs/data-foundation/nordic-independent-2026'
python -m euroenergy.nordic_panel --output "$out/entsoe-check.json"
python -m scripts.prepare_independent_geography --nordic --output $geo
python -m scripts.prepare_independent_geography --nordic --output $geo --crosswalks
python -m scripts.prepare_independent_geography --nordic --output $geo --verify-assignments "$out/assignments.json"
```

## Meter evidence and data access

The [meter inventory](benchmarks/nordic-independent-meters-2026.json) verifies 8,064 physical cut-quarters and 336 native Great Belt end-hours in **each** week. A11 supplies nine signed cuts. Svenska kraftnät supplies the three internal Swedish cuts, independently checked against A11 to within 0.005001 MW. The SE3–SE4 projection adds the separate SouthWest Link. Great Belt comparisons require four retained simulated quarters for each observed hour, with separate west and east observations.

- **ENTSO-E A09.** The NO1 to NO3 day-ahead schedule request for 17–30 August 2026 UTC returned HTTP 599. The complete Norwegian capture was repeated into `august/no-retry-1`. All 38 requests succeeded. Both original and retry receipts are pinned. The solver uses only the retry.
- **Energinet ProductionConsumptionSettlement.** Requests for 24–30 August, 12–18 October and 19–25 October 2026 UTC returned HTTP 429. Following the provider's 300-second retry instruction resolved each request. The four calibration and evaluation files together contain 1,344 area-hour records.
- **Energy-Charts.** For 17–30 August and 12–25 October 2026 UTC, Albanian `public_power` and `cbet` returned HTTP 400 and Ukrainian `public_power` returned HTTP 404. The two countries remain outside the modeled market. No load or production was invented.

## October national inputs

The [national control audit](benchmarks/nordic-national-controls-2026.json) verifies the August control and records October as **incomplete**. The October attempt failed the 38-zone check because BG, DK1 and DK2 were absent. Energy-Charts returned files for both countries, with gaps exceeding the existing three-hour interpolation limit. ENTSO-E A65 actual load confirmed the same missing hours. Repeating the request for just 24–25 October UTC reproduced every overlapping value and gap.

| Load | First missing quarter UTC | Last missing quarter UTC | Missing quarters | Available quarters compared | Largest absolute difference |
| --- | --- | --- | ---: | ---: | ---: |
| Bulgaria | 24 Oct 21:00 | 25 Oct 02:45 | 24 | 1,320 | 0.04967 MW |
| Denmark, DK1 plus DK2 | 24 Oct 23:00 | 25 Oct 02:45 | 16 | 1,328 | 0.05000 MW |

Energinet's `GrossConsumptionMWh` was available for both areas. It differed from the original national source by 221.91 MW MAE over 332 available hours. The [Energinet data catalog](https://www.energidataservice.dk/Data_catalog_EN.pdf#page=6) describes gross consumption as a production and exchange calculation. No substitution was made. Neither the calibration design nor the comparison geography has been changed. A complete joint study would additionally require offset evidence for Italian demand and the missing Norwegian projections.

For fresh A65 captures use the first two commands below in separate empty archive directories. The final command verifies the pinned inputs and original national exports, writes both statuses, and exits with code 1 while October is incomplete. An absent score is never interpreted as zero.

```powershell
python -m euroenergy.october_load
python -m euroenergy.october_load --focused
python -m euroenergy.nordic_controls --controls outputs/data-foundation/nordic-independent-2026/controls-01 --output outputs/data-foundation/nordic-independent-2026/national-controls.json
```

## Italian demand and the autumn clock change

The [clock audit](benchmarks/october-2026-italian-clock.json) covers the 12–25 October UTC input archive. Terna's October `TotalLoad` workbook contains 2,980 quarter hours per zone. The 25 October 02:00, 02:15, 02:30 and 02:45 local labels each occur twice per area without an offset. This affects **00:00–01:45 UTC**. The Download Center CSV also lacks offsets. The JSON request returned HTTP 500. Terna's [Total Load API](https://developer.terna.it/docs/apis_catalog/load/Total_Load) lists explicit offsets and requires OAuth 2.0. The unauthenticated request for 25 October 2026 returned HTTP 401 at 00:06:25 UTC on 15 December 2026. No Terna credentials were configured.

The audit compares each local pair without assuming file order. Neither the ENTSO-E A65 actual series (A16) nor the day-ahead load series (A01) matches Terna's repeated-hour values to within half a megawatt in any of the seven zones. Both archives are used for clock checks only. The joint October control and its 18 combinations require unambiguous Terna demand shares. They remain unavailable until those timestamps can be resolved. Network evidence and meter coverage can be checked independently. The national load gaps are documented above. Do not select a different week or silently substitute another demand series.

The first command acquires the August and October workbooks. Use `--acquire` with the second command only for a fresh capture of the 14 independent A65 documents.

```powershell
python -m euroenergy terna-archive --nordic
python -m euroenergy.italian_clock --output outputs/data-foundation/nordic-independent-2026/italian-clock.json
```

## Market constraints and physical projections

The [JAO audit](benchmarks/nordic-independent-jao-2026.json) checks 252 batches including 31 net position coordinates and 37 border monitors in both directions. Only the nonredundant constraints and border coefficients from the final capacity calculation can enter the simulation and projection. The published positions and flows are for later validation. Their archive checks establish delivery coverage and file integrity. They do not measure market or meter accuracy.

**NO2–NO5.** JAO marks both directions of this border `Out` for 540 quarters from 19 October at 07:00 through 24 October at 21:45 UTC. The [Nordic publication handbook, page 12](https://publicationtool.jao.eu/PublicationHandbook/Nordic_PublicationTool_Handbook_v1.8.1.pdf#page=12) classifies this status as invalid. All 31 shift factors and the corresponding published flows are absent. No physical outage or zero exchange can be inferred. Retain the remaining 132 projections and report the gap alongside the meter coverage. A comparison requiring every border in every quarter remains incomplete.

Recheck the local archives with the last command below. For a fresh acquisition, the loop uses the pinned plan and skips existing captures. Choose a new output file on each audit. New captures can have different retrieval times and checksums.

```powershell
foreach ($window in 'august','october') {
    foreach ($kind in 'domain','monitor','positions','outcome') {
        python -m euroenergy.nordic_archive --acquire --window $window --kind $kind
        if ($LASTEXITCODE -ne 0) { throw "Review $window $kind" }
    }
}
python -m euroenergy.nordic_domain_audit --output outputs/data-foundation/nordic-independent-2026/jao-check.json
```

## Published projections and meter readings

The [three-week source comparison](benchmarks/source-inventory-jao-2026.json) uses JAO’s published net positions and border flows. Applying the published coefficients and offsets to the net positions reproduced every available direction within 0.000031 MW. That checks the arithmetic and sign conventions. The following comparison with physical meters shows how much discrepancy remains even with the published market results.

| Week in 2026, UTC | Constraints checked | Published directions checked | Meter comparisons across 12 cuts | MAE in MW | Great Belt west / east MAE in MW |
| --- | ---: | ---: | ---: | ---: | ---: |
| 23–29 March | 79,228 | 49,728 | 7,836 | 139.11 | 132.22 / 130.26 |
| 24–30 August | 81,520 | 49,728 | 8,064 | 95.51 | 145.21 / 145.13 |
| 19–25 October | 71,092 | 48,648 | 7,524 | 100.00 | 192.03 / 193.92 |

March lacks 76 meter readings on each of three Swedish cuts. October has all 8,064 meter readings. The 540 unavailable NO2–NO5 projections leave only 132 comparable quarters on that link. Both series omit the unmatched quarters from the error calculation. Each Great Belt terminal has 168 hours per week and a separate comparison against four-quarter means. The quarterly MAE excludes those hourly readings.

The largest mean absolute discrepancy was on SE1–SE2 in March and October and SE2–SE3 in August. Differences in coverage limit comparisons across weeks. This check provides no October EuroEnergy dispatch or price score and changes no model settings. [Reproduction commands](source-inventory.md#reproduction)

## Reproduce the comparison

Use the fresh acquisition commands below only for missing sources. Keep each complete capture intact. The original source receipts remain necessary for exact reproduction. Commands assume the network, dated registries, JAO, Italian workbooks and A44/A31 archives above are available. The archive scripts use the UTC bounds from the plan.

```powershell
$plan = 'data/nordic-independent-2026.json'
$geo = 'data/local/nordic-independent-2026'
$raw = 'data/raw/nordic-independent'
$out = 'outputs/data-foundation/nordic-independent-2026'
python -m euroenergy.independent_inputs --nordic --plan $plan
python -m euroenergy.independent_inputs --nordic --plan $plan --danish-only
foreach ($w in 'august','october') {
    python -m euroenergy settlement-archive --registry "$geo/$w/SE.json" --output "$raw/$w/se"
    python -m euroenergy settlement-archive --registry "$geo/$w/DK.json" --output "$raw/$w/dk"
    python -m euroenergy zonal-archive --registry "$geo/$w/NO.json" --output "$raw/$w/no"
    python -m euroenergy zonal-archive --registry "$geo/$w/SE.json" --output "$raw/$w/se-entsoe"
}
python -m euroenergy svk-meters --start 2026-08-24T00:00Z --end 2026-08-31T00:00Z --output "$raw/august/se-meters"
python -m euroenergy svk-meters --start 2026-10-19T00:00Z --end 2026-10-26T00:00Z --output "$raw/october/se-meters"
python -m euroenergy.nordic_meter_panel --acquire --output "$out/meter-inventory.json"
```

Omit `--acquire` for offline meter verification. The original August retry used the same Norwegian command with `--output "$raw/august/no-retry-1"`. For a new solve pick an unused output directory. The study inputs are held fixed. Timings and dependent checksums can change. To reproduce the report exactly from the original solution files, use `controls-01/august`, `august/settlement-01` and `august/swedish-01` under `$out` as the three input paths to the final command.

```powershell
$target = "$out/reproduction"
$ref = "$target/controls/august"
$jao = 'data/raw/jao/nordic-independent-2026/august/capture-01'
foreach ($case in 'national-eur','joint','compare') {
    python -m scripts.run_independent_replay --window august --case $case --output "$target/controls"
    if ($LASTEXITCODE -ne 0) { throw "Incomplete August $case" }
}
python -m euroenergy.nordic_replay --window august --reference $ref --folder $jao --output "$target/settlement"
python -m euroenergy.nordic_replay --window august --reference $ref --folder $jao --output "$target/swedish" --swedish-archive "$raw/august/se-entsoe"
python -m euroenergy.nordic_independent_validation --window august --reference $ref --settlement "$target/settlement" --swedish "$target/swedish" --output "$target/results.json"
```

This study uses historical reconstruction inputs. Original publication and revision times remain unverified. It cannot certify day-ahead forecast accuracy or unlock the [Germany–Luxembourg holdout](pilot-validation.md).
