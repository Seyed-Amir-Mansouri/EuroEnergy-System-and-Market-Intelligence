# Cross-source evidence for European electricity studies

The [current inventory](benchmarks/source-inventory-annual-capacity-2026.json) verifies 16,369 records, including 36 [annual capacity documents](annual-capacity.md). It distinguishes facility ratings from individual machines and excludes repeated years and contradictory readings. None of these documents establishes forecast eligibility.

The [independent register inventory](benchmarks/source-inventory-independent-configuration-2026.json) checks 16,333 records. The [independent production register comparison](independent-configuration.md) adds 252 A95/B11 documents to the four additional national panels. It separates raw quantities from screened capacity and excludes 42 Italian documents with inconsistent scale from quantitative use. No source is eligible for day-ahead forecast training in this inventory.

The [December 2026 inventory](benchmarks/source-inventory-2026.json) checks the source chain for historical replay, DE-LU forecast development and the continuous planning case. The common schema is `euroenergy.source/1`. Its 6,581 records count different kinds of evidence. A weather feature for one day, an outage segment at one cutoff, a market document and a group of annual profiles each count as one record. The total cannot measure European data completeness.

| Evidence | What the check establishes | Remaining limits |
| --- | --- | --- |
| 198 [ENTSO-E documents](swedish-demand.md#interface-and-scope) | The six products retain the original geography, native interval, units, gaps, rights statements and request receipts. Eight repeat captures agree, leaving 190 distinct delivery scopes. | The archive covers selected Norwegian and Swedish observations and July and November comparisons. A document revision alone cannot establish initial publication. |
| 102 NOAA GFS runs | All 4,080 GRIB slices in 1,020 lead objects pass checks on run time, lead, field, height, grid, unit, byte range and checksum. The three derived features reproduce 29,364 saved values across 9,788 quarters within an absolute tolerance of 1e-10. | The source cadence is three hours. Temperature and wind are interpolated. Radiation uses adjacent three-hour averages. The nine sampling locations approximate the zone. |
| Five ENTSO-E generation outage archives | The January–12 April 2026 delivery study uses the UTC monthly archives from December 2025 through April 2026. All 5,961 active segments for 135 units agree with the saved daily snapshots. There are 1,262 distinct visible notice versions. For 181 notices, different versions were visible on different days. | The source reports the publication time of each version. The absence of a notice does not establish a unit's availability. |
| Six planning years | The workflow checks 23 raw files, 92 normalized inputs and four hourly conditioning files. It validates 320 demand series and 1,213 renewable series of 8,760 hours each, 758 storage rows and 1,077 thermal cost rows across the six years. | The annual profiles use a standard year. The TYNDP case conditions on published model outputs. Neither the native profiles nor the commissioning assumptions constitute observed quarter-hour history. |

## French regional extension

The [regional audit](french-spatial.md) adds 216 RTE series records to the base inventory. Nine fields across 12 regions and two weeks make **6,797 evidence records** in the expanded build. All original 6,581 records matched field for field. The 216 additional records produced the same digest as the [separate spatial verification](benchmarks/march-2026-french-spatial.json). Each retains its half-hour resolution and consolidated status. RTE combines measurements and estimates. The capture time cannot establish original availability.

The preceding week permits historical reconstruction only. Regional physical exchange is validation-only in both weeks. For 23–29 March 2026 UTC all fields are validation-only. The source contract rejects any attempt to mark them eligible for the day-ahead forecast.

The [independent French comparison](france-independent.md) adds 774 RTE field records and 36 directional A11 documents. The [expanded inventory](benchmarks/source-inventory-france-2026.json) checks 7,607 records against the previous 6,797 and both evidence batches from the replicated study. It preserves all preceding rows in order. The three rejected regional products remain in the exclusions, outside the count. The weather and planning manifests are unchanged.

The expanded build covers 234 ENTSO-E documents and 226 distinct delivery scopes. The 36 new A11 documents contain **18,144 native observations**. Twenty-four documents contain 672 quarter-hours each and 12 contain 168 hours each. An observed hour covers four quarters of elapsed time but contributes just one observation. The common schema keeps regional evaluation fields and physical exchanges restricted to validation. Only the two fresh weeks use national observations for conditional allocation. Neither timestamps nor API document versions establish original availability.

The [nuclear extension](benchmarks/source-inventory-france-nuclear-2026.json) verifies 141 further historical outage segments across seven UTC days. It rebuilds 57 French unit histories using the six generation outage files and the registered W-EICs. Their applied records match the [March replay](france-nuclear.md). The resulting **7,748 records** preserve all 7,607 earlier rows, including the original five-file DE-LU development experiment. Matching an earlier experiment verifies reproducibility. The [revision audit](outage-revisions.md) found 316 stale segments in the five-file DE-LU reconstruction when it followed notices into the May archive.

## Nordic observations and national controls

The [August and October inventory](benchmarks/source-inventory-nordic-2026.json) verifies **8,119 records**. The first 7,748 rows match the nuclear extension in order and content. The new archive covers 17–30 August and 12–25 October 2026 UTC. Each period contains a calibration week followed by a separate evaluation week. The [frozen study](nordic-independent.md) retains its original configurations and scoring rules.

| Additional evidence | Records | How the inventory counts them |
| --- | ---: | --- |
| A44 prices and A31 offered capacity | 108 | 38 price zones and 16 directed Italian legs per period. The two SACOI legs share a transit point outside the price panel. Only the preceding week supplies price calibration. |
| Norwegian and Swedish A65 load, A75 generation and A09 schedules | 148 | 18 actuals and 56 directional captures per period. The two archives share eight directions. Their values agree on all 1,344 quarters. Each period contributes 36 distinct quarter-hour schedules and 12 hourly schedules. |
| A11 physical flows | 48 | 24 directions per evaluation week. Six directions cross-check Svenska kraftnät’s three signed internal flows. |
| October clock and gap checks | 17 | Seven Italian actual loads and seven day-ahead load forecasts retain separate process codes. Three hourly actual-load documents cover Bulgaria and both Danish zones. The additional 48-hour queries repeat the same values and gaps and count only as corroboration. |
| eSett | 24 | Six market balance areas per period, with withdrawals and generation measured in MWh per quarter. The conversion to MW reverses the withdrawal sign. The Danish generation product reports only the category “other”. |
| Energinet and Svenska kraftnät | 26 | Eight Danish generation records group four technologies each. Those records, eight gross consumption series and four Great Belt terminal series retain native hours. Six Swedish flow series retain native quarters. |

Through the Nordic extension the ENTSO-E inventory counts **555 documents and 531 distinct delivery scopes**. Repeated schedule captures contribute one set of intervals. Distinct scopes can cover the same time for different uses. The [national comparison](nordic-independent.md#native-observations-and-grid-assignments) checks each underlying manifest and reconstructs the bus assignments for 18 market areas. It records missing intervals, failed requests and the hashes of the files that were available. None of the 8,119 records establishes eligibility for day-ahead prediction.

## Nordic market constraints and physical flows

The [JAO extension](benchmarks/source-inventory-jao-2026.json) adds 378 batches to the 8,119 preceding records and preserves their order. The three delivery weeks are 23–29 March, 24–30 August and 19–25 October 2026 UTC. Each has 672 quarters. These four products have separate uses.

| JAO product | Batches per week | Permitted use |
| --- | ---: | --- |
| Nonredundant constraints | 56 | Historical market clearing with remaining available margins in MW and dimensionless power transfer distribution factors |
| Border monitors | 28 | Projecting flows from net positions using the published coefficients and offsets |
| Post-clearing net positions | 14 | Checking signs, identities and margins across 12 real zones and 19 virtual coordinates |
| Post-clearing border flows | 28 | Comparing the projected flows with published market results and separate physical measurements |

The audit loads the first two products before opening either post-clearing product. It checks each request and response, the 31 coordinates, both directions on 37 monitors and the number of usable observations. Unavailable coefficients and corresponding flows remain missing. Each batch retains its last modification and retrieval timestamps. Neither establishes the complete revision history. The [meter check](nordic-independent.md#published-projections-and-meter-readings) uses no simulated market case.

## National observations and trade

The [five-period inventory](benchmarks/source-inventory-national-2026.json) verifies **11,556 records**. The first 8,497 match the JAO build. Another 3,045 describe national and price series from Energy-Charts, NESO and Elexon. Fourteen new ENTSO-E documents bring the Web API inventory to 569 documents in 545 delivery scopes. The extension covers 3,068,217 observed native values. Repeating a value across its delivery interval gives 4,063,291 quarter-hour slots across series, including overlapping sources. This count measures time coverage.

Of the 3,045 series, 2,866 have complete native coverage and 177 have gaps. Both Latvian battery series in November contain only null values. The checks distinguish absent timestamps from nulls, preserve signed withdrawals and convert country imports from GW to MW. They exclude residual load and the two derived renewable shares. Ten British interconnector series per window remain separate from generation. The [Elexon check](data-sources.md#great-britain-settlement-and-publication-times) preserves the selected publication times. A local file timestamp establishes neither first publication nor permission to redistribute. The archive flags 26 March series for private and internal use.

### June and September extension

The [seven-period inventory](benchmarks/source-inventory-routing-2026.json) verifies **12,757 records** and preserves the first 11,556 in order. The extension covers 1–14 June and 7–20 September 2026 UTC, including calibration. Energy-Charts, NESO and Elexon supply another 1,193 series with 1,195,774 observed native values. Across these series, 1,114 are complete, 77 are partial and two are empty. The two empty series are Greek battery production and consumption in June. All 336 native hours in each are present with null values. Reuse requires review of provider terms.

The British check independently reconstructed 26,880 quarter-hour input values. Eighty selected Elexon rows in June were published after their delivery interval ended. None were late in September under the same test. The captured files contain no additional versions for either window. Their revision histories remain unverified.

Eight directional ENTSO-E documents cover DE-LU and SE4, bringing this inventory to 577 Web API documents in 553 delivery scopes. All four A09 schedules and four A11 meter series are complete. The [separate market and regional evidence](routing-independent.md) remains outside those counts. The table compares each country's national report of commercial exports from DE-LU to SE4 with the day-ahead schedule. The last column compares the schedule with metered physical flow.

| Dates in 2026, UTC | Conflicting quarters out of 672 | German report MAE, MW | Swedish report MAE, MW | A09 vs A11 MAE, MW |
| --- | ---: | ---: | ---: | ---: |
| 1–7 June | 223 | 3.98 | 119.72 | 12.11 |
| 8–14 June | 230 | 3.16 | 128.71 | 13.03 |
| 7–13 September | 0 | 0.00 | 0.00 | 0.00 |
| 14–20 September | 130 | 1.74 | 64.09 | 5.55 |

In all 583 disagreements Sweden reported zero and Germany reported a nonzero exchange. All four net series were zero throughout 7–13 September. This week cannot distinguish the reporters. In the other three weeks Germany's values tracked A09 more closely. The importer already uses the German report and retains that priority. The 67 other reciprocal reporter pairs agreed after aligning units, signs and delivery clocks. No gap or disagreement was replaced with a metered value.

### Load and generation before substitutions

Each row covers 34 reporting areas and 672 UTC quarters. Each acquisition also includes the previous seven days for calibration. The gap test applies the existing interpolation rule and counts remaining missing quarters before any independent replacement. It never writes interpolated values into source records.

| Evaluation in 2026 | Reported load quarters out of 22,848 | Short gaps | Unresolved | Generation without a matching offer category in GWh |
| --- | ---: | ---: | ---: | ---: |
| 23–29 March | 22,824 | 24 | 0 | 123.94 |
| 8–14 June | 22,117 | 7 | 724 | 126.73 |
| 6–12 July | 22,848 | 0 | 0 | 92.77 |
| 24–30 August | 22,847 | 1 | 0 | 124.04 |
| 14–20 September | 22,835 | 13 | 0 | 133.83 |
| 19–25 October | 22,706 | 34 | 108 | 138.43 |
| 9–15 November | 22,176 | 0 | 672 | 215.67 |

The October price panel already excluded scoring because of the [missing Bulgarian and Danish data](nordic-independent.md). The national archive has two more unresolved gaps outside that panel. Ireland lacks 23 October from 12:00 to 18:00 UTC and Montenegro lacks 25 October from 12:00 to 23:00 UTC. National Irish consumption and the all-island market have different boundaries. November's [Danish replacement](independent-replay.md#november-danish-substitution) remains separately identified. In the calibration week for July, Bosnia and Herzegovina and Moldova lack 104 and 316 quarters respectively.

The last column integrates reported output for other renewables, fossil peat and fossil oil shale only where observations exist. It measures the size of the unmapped categories. It gives no evidence about offer costs or dispatchable capacity. The historical configurations and scores remain unchanged.

All five archives lack Albanian Energy-Charts `public_power` and `cbet` files (HTTP 400) and Ukrainian `public_power` (HTTP 404). For 16–29 March the price endpoint returned HTTP 400 for AL, BA, GB, MD, MK and XK and HTTP 429 for GR and IT-Sicily. The inventory stores 40 euro price series and keeps UA-IPS in UAH/MWh outside euro comparisons. The [European price study](european-price-evidence.md) documents the separate price archive. The report retains the original failed requests and dates.

### Independent checks of national load gaps

The [load comparison](benchmarks/national-load-checks-2026.json) checks every reporting country with a gap in either week against actual load from the [ENTSO-E Transparency Platform](https://transparency.entsoe.eu/). The 13 country and period combinations use 15 A65/A16 documents with 9,229 native observations. Five documents for Bulgaria and Denmark had already been captured. This supplementary comparison keeps its own versioned receipts, including a separate entry for the EirGrid control area. It does not increase the count of 11,556 inventory records.

Ten fresh requests returned observations. A further request for Ireland's all-island bidding zone returned HTTP 200 with acknowledgement 999 and no series for 12 October 00:00 through 26 October 00:00 UTC exclusive. The [ENTSO-E area codes](https://m-transparency.entsoe.eu/content/static_content/download?path=%2FStatic+content%2FImportant_Changes_for_SFTP_Extracts.pdf#page=8) identify EirGrid's control area separately. The comparison queries `10YIE-1001A00010` for that area and retains the failed response for `10Y1001A1001A59C`.

| National archive with gaps, including the previous week | What the actual load comparison established |
| --- | --- |
| Greece, 16–29 March | In all 335 complete hours the national value equals the **first quarter** of the ENTSO-E hour. The mean absolute difference from the four-quarter average is 105.69 MW. ENTSO-E adds three measurements on 29 March from 01:15 to 02:00 UTC. The first quarter is missing from both sources. |
| Moldova, Serbia and Slovakia in March, Bosnia and Herzegovina and Moldova in July, Estonia in August | The same 449 quarters are absent. All complete common intervals agree within 0.05 MW. |
| Bulgaria, Denmark, Ireland, Montenegro and Spain, 12–25 October | The same 150 quarters are absent, including eight in the preceding Irish calibration week. Every comparable interval agrees within 0.05 MW. The two Danish zones must both report for a national total. |
| Denmark, 2–15 November | The sum of the two A65 zones covers 448 additional calibration quarters and all 672 evaluation quarters. All 56 overlapping hours agree within 0.05 MW. This confirms the [existing replacement](independent-replay.md#november-danish-substitution). |

EirGrid's [quarter-hour system workbook](https://www.eirgrid.ie/grid/system-and-renewable-data-reports), 2026 version 11, supplied 1,344 observations for `IE Demand`. The two downloads had identical SHA-256 hashes. The reader subtracts each row's GMT offset and checks the result against Dublin local time, preserving both occurrences of the repeated hour on 25 October. All 64 missing quarters have values in this workbook. On 640 complete common half-hours, the average of each pair of EirGrid observations differs from ENTSO-E by 46.15 MW MAE and up to 236.71 MW. Sampling just the first or second quarter gives 27.96 or 66.16 MW MAE respectively. No tested convention reconciles the series. A definition and timing reconciliation is needed before substitution.

The comparison leaves all prior scores and configurations unchanged. Treat repeated Greek load as a sampled profile in this window. A full hourly mean would require all four observations. October remains unscored.

With the original local files, including the optional `metered` dependency, run the following from the repository root. The output path must be new.

```powershell
python -m euroenergy.national_load_checks --output outputs/data-foundation/input-lineage/load-comparison.json
python -m pytest -q tests/test_national_load_checks.py
```

The check pins the first ENTSO-E archive under `data/raw/entsoe/national-load-checks-2026/capture-01` and the workbook under `data/raw/eirgrid/system-load-2026/v11`. Use the following commands for new copies only. The Web API command uses `ENTSOE_API_KEY`. New receipts have different acquisition times and need separate review.

```powershell
python -m euroenergy.national_load_checks --acquire data/raw/entsoe/national-load-checks-2026/capture-02
python -m euroenergy.national_load_checks --acquire-eirgrid data/raw/eirgrid/system-load-2026/v11-repeat-02
```

The [Greek demand replay](greek-demand.md) tests first-quarter sampling, hourly means and native quarters against the same March observations. It uses a separate A65 development capture. Bulgaria–Greece schedules and meters enter after clearing.

### Bilateral reporting and metered flows

The trade archive contains 68 pairs with reports from both sides in each period. Both sides report every quarter for 47 pairs, hourly for eight, and at different resolutions for 13. Another 14 pairs have a single reporter. These include country pairs that the market model combines or excludes. After aligning signs, 455,210 of 456,960 paired quarter-hours agree. In all 1,750 disagreements the Swedish series reported zero while Germany reported nonzero exchange. The comparison preserves both values. It cannot establish why either series reported zero.

The additional ENTSO-E requests cover both directions between DE-LU and SE4. Ten A11 physical flow and four A09 day-ahead schedule documents returned HTTP 200. Six schedules already in the preceding inventory matched the archived XML and decoded values. All 20 series cover 1,344 native quarter-hours. Net exports from DE-LU to SE4 are positive. Each figure below is mean absolute difference in MW over the 672 evaluation quarters.

| Evaluation week | German report vs schedule | Swedish report vs schedule | Schedule vs meter |
| --- | ---: | ---: | ---: |
| March | 0.99 | 34.96 | 5.32 |
| July | 0 | 0 | 0 |
| August | 0 | 0 | 0 |
| October | 3.39 | 97.50 | 7.86 |
| November | 3.52 | 139.41 | 7.44 |

The July and August weeks contain only zeros in these four series. They cannot establish accuracy under load. Germany's report is closer to the schedule in the other three weeks. The importer retains its original country priority and recognizes the alternate name for Bosnia and Herzegovina. Reversing the supplied country order reproduces all 510,720 values from commit `4f4b37d` across 76 exchange series. Physical measurements remain validation inputs.

Country totals differ from the sum of rounded partners by at most 3 MW. The separate `public_power` trade series differs from `cbet` by more than 0.5 MW on eight complete native intervals beginning on 30 June between 20:00 and 22:00 UTC. The report lists each exception. Neither series overwrites the other.

## Development boundary

Weather and outage delivery starts at 00:00 Berlin time on 1 January 2026 and stops before 00:00 on 13 April. The 29 March transition contains 92 quarters. The prior day's 11:00 Berlin cutoff is a development convention. The archive's legacy GFS publication column repeats HTTP Last-Modified. The common schema retains that timestamp only as an availability proxy. Original publication remains unknown.

The workflow opens no DE-LU price file for the holdout. Every record has `forecast_eligible=false`. The [auction evidence and price revision requirements](pilot-validation.md#germany-luxembourg-acceptance-period) remain in force. Forecast acceptance requires all 2,688 holdout quarters, MAE at most €25/MWh and strict wins against 24-hour and 168-hour persistence after preflight.

## Planning inputs and exclusions

The workflow rebuilds the reference case with the six original planning years and weekly reservoir checkpoints. The current exporter adds an 82-byte `weather_scenarios` field that explicitly lists WS003, WS032, WS065 and WS091. After removing that exact field in memory, the SHA-256 matches the archived 372,873,710-byte input. Both hashes are in the report. The archived input remains unchanged. This check covers scenario assembly. The [chronological validation](planning-bridge.md) separately covers all 844,224 quarters.

The ERAA 2024 assumptions for 2026 use 2023 euros. The 2028 ERAA 2025 final assumptions and the TYNDP 2026 Scenarios inputs for 2030–2050 use 2024 euros. The inventory preserves the workbook units for fuel and carbon. No currency rebasing is applied. These prices represent planning assumptions. Historical fuel trades and allowance quotes require separate evidence. See the [commodity source register](data-sources.md) for the TYNDP cost reconciliation and its biofuel limitations.

### Historical gas and carbon prices

The [historical commodity inventory](benchmarks/source-inventory-commodities-2026.json) keeps the 12,757 preceding records and adds 223 observations. All **12,980 records** remain ineligible as proof of forecast availability. The historical products have their own fields, units and clocks, separate from the planning assumptions.

| Product | Evidence | Limits on use |
| --- | --- | --- |
| [Trading Hub Europe gas-day index](data-sources.md#historical-german-gas-index), €/MWh | All 137 final XML index values from 25 December 2025 through 10 May 2026 matched the public table. A gas day runs from 06:00 Berlin time to 06:00 the next day. The day beginning 28 March contains 1,380 minutes. The other 136 have 1,440 minutes. | The operator table has no update timestamps. The XML was captured on 14 December 2026. A separate import at the 12 April 09:00 UTC cutoff returned zero values. This gas-day average cannot substitute for a day-ahead exchange index. |
| [EEX primary EUA auctions](https://www.eex.com/en/market-data/market-data-hub/environmentals/eex-eua-primary-auction-spot-download), €/tCO₂ | The check verifies 86 successful T3PA events from 1 December 2025 through 8 May 2026. The workbooks label 58 CAP3 EU, 18 DE and 10 CAP3 PL. The checks cover event date, reported time, auction status, contract, volume and the range of submitted bids. | The workbook time has no explicit zone. The inventory preserves the literal timestamp without assigning a UTC delivery period, publication time or availability. It excludes any assumed next-day availability. |
| EEX TTF Neutral Gas Price | The archived public export has 60 delivery dates, 4 October–2 December 2026. | Zero overlap with the requested historical gas dates. Excluded from the records. |

The local record for each event or gas day carries its normalized value digest, the source identity and its receipt hash. Source redistribution rights require separate review. No raw price series is included in the published summary.

| Planning year | Weather case | Gross unmatched rows (MW) | Excluding potentially overlapping solar storage rows (MW) | Stores without inflows |
| --- | --- | ---: | ---: | ---: |
| 2026 | WS1 | 70.00 | 70.00 | 1 |
| 2028 | WS01 | 0.00 | 0.00 | 0 |
| 2030 | WS003 | 12,346.23 | 8,812.23 | 4 |
| 2035 | WS032 | 19,736.23 | 16,202.23 | 4 |
| 2040 | WS065 | 26,056.23 | 21,982.23 | 4 |
| 2050 | WS091 | 32,246.23 | 28,172.23 | 4 |

For the four TYNDP years, each CSV key in the relevant `PECD.zip` year directory matches a normalized series. The report lists each unmatched node and technology. In 2050, 22,589.43 MW of utility solar lacks a matching profile, including 16,017 MW across the five Norwegian planning areas. Türkiye lacks a matching offshore wind series for 5,000 MW in 2035, 2040 and 2050. The [published dashboard comparison](tyndp-resources.md) explains why the gross totals cannot be interpreted as distinct missing capacity. The 2050 total includes 4,074 MW in storage-equipped solar thermal rows whose additivity is unverified.

For every TYNDP year, `Hydro-Inflow.zip` lacks the corresponding FR15 run-of-river input and the FR15 and SI00 reservoir and NON1 and NOS1 open-loop pumping inflow files. No neighboring profiles or new weather years are substituted. The 2026 ERAA case separately lacks a matching 70 MW thermal solar profile at GR03. These omissions can change supply and prices. Three of the four stores with no inflow file have zero installed discharge capability. Only FR15 has positive discharge capacity, at 182 MW. None of the capacity figures estimates unserved energy.

### Storage coverage

In 2026, 115 of 119 normalized ERAA storage rows match positive market generation capacity by node and technology. Among the matched rows, 32 batteries with 57,293.446 MWh of energy capacity use discharge capacity as the charging limit, totaling 32,676 MW of inferred charging power. All 102 storage rows match in 2028.

| Unpaired 2026 entry | Energy (MWh) | Reason |
| --- | ---: | --- |
| FR00 pondage | 13,600.000 | No matching generation key. Charging power is also absent. |
| LUV1 closed-loop pumping | 5,000.000 | No matching generation key. The storage input reports 1,100 MW of pumping. |
| NON1 open-loop pumping | 2,826.200 | Market generation capacity is zero. |
| NOS1 open-loop pumping | 30,092.300 | Market generation capacity is zero. |

The four unpaired entries total 51,518.500 MWh. They remain outside the 2026 dispatch case. The audit preserves absent and zero values separately. A positive storage volume does not substantiate generation or a connection to another node. The 2026 demand source also includes 120,694,957 MWh at UA00 outside the modeled ERAA scope. The 2028 demand source contains no UA00 series.

The [alternative DE00 and LUV1 assignment](eraa-closed-loop.md) tests the more detailed ERAA hydro table. It recovers one of these four rows and brings coverage to 116 of 119 storage rows. The inventory above retains the original assignment for comparison.

## Swiss nuclear unit generation

The [Swiss unit inventory](benchmarks/source-inventory-swiss-units-2026.json) adds 124 daily unit records to the 12,980 preceding records. The 31 ENTSO-E A73/A16 documents for Switzerland cover 1–31 March 2026 in Europe/Zurich. The clock runs from 28 February at 23:00 UTC to 31 March at 22:00 UTC, end exclusive. The shorter 29 March has 23 hours. Four units cover all 743 hours each, giving **2,972 unit-hours**. These documents have a separate unit-level audit and do not enter the preceding aggregate API document count.

The [reader](../euroenergy/swiss_unit_inventory.py) preserves both the registered resource EIC and the generating unit EIC. Beznau 1 and 2 share a resource and have different unit codes. The remaining two units are Leibstadt and Gösgen. These identifiers establish neither the injection bus nor its voltage. The reader expands A03 constant blocks only within each native period. It rejects missing opening positions, overlapping or unordered blocks, changed unit names, mismatched dates, wrong directions and incorrect measurement units.

The first request for 23 March, from 22 March 23:00 to 23 March 23:00 UTC, returned HTTP 599. The retry succeeded and reproduced all 96 unit-hours of the monthly collection. No day is missing. A73 actual generation is reserved for validation. The archive supplies document creation and capture times without original revision histories.

### Gösgen comparison

The [operator's 23 March announcement](https://www.kkg.ch/de/uns/medienmitteilungen/kkg-stromproduktion-aufgenommen-755.html) reports a 12:00 UTC restart. The announcement carries a 15:10 UTC timestamp. The [Swiss Federal Office of Energy](https://api3.geo.admin.ch/rest/services/api/MapServer/ch.bfe.kernkraftwerke/2/extendedHtmlPopup?lang=en) lists 1,010 MW net and 1,060 MW gross. The [operator's March report](https://www.kkg.ch/de/uns/medienmitteilungen/betriebsverlauf-maerz-756.html), dated 14 April, gives 173,520 MWh net and 189,042 MWh gross.

The ENTSO-E series sums to 178,951 MWh, **5,431 MWh above the operator's net total**. It reports 4 MWh before the stated restart and 35 hours above the net rating, reaching 1,018 MW. The document does not label the series as gross or net. Preserve the differences. No rescaling, truncation or inference of available capacity is applied.

## Dated production and generation resources

The [18-zone register audit](zone-configuration.md) adds 54 date-level ENTSO-E A95/B11 records for 1 January, 23 March and 30 March 2026. All 13,104 previous records retain their order. The [combined inventory](benchmarks/source-inventory-zone-configuration-2026.json) contains 13,158 records with digest `22847710914bae45b571a9b518d1928e1b413e00698b3d5f08bcef241c036aa4`. None is forecast eligible. Configuration snapshots have a separate count from the time-series API documents.

The [reproduction commands](zone-configuration.md#acquisition-and-reproduction) verify document identity, chronology, units, bidding zones, control areas and planning correspondence. They preserve facility and machine identifiers separately. The weekly capacity table excludes incomplete or inconsistent breakdowns. Original publication times and complete revisions remain unknown.

## Reproduction

Use the archived inputs with the test, weather and metered dependencies from `pyproject.toml`. This offline command reads only the named archives. Use a new output directory for each run. The two sets of archived TYNDP hourly outputs differ. The run below uses the four hashes matched to the continuous case.

```powershell
$pilot = 'outputs/pilot/verification-2026-12-04'
$case = 'outputs/data-foundation/commodities/other-non-res'
$out = 'outputs/data-foundation/input-lineage/reproduction'
python -m euroenergy.source_inventory `
    --swedish data/raw/entsoe/sweden-20260316-recheck-20261215 `
    --meters data/raw/entsoe/sweden-20260323-recheck-20261215 `
    --development outputs/pilot/de-lu-walk-forward `
    --weather-archive "$pilot/de-lu-gfs-development" `
    --case $case --hourly "$pilot/nt-plus-hourly" --output $out
python -m pytest -q tests/test_gfs_evidence.py tests/test_planning_sources.py tests/test_source_inventory.py
```

Compare `inventory.json` with the checked-in report. The local `records.json` preserves source IDs, licensing notes, units, geography, validity, revision evidence and usage. `gfs-receipts.json` resolves daily bundles to NOAA object URLs, ETags, ranges and field hashes. `planning-files.json` links planning input and receipt hashes to the verified raw file manifest. The compact report contains their canonical digests. Source data, individual records and local archives remain outside Git. Review source-specific reuse rights before redistributing any of them.

For the extended build, add `--france data/raw/pilot-unit-registry/rte/regional-2026-03` to the inventory command and select a fresh output directory. With the original capture the expanded records digest is `93de2b4ed695ab32ff473202fa20c5e111381db9249e94630e10d8644871e211`. The unextended command continues to reproduce the original report.

For the [independent French archives](france-independent.md#reproduce), retain the same inputs and output the two builds separately. The following PowerShell commands reuse `$case` and `$pilot` above. The verification checks the preceding rows and both manifests, then matches the additional batches to the replicated study. The combined records digest is `c4743f564441e7cc758b92e299b3c75bb6496293641042a41d377f9ed5145dd3`.

```powershell
$base = 'outputs/data-foundation/input-lineage/compare-france'
$rte = 'data/raw/pilot-unit-registry/rte/france-independent-2026'
$a11 = 'data/raw/entsoe/france-independent-2026'
$common = @(
    '--swedish', 'data/raw/entsoe/sweden-20260316-recheck-20261215',
    '--meters', 'data/raw/entsoe/sweden-20260323-recheck-20261215',
    '--development', 'outputs/pilot/de-lu-walk-forward',
    '--weather-archive', "$pilot/de-lu-gfs-development",
    '--case', $case, '--hourly', "$pilot/nt-plus-hourly",
    '--france', 'data/raw/pilot-unit-registry/rte/regional-2026-03'
)
python -m euroenergy.source_inventory @common --output "$base/march"
python -m euroenergy.source_inventory @common --france-independent "$rte/snapshot-01" "$rte/checks-01" "$a11/snapshot-01" "$a11/retry-01" --output "$base/expanded"
python -m euroenergy.french_inventory --original "$base/march" --expanded "$base/expanded" --output "$base/verification.json"
```

With the [March W-EIC links](french-spatial.md#reproduce) and the additional May 2026 generation outage archive, append the French nuclear evidence and verify every earlier row.

```powershell
$links = 'outputs/data-foundation/generation-assets/fr-regional-reproduction/links'
python -m euroenergy.source_inventory @common --france-independent "$rte/snapshot-01" "$rte/checks-01" "$a11/snapshot-01" "$a11/retry-01" --france-nuclear $links --output "$base/nuclear"
python -m euroenergy.french_inventory --original "$base/expanded" --expanded "$base/nuclear" --nuclear --output "$base/nuclear-verification.json"
```

After [building the Nordic crosswalks](nordic-independent.md#native-observations-and-grid-assignments), extend the same inputs and verify the result independently. The verification reads the national archives, rechecks each assignment and rebuilds all 371 additional records. It compares both auxiliary files byte for byte and validates their contents against the previous benchmark.

```powershell
$geo = 'data/local/nordic-independent-2026'
python -m euroenergy.source_inventory @common --france-independent "$rte/snapshot-01" "$rte/checks-01" "$a11/snapshot-01" "$a11/retry-01" --france-nuclear $links --nordic $geo --output "$base/nordic"
python -m euroenergy.nordic_inventory --original "$base/nuclear" --expanded "$base/nordic" --geo $geo --output "$base/nordic-verification.json"
python -m pytest -q tests/test_market_evidence.py tests/test_nordic_inventory.py
```

The combined records digest through the settlement and meter extension is `06783a1f8c1b376e750faab9fb892b22b107a639ea71e4c116116e067406230f`. Use that inventory as the input for the three archived JAO weeks. The command verifies the existing records against the checked-in report, carries forward the original weather and planning files, and writes the combined inventory and a compact `verified.json` in a fresh directory.

```powershell
python -m euroenergy.jao_inventory --original "$base/nordic" --output "$base/jao"
python -m pytest -q tests/test_jao_inventory.py
```

The **8,497 records** through the JAO extension have digest `041e04239a52147ebfeac4b58723c92b4463ad3d4f6dd4c18d795d1c293e746a`. With the five archived national panels and the DE-LU and SE4 receipts, run the five-period comparison offline.

```powershell
python -m euroenergy.national_inventory --original "$base/jao" --output "$base/national"
python -m pytest -q tests/test_national_inventory.py
```

Two builds reproduced all five files byte for byte. The combined records digest is `0a5cc77a2880b25a226a5a0b0b80e42d007a7142c99ee071f43f9fb8d9a3fcfc`. Compare `verified.json` with the [compact report](benchmarks/source-inventory-national-2026.json). The original receipts are pinned to `data/raw/entsoe/de-lu-se4-2026/capture-01`. For a separate new capture, set `ENTSOE_API_KEY` and run `python -m euroenergy.german_swedish_exchange --acquire data/raw/entsoe/de-lu-se4-2026/capture-02` with an unused directory. Fresh receipts require separate review. Historical commodity transactions and some physical network inputs still lack equivalent records. See the [readiness assessment](data-foundation-readiness.md).

For the [two routing windows](routing-independent.md), the additional validation receipts are pinned to `data/raw/entsoe/de-lu-se4-2026/routing-01`. To collect new receipts for separate review, run `python -m euroenergy.german_swedish_exchange --routing --acquire data/raw/entsoe/de-lu-se4-2026/routing-02` with `ENTSOE_API_KEY` set and an unused directory. Reproduce the seven-period inventory with the original receipts and the verified five-period build.

```powershell
python -m euroenergy.routing_inventory --original "$base/national" --output "$base/routing"
python -m pytest -q tests/test_national_inventory.py tests/test_routing_inventory.py
```

Two builds matched on all five files. The records digest is `a8cff6d8b4c3a189112a785e5958783caaad8becfdaf4f9a54006174b4acc6e6`. Rebuilding the five-period inventory separately also reproduced its original files.

The historical commodity build uses the archived THE XML under `data/raw/pilot-commodities/the/xml`, its public table and receipt, and the two primary auction workbooks and TTF export listed in `data/raw/eex/commodity-audit.json`. Install the project's `metered` extra for Excel support. The build rechecks the archived files offline.

```powershell
python -m euroenergy.commodity_inventory --original "$base/routing" --output "$base/commodities"
python -m pytest -q tests/test_commodity_inventory.py
```

Both builds reproduced all five files byte for byte and verified the preceding 12,757 records in order. The combined records digest is `dd2a607602377edae74ddbf9e663474766373827beebad3f5b6f54e9d553a65a`.

For the Swiss extension, use the three pinned captures under `data/raw/entsoe/swiss-units-202603`. The two sample folders preserve the initial failed request and retry. The full month is under `capture-01`. With `ENTSOE_API_KEY` set, use `python -m euroenergy.swiss_unit_sources --output data/raw/entsoe/swiss-units-202603/capture-02` for a separate fresh capture. Add `--sample` with a different unused directory for 23 March alone. New receipt times and source hashes require separate review. Check [ENTSO-E's terms](https://www.entsoe.eu/data/transparency-platform/) and the source providers' terms before reuse.

```powershell
python -m euroenergy.swiss_unit_inventory --original "$base/commodities" --output "$base/swiss-units"
python -m pytest -q tests/test_swiss_unit_inventory.py
```

Both Swiss builds matched on all five files, preserving the preceding records in order. The combined digest for 13,104 records is `d9efdfc43f7f28fe94f6e381d5a969dc7bffbb6aa1fd2f00f0306c7450d3150d`. None is forecast eligible.

## Italian zonal production and load

The [dated register](zone-configuration.md) added 54 snapshots. The [Italian production and load audit](italian-generation.md) then added 14 documents, preserving 13,158 earlier records and reaching 13,172. The [combined report](benchmarks/source-inventory-italian-generation-2026.json) distinguishes 591 Web API documents from 567 delivery scopes. Repeat generation captures corroborate seven records. Coverage of the complete document clock does not imply continuous coverage of each production series. None is eligible for forecasting.

## Independent Italian market inputs

The [independent comparison](italian-independent.md) adds **143 verified ENTSO-E documents** with 180,096 native document intervals. A document can contain several technologies. The [expanded inventory](benchmarks/source-inventory-italian-independent-2026.json) contains 13,315 records, of which 734 are Web API documents covering 710 distinct delivery scopes. All 13,172 previous records retain their contents and order.

| Web API product | 11–24 May 2026 | 16–29 November 2026 | Interpretation |
| --- | ---: | ---: | --- |
| A44 day-ahead price | 38 | 30 | The inventory locks the auction sequence and bidding zone. Historical prices are ineligible for forecast use. |
| A31 offered capacity | 16 | 0 | All directed Italian legs are required for replay, including the two legs via SACODC. |
| A65 actual demand | 12 | 7 | Five Norwegian and seven Italian areas in May. Only Italian coverage checks in November. |
| A75 actual generation | 12 | 0 | Five Norwegian and seven Italian areas. The Italian observations keep separate hashes for published positions and values by direction. |
| A09 day-ahead schedule | 28 | 0 | The twelve domestic Norwegian directions are hourly. Sixteen international directions have native quarter-hour data. |

The November subset is restricted to validation. It cannot authorize a replay. The [24 incomplete price and capacity documents](benchmarks/italian-independent-panel-2026.json) and the [seven incomplete Italian production documents](benchmarks/italian-independent-allocation-2026.json) remain in the gap reports. The audit checks the original archived captures, period, endpoints, operator receipts, units, timing and native counts. The 12 hourly documents contribute 4,032 native readings and cover 16,128 quarter-hours. No source in this build establishes first publication or a complete revision history.

Use the preserved March inventory as the parent. Run the independent panel audit and prepare the May registries first. Each output directory must be fresh.

```powershell
$base = 'outputs/data-foundation/input-lineage'
python -m euroenergy.italian_independent_inventory --original "$base/verified-italian-generation-01" --output "$base/italian-independent-a"
python -m euroenergy.italian_independent_inventory --original "$base/verified-italian-generation-01" --output "$base/italian-independent-b"
python -m pytest -q tests/test_italian_independent_inventory.py
```

Both builds reproduced all five files byte for byte. The canonical records digest is `7ca0eb44a41f17237825ae4eaa6ca17736351ab3b9f46ce2519c49edcfa64c97`.

## External trade and physical flows

The [March trade study](external-trade.md) adds 53 records to the [versioned inventory](benchmarks/source-inventory-external-trade-2026.json). All 13,315 preceding records retain their contents and order. The 13,368 records include 776 ENTSO-E documents covering 752 distinct delivery scopes. All new records cover 23 March 00:00 through 30 March 00:00 UTC exclusive.

| Series | Records | Native intervals | Use |
| --- | ---: | ---: | --- |
| Energy-Charts net imports | 11 | 5,880 | Historical reconstruction with signed imports into the first market. The original reporter and partner are retained separately from the market endpoints. |
| A09/A01 schedules | 20 | 4,368 | Check of complete directions. Both Bulgaria–Türkiye directions are excluded due to the missing 24 hours beginning 26 March 23:00 UTC. |
| A11 physical flows | 22 | 5,712 | Validation only. Eighteen hourly and four quarter-hourly directions. Malta to Sicily succeeded after an HTTP 599 response. |

Commercial inputs use ten repeat captures matching the prior national file hashes. Their records retain the original GW units and MW conversion, signed quarter-hour hashes and the separate receipt. The national register keeps its original usage flags. Each gross ENTSO-E series has a native value hash, request, EIC direction, receipt, document revision and creation and retrieval timestamps. No timestamp here proves original publication or forecast availability.

Run both builds offline with the [Italian parent inventory](#independent-italian-market-inputs) and the [pinned March captures](external-trade.md#reproduction). Set the parent path to a verified build. Use fresh destinations.

```powershell
$base = 'outputs/data-foundation/input-lineage'
python -m euroenergy.external_trade_inventory --original "$base/verified-italian-independent-02" --output "$base/external-a"
python -m euroenergy.external_trade_inventory --original "$base/verified-italian-independent-02" --output "$base/external-b"
python -m pytest -q tests/test_external_trade_inventory.py tests/test_market_evidence.py
```

All five files matched byte for byte. The canonical records digest is `9f70baf653a0e8c8b25aac5487174e3959190f7857725e7fd7f859a6832d8c36`.

## French unit generation and registers

The [French extension](benchmarks/source-inventory-french-units-2026.json) preserves the 13,368 preceding records and adds two A95 register snapshots for 23 and 30 March 2026 and eight A73 daily nuclear generation documents. The latter span 764 native quarters from 23 through 30 March in Paris time, including 92 quarters on 29 March. The register dates describe the endpoints of the study. They do not establish that a specific bus connection was in service throughout the week.

For 23–29 March UTC, the [unit check](french-unit-check.md) matches all 57 units and 62,990 MW to registered resources. The 38,304 readings include 31,852 generation and 6,452 withdrawal readings. Signed output totals 7,352,450.8825 MWh. No injection bus is operator-confirmed. All ten documents remain for validation only. The inventory preserves the unit order, resource links, direction and value hashes separately. Neither document creation nor retrieval certifies the original publication time.

Start from the [external trade inventory](#external-trade-and-physical-flows) and two [verified French builds](french-unit-check.md#reproduction). Adjust the paths to those builds as needed. The reader also rechecks the original local ENTSO-E capture.

```powershell
$base = 'outputs/data-foundation/input-lineage'
$study = 'outputs/data-foundation/fr-march-unit-check'
python -m euroenergy.french_unit_inventory --study-dir "$study/run-04" --original "$base/verified-external-trade-01" --output "$base/french-units-a"
python -m euroenergy.french_unit_inventory --study-dir "$study/run-05" --original "$base/verified-external-trade-01" --output "$base/french-units-b"
python -m pytest -q tests/test_french_unit_inventory.py tests/test_french_unit_check.py
```

All five files matched byte for byte across the two builds. The digest of the 13,378 records is `570efde3a8ea0c765f5ff7d5108aeff8ff5b5d045afd9f27d4313869c1da41c4`.

## January and July trade studies

The [independent trade inventory](benchmarks/source-inventory-external-independent-2026.json) preserves all 13,378 preceding records. It adds 303 ENTSO-E documents covering 259,391 native delivery intervals across the series. A generation document can have multiple technology columns per interval. The [document index](benchmarks/external-independent-documents-2026.json) identifies each direction, delivery period and product by a digest of its complete record. The inventory includes source checksums, retrieval and document times, revision identifiers, usage restrictions, geography and coverage. None establishes a price publication history.

| Product | Documents | Native intervals | Use |
| --- | ---: | ---: | --- |
| A44 day-ahead prices | 76 | 102,144 | Validation across 38 areas per period. DE-LU and AT use auction sequence 1. |
| A31 capacity | 32 | 43,008 | Validation of 16 Italian directions per period. |
| A65 actual demand | 17 | 22,848 | Ten Norwegian reconstruction series and seven January Italian coverage checks. |
| A75 generation by type | 10 | 13,440 | Norwegian reconstruction with each zone's component order preserved. |
| A09 day-ahead schedules | 100 | 62,496 | 56 Norwegian reconstruction documents and 44 external comparison documents. |
| A11 physical flows | 68 | 15,455 | Validation only. Sixty hourly and eight quarter-hourly directions across the two weeks. |

Prices, capacity and Norwegian sources cover 12–25 January and 13–26 July 2026 UTC, including calibration. Italian A65 covers the January period only. External schedules and meters cover the replay weeks of 19–25 January and 20–26 July. Malta to Sicily has 671 readings in January. The absent 23 January 20:45–21:00 UTC observation stays missing in the gross and net flow comparisons. The seven Italian load checks cannot replace Terna data for 14–15 January local time. [Winter coverage](external-independent.md#winter-coverage) remains insufficient for scoring the full model.

Use the original receipts and the two panel inventories from the [trade study](external-independent.md#reproduction), plus the [French parent builds](#french-unit-generation-and-registers). Adjust paths to match the verified builds and use fresh destinations.

```powershell
$base = 'outputs/data-foundation/input-lineage'
python -m euroenergy.external_validation_inventory --document-index --output "$base/external-documents-check.json"
python -m euroenergy.external_validation_inventory --original "$base/verified-french-units-01" --output "$base/independent-trade-a"
python -m euroenergy.external_validation_inventory --original "$base/verified-french-units-02" --output "$base/independent-trade-b"
python -m pytest -q tests/test_external_validation_inventory.py
```

All five output files matched byte for byte across builds. The digest of the 13,681 records is `ac16367297d17bef0c8feb3203ade37c7480992ff982bb87d1acac6e4d3b0264`. The common Web API inventory now covers 1,079 documents and 1,055 distinct delivery scopes. All 24 repeated schedule captures agree.

## Four additional national comparisons

The [national extension](benchmarks/source-inventory-additional-national-2026.json) preserves the 13,681 previous records and adds **2,384 national series and 16 ENTSO-E documents**. All four windows include the preceding calibration week. Both builds matched across all five files, with 16,081 records and a digest of `ec2d6e8efbd1d6fb3093bbaad08cfe51502a362394712c17c7d99fafda7e87e3`. All 1,095 Web API documents reconcile across 1,071 distinct delivery scopes. Forecast eligibility remains zero.

Of the national series, 2,286 were complete, 95 had partial coverage and three had no observations. The latter were Italian geothermal in January and Italian fossil oil and coal-derived gas in late November. Empty series cannot establish zero production. The 2,387,779 observed native values include 669,312 bilateral imports. German and Swedish trade reports have separate records and reporter signs.

| Window in 2026 UTC, inclusive | Available files excluding grid | New records | DE and SE disagreements in calibration | Disagreements in replay | Unresolved demand quarters in the available replay files |
| --- | ---: | ---: | ---: | ---: | --- |
| 12–25 January | 69 | 602 | 46 | 52 | 0 |
| 11–24 May | 69 | 595 | 0 | 68 | 0 |
| 13–26 July | 69 | 601 | 0 | 0 | 0 |
| 16–29 November | 68 | 602 | 234 | 130 | 480 GB and 16 MD |

The demand column applies the existing short-gap rule only to files that arrived. Energy-Charts returned HTTP 400 for Albanian public power and commercial imports and HTTP 404 for Ukrainian public power in all four windows. Danish public power also returned HTTP 404 in late November. The [Italian study](italian-independent.md) and [external trade study](external-independent.md) report separate zonal, generation and calibration gaps.

### German and Swedish trade reports

An [independent decimal calculation](benchmarks/de-lu-se4-additional-2026.json) read eight country files and 16 gross ENTSO-E XML documents. It checked the closing timestamp included by Energy-Charts and excluded that instant from each two-week comparison. It reconstructed each A03 change point in the official schedules and meters and compared all series with exports from DE-LU to SE4 positive.

Across 5,376 quarters the Swedish report was zero in all 530 cases where the country reports disagreed. Germany reported nonzero transfers in those quarters. Germany's mean absolute differences were 1.76 MW against the A09 schedule and 2.18 MW against the A11 meter. Sweden's were 22.22 MW and 22.18 MW respectively. Both reports and both official series were zero throughout the July window. Retain the existing German reporting priority for this corridor. These are source comparisons and cannot establish grid model accuracy.

### Great Britain in late November

The [British demand check](benchmarks/gb-late-november-demand-2026.json) covers 16–29 November UTC. The [NESO 2026 national demand series](https://www.neso.energy/data-portal/historic-demand-data/historic_demand_data_2026) in resource `8a4a771c-3929-4e56-93ad-cdf13219dea5` supplied 432 of 672 half-hours. A separate query for 24–29 November returned HTTP 200 on 15 December, reproduced all 48 readings on 24 November and again returned no rows for 25–29 November. The original archive keeps 240 missing native timestamps. Elexon generation was complete.

Elexon's [Initial National Demand Out-Turn](https://www.elexon.co.uk/bsc/glossary/initial-national-demand-out-turn/) provides a second half-hourly series. A request to `/datasets/INDO/stream` returned HTTP 404. The [Insights API](https://bmrs.elexon.co.uk/api-documentation/endpoint) route `/demand/outturn/stream` returned all 672 settlement periods. The reader selects `initialDemandOutturn` and checks UTC delivery against the local settlement date and period. The separate transmission-system demand measure is excluded.

On 432 shared half-hours, Elexon averaged 92.60 MW below NESO. The mean absolute difference was 93.09 MW and the maximum was 198 MW. Only one value matched exactly. Elexon reported 4,050,451.5 MWh across the 240 absent half-hours. This comparison makes no substitution. The incomplete British panel has an explicit gap mask, component hashes for observed values and no complete replay digest. All seven earlier British panels reproduced unchanged.

### Reproduce the four comparisons

Use the original [trade](external-independent.md#reproduction) and [Italian](italian-independent.md) country archives. The first three commands below are for optional new captures. Set `ENTSOE_API_KEY` for the first command. Keep new captures separate from the pinned receipts. An updated receipt requires an independent review.

```powershell
python -m euroenergy.german_swedish_exchange --additional --acquire data/raw/entsoe/de-lu-se4-2026/additional-new
python -m euroenergy.british_demand_check --acquire data/raw/neso/late-november-2026/new
python -m euroenergy.british_demand_check --indo --acquire data/raw/elexon/late-november-2026/new
```

Offline builds use the original `additional-01`, NESO `capture-01` and Elexon `capture-02` directories. Point the two parent paths at [verified independent inventories](#january-and-july-trade-studies). Use fresh destinations.

```powershell
$base = 'outputs/data-foundation/input-lineage'
python -m euroenergy.british_demand_check --audit "$base/gb-november-check.json"
python -m euroenergy.additional_national_inventory --original "$base/verified-external-independent-01" --output "$base/national-a"
python -m euroenergy.additional_national_inventory --original "$base/verified-external-independent-02" --output "$base/national-b"
python scripts/check_national_reporters.py --inventory "$base/national-a" --output "$base/reporters-a.json"
python scripts/check_national_reporters.py --inventory "$base/national-b" --output "$base/reporters-b.json"
python -m pytest -q tests/test_additional_national_inventory.py tests/test_national_inventory.py
```
