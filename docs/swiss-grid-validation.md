# Swiss regional grid replay

The [European quarter-hour comparison](swiss-grid-sequence.md) tests generator placement and cantonal consumption on 672 quarters of the 47-area market replay. The hourly regional studies below use separate schedules and network assumptions.

The regional replay takes the European market results for each delivery period and solves nodal power flow and redispatch over Switzerland, Austria, France, Germany/Luxembourg, and Italy. Its four Swiss border flows are determined inside the regional network. At the outer cut it uses the market's commercial schedules and allocates them to the retained boundary terminals by branch rating.

The replay retains the largest connected component of the regional cut and reallocates any detached substation's zonal share. It preserves the served load and generation passed from the market stage and the scheduled power across each outer border. The existing voltage-angle model uses linear AC flow equations, controllable DC links, proxy ratings, and substation allocation weights.

## Reproduce the March week

Run the [European market replay](replay.md), then use the Swissgrid commercial cross-border CSV and Swiss energy statistics workbook. Keep the two sources separate. The workbook contains metered exchange energy for each direction at each Swiss border. The replay converts it to signed average MW. Positive values indicate Swiss net export. [Swissgrid energy statistics](https://www.swissgrid.ch/en/home/customers/topics/energy-data-ch.html)

```powershell
python -m pip install -e '.[metered]'
python -m euroenergy swiss-grid-replay --schedules data/raw/swissgrid/Grenzfluesse-2026.csv --metered data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx --resolution 60 --workers 6 --redispatch-day 2026-03-23 --redispatch-day 2026-03-25 --redispatch-day 2026-03-26 --output outputs/swiss-grid-march-week
```

The hourly study averages the four quarter-hour market inputs **before** the physical solve. The observed exchange average is available only if all four underlying records are present. Use `--resolution 15` for separate quarter-hour solves. Both modes use UTC and can replay a shorter aligned window with `--start` and `--end`.

| Output | Contents |
| --- | --- |
| `nodal_intervals.csv` | Overloads, redispatch, balance residuals, and diagnostic flags per modeled period |
| `nodal_border_comparison.csv` | Market schedule, published commercial schedule, observed physical exchange and modeled physical exchange before and after redispatch |
| `nodal_unserved_load.csv` | Bus-level shortfall in periods where either physical solve sheds load, with scheduled demand, scheduled generation, upward headroom and the shortfall under relaxed AC limits |
| `nodal_scorecard.json` | Coverage, input provenance, mean absolute error and bias, and model metrics for the dates of published redispatch events |

The scorecard reports all matched periods and the subset without market fallbacks, modelled load shedding, or artificial balancing inside the region. Reconciliation with the commercial schedules checks an input that was fixed at Swiss borders. For physical flows, the commercial schedule is a benchmark against the independently metered exchange.

Swissgrid's public event list shows four international redispatch entries across 23, 25 and 26 March 2026. The optional day screen counts Swiss model adjustments on those local dates. Event-level volumes, participating plants and causes are outside this comparison. [Swissgrid redispatch measures](https://www.swissgrid.ch/en/home/customers/topics/redispatch.html)

## Result for 23–29 March 2026 UTC

The run solved all 168 hourly periods and matched 672 measured border-hours. The network contained 2,916 buses and 4,533 branches. All modeled post-redispatch flows respected their branch limits. Artificial balancing reached 1 MW in 141 hours, and modeled load shedding occurred in one hour. The scorecard retains these hours and also reports 26 hours free of market and grid diagnostics.

| Compared with metered physical exchange | All border-hours MAE (MW) | MAE without diagnostics (MW) |
| --- | ---: | ---: |
| Commercial schedule | 633.8 | 619.8 |
| Nodal flow before redispatch | 978.3 | 1,032.8 |
| Nodal flow after redispatch | 921.4 | 938.4 |

The commercial schedule had lower flow error on each of the four borders. France had the largest post-redispatch error at 1,369 MW across the full week. The replay produced Swiss adjustments on two of the three dates with published redispatch. That day-level overlap leaves action volume, activation timing and congestion location to be validated.

## Test the effect of the regional cut

The European case keeps the full physical network and takes zonal injections from the same market replay. It uses no regional cut injections. The comparison validates the timestamps and checks that the two runs contain the same commercial schedules and metered flows.

```powershell
python -m euroenergy swiss-grid-replay --schedules data/raw/swissgrid/Grenzfluesse-2026.csv --metered data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx --resolution 60 --network-scope europe --workers 8 --redispatch-day 2026-03-23 --redispatch-day 2026-03-25 --redispatch-day 2026-03-26 --output outputs/swiss-grid-europe-week
python -m euroenergy swiss-grid-compare --regional outputs/swiss-grid-march-week --europe outputs/swiss-grid-europe-week --output outputs/swiss-grid-scope-comparison
```

`grid_scope_comparison.csv` reports mean absolute error and bias for each border and the four borders pooled. The JSON also reports the error in total Swiss exchange and the share of squared border error associated with that total. The latter is the squared projection of the four border errors onto their common mean. The remaining squared error measures disagreement in the distribution of flow across borders. Both comparisons use all observed periods and the intersection of periods that are free of market or grid diagnostics in both runs.

The full network solved all 168 hours with 6,737 buses and 9,974 branches. The 141 grid diagnostic hours in the regional case fell to zero. Four hours still had market diagnostics. The table shows physical flow MAE in MW on identical samples.

| Observations | Commercial schedule | Regional after redispatch | Europe after redispatch |
| --- | ---: | ---: | ---: |
| All four borders, 168 hours | 633.8 | 921.4 | 851.8 |
| All four borders, 26 hours free of diagnostics in both runs | 619.8 | 938.4 | 885.3 |
| Switzerland–France, 168 hours | 906.6 | 1,369.2 | 1,260.7 |

Across the full week, total Swiss net exchange had a 129 MW mean absolute error after European redispatch. Differences in that total account for 0.47% of the squared border errors. The model still differs substantially from the observed distribution of flow among the four borders. The commercial schedule retained the lowest error on each border.

## Test where Swiss generation and demand enter the grid

The canton experiment uses the Swissgrid workbook's metered production and consumption shares at each quarter-hour. The replay applies these shares to its existing total Swiss generation and served demand before averaging the resulting injections to hourly power. It divides each group's share among mapped substations in that group. Cross-canton quantities, foreign territory quantities and groups without eligible substations use the uniform allocation. The grid topology and redispatch headroom assumptions are common to all runs. The measured physical crossings are used for scoring. This is a historical reconstruction with metered spatial inputs. [Swissgrid energy statistics](https://www.swissgrid.ch/en/home/customers/topics/energy-data-ch.html)

Save the boundary file as `data/raw/swissgrid/cantons-2025.geojson`. Its Git blob hash is `1f70217ab96030e2e8e3be2f7f3b2b24c8a00741`. It uses longitude and latitude and the `canton` property contains the two-letter abbreviation. Each substation needs exactly one matching polygon to receive a canton assignment. [Canton boundary file derived from the federal statistical office's 2025 boundaries](https://github.com/samkhavandi/Swiss_Geography_Look_Ups/blob/13003f4d6a15079092cf9ba60d50a756f0031d3c/geometries/canton.geojson)

```powershell
python -m euroenergy swiss-grid-replay --schedules data/raw/swissgrid/Grenzfluesse-2026.csv --metered data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx --resolution 60 --network-scope europe --swiss-cantons data/raw/swissgrid/cantons-2025.geojson --workers 8 --output outputs/swiss-grid-canton-week
python -m euroenergy swiss-grid-compare --uniform-europe outputs/swiss-grid-europe-week --europe outputs/swiss-grid-canton-week --output outputs/swiss-grid-canton-comparison
```

For the individual placement tests add `--canton-component generation` or `--canton-component demand` and use separate output directories for each case. The audit writes `grid_allocation_comparison.csv` and `grid_allocation_comparison.json`. These use the same physical observations, schedule benchmark and diagnostic intersection as the network-scope test.

The March study matched 185 of 193 allocation substations to cantons. The mean fallback shares were 5.94% for production and 6.82% for consumption. Each case solved 168 hours with zero grid diagnostic hours. Four market diagnostic hours were common to all cases.

| Estimate | All four borders MAE (MW) | All four borders, 164 hours free of diagnostics (MW) | Switzerland–France MAE (MW) |
| --- | ---: | ---: | ---: |
| Commercial schedule | 633.8 | 636.0 | 906.6 |
| Uniform nodal allocation, after redispatch | 851.8 | 857.1 | 1,260.7 |
| Canton generation, after redispatch | 902.0 | 906.3 | 1,296.1 |
| Canton demand, after redispatch | 857.8 | 862.7 | 1,337.9 |
| Canton generation and demand, after redispatch | 902.1 | 906.3 | 1,378.4 |

Canton demand lowered the Switzerland–Germany/Luxembourg MAE from 999.2 to 895.1 MW. Uniform allocation gave the lowest pooled and France-border error among the nodal cases in this week. Swiss spatial detail alone leaves a substantial gap to the commercial schedule benchmark.

## Test commercial schedules as a secondary objective

The schedule-anchor experiment first solves the standard redispatch model. It then minimizes total absolute deviation from the four Swiss commercial border schedules. The second solve retains nodal balance, branch limits and the original bounds on each action. Its caps use the original totals for upward plus downward redispatch, unserved load and artificial balancing, with numerical tolerances. The archived market schedules supply the targets. Swissgrid's metered physical flows supply the independent comparison.

```powershell
python -m euroenergy swiss-grid-replay --schedules data/raw/swissgrid/Grenzfluesse-2026.csv --metered data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx --resolution 60 --network-scope europe --anchor-swiss-schedules --workers 8 --output outputs/swiss-grid-anchor-week
python -m euroenergy swiss-grid-compare --unanchored-europe outputs/swiss-grid-europe-week --europe outputs/swiss-grid-anchor-week --output outputs/swiss-grid-anchor-comparison
```

The comparison reports mean absolute error against measured flows and mean absolute deviation from schedules for the same border-hours. The two values can move in different directions because a commercial schedule supplies a trading target and measured power follows all available network paths.

Use `--anchor-redispatch-allowance-pct 5` and a separate output directory to test a 5% increase in allowed total redispatch per hour. This relaxes the upward-plus-downward cap. The caps on unserved load and artificial balancing use the baseline totals.

The 23–29 March 2026 UTC replay used the 6,737-bus European network and uniform Swiss allocation. All three nodal cases solved 168 hours with no grid diagnostic hours, post-redispatch overloads, unserved load or artificial balancing. The market replay flagged four hours in every case.

| Estimate | Metered-flow MAE, all four borders (MW) | Metered-flow MAE, 164 hours free of diagnostics (MW) | Deviation from schedules, all four borders (MW) | Metered-flow MAE, Switzerland–France (MW) |
| --- | ---: | ---: | ---: | ---: |
| Commercial schedule | 633.8 | 636.0 | 0.0 | 906.6 |
| Standard nodal redispatch | 851.8 | 857.1 | 635.8 | 1,260.7 |
| Schedule anchor at minimum redispatch | 847.5 | 852.6 | 626.3 | 1,264.9 |
| Schedule anchor with a 5% redispatch allowance | 813.5 | 817.9 | 576.8 | 1,236.8 |

At minimum redispatch, the anchor lowered pooled metered-flow error by 0.5%, with a small increase on the France border. With a 5% allowance, the anchor lowered error on all four borders and reduced pooled error by 4.5%. That case used 11.13 GWh more upward plus downward redispatch across the European grid. The commercial schedule had the lowest metered-flow error on each border for this week. Both anchor cases remain optional.

## Test sensitivity to AC branch rating proxies

Multiply the source AC line and transformer limits by 0.9 or 1.1 in the European physical replay. Both cases use the standard AC flow coefficients, controllable-link and converter limits, market dispatch and nodal allocation. This range tests sensitivity to the static proxies. The factor applies to the physical replay and defaults to 1.0.

```powershell
foreach ($factor in @('0.9', '1.1')) {
    python -m euroenergy swiss-grid-replay --schedules data/raw/swissgrid/Grenzfluesse-2026.csv --metered data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx --resolution 60 --network-scope europe --ac-rating-factor $factor --workers 6 --output "outputs/swiss-grid-ac-$factor"
    python -m euroenergy swiss-grid-compare --baseline-ac-ratings outputs/swiss-grid-europe-week --europe "outputs/swiss-grid-ac-$factor" --output "outputs/swiss-grid-ac-$factor-comparison"
}
```

The audit checks pre-redispatch border flows against the original-rating case. It writes `grid_ac_rating_comparison.csv` and `grid_ac_rating_comparison.json` with scores on the same border observations, including the hours free of diagnostics in both replay cases.

Each rating case solved 168 hours with zero post-redispatch overloads, unserved load or artificial balancing. The comparison matched 672 measured border-hours, of which 656 were free of market diagnostics. European redispatch sums upward and downward adjustments from `nodal_intervals.csv` and multiplies by the duration of a model interval.

| AC rating case | Metered-flow MAE, all four borders (MW) | Metered-flow MAE, Switzerland-France (MW) | European redispatch (GWh) | Change in European redispatch |
| --- | ---: | ---: | ---: | ---: |
| 10% lower | 848.8 | 1,244.0 | 335.5 | +50.7% |
| Original | 851.8 | 1,260.7 | 222.6 | Reference |
| 10% higher | 871.3 | 1,298.8 | 143.5 | -35.5% |

Across these cases, redispatch varied from 143.5 to 335.5 GWh while pooled border-flow error varied from 848.8 to 871.3 MW. The commercial schedule benchmark was 633.8 MW. For this week, the tested rating range had a much larger relative effect on estimated redispatch than on Swiss border-flow accuracy. The redispatch volumes are model estimates, with no operator volume observations in this comparison.

## Check schedule guidance on a separate March window

The 19-22 March 2026 UTC study tests the standard nodal dispatch and the previously tested 5% schedule-guided option on 96 hours outside the reference week. The market replay uses 16-18 March UTC for its calibration and the same reference assumptions. Both grid runs use the full European network, original AC ratings and uniform Swiss allocation. The guided case aims at the archived market schedules within each hour's redispatch limit. Swissgrid's metered flows provide the independent observations for scoring.

```powershell
python -m euroenergy replay --start 2026-03-19T00:00Z --end 2026-03-23T00:00Z --output outputs/europe-march-19-22-2026
$gridArgs = @('swiss-grid-replay', '--replay-dir', 'outputs/europe-march-19-22-2026', '--schedules', 'data/raw/swissgrid/Grenzfluesse-2026.csv', '--metered', 'data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx', '--resolution', '60', '--network-scope', 'europe', '--workers', '6')
python -m euroenergy @gridArgs --output outputs/swiss-grid-baseline-march-19-22
python -m euroenergy @gridArgs --anchor-swiss-schedules --anchor-redispatch-allowance-pct 5 --output outputs/swiss-grid-anchor-5-march-19-22
python -m euroenergy swiss-grid-compare --unanchored-europe outputs/swiss-grid-baseline-march-19-22 --europe outputs/swiss-grid-anchor-5-march-19-22 --output outputs/swiss-grid-anchor-comparison-march-19-22
```

Both runs solved all 96 hours and matched 384 Swissgrid observations across the four borders. The archived schedules used by the guided model differed from Swissgrid's published schedules by 0.064 MW on average and at most 0.8 MW. The commercial benchmark below uses the published schedules.

| Border or sample | Published commercial schedule (MW) | Standard redispatch (MW) | Guided redispatch with a 5% allowance (MW) |
| --- | ---: | ---: | ---: |
| Switzerland-Austria | 483.5 | 697.6 | 628.4 |
| Switzerland-Germany/Luxembourg | 507.4 | 1,187.1 | 1,105.5 |
| Switzerland-France | 818.0 | 1,352.5 | 1,337.6 |
| Switzerland-Italy | 550.9 | 836.0 | 704.6 |
| All four borders, 96 hours | 589.9 | 1,018.3 | 944.0 |
| All four borders, 86 hours free of diagnostics in both runs | 578.0 | 1,005.0 | 941.6 |

All values are mean absolute errors against metered flows. Guidance lowered pooled error by 7.3% over the full window and by 6.3% on the common sample free of diagnostics. It reduced error on each border and brought the flows closer to the published schedules, from 825.7 to 741.7 MW of average absolute deviation. The published commercial schedules gave the closest estimate of metered flows on every border.

| Grid check | Standard redispatch | Guided redispatch with a 5% allowance |
| --- | ---: | ---: |
| European upward redispatch (GWh) | 33.517 | 35.199 |
| European downward redispatch (GWh) | 33.766 | 35.448 |
| European upward plus downward redispatch (GWh) | 67.283 | 70.647 |
| Swiss upward plus downward redispatch (GWh) | 0.068 | 0.047 |
| Post-redispatch line overloads | 0 | 0 |
| Hours with modeled unserved load | 10 | 10 |
| Modeled unserved load (MWh) | 248.9 | 248.9 |
| Artificial balancing (MWh) | 0 | 0 |
| Maximum nodal balance residual (MW) | 0.0000078 | 0.0000065 |

The guided case used 3.364 GWh more redispatch across Europe and respected the 5% hourly allowance within solver tolerance. Modeled unserved load describes the replay under its input and operating assumptions. The comparison uses Swissgrid's observations of border flows and does not include operator records of redispatch volumes or service interruptions.

## Trace the modeled unserved load

Reproduce the standard 19-22 March run to export `nodal_unserved_load.csv`. Compare `unserved_mw` with `ac_limits_relaxed_unserved_mw` at the interval and bus levels. The relaxed solve keeps the network connections, DC link and converter limits, and the same available generation as standard redispatch. It lifts the AC line and transformer power limits. The CSV keeps hourly or quarter-hourly power in MW. Multiply by interval duration to report MWh.

To cross-check the physical solve, group buses by AC connectivity using lines and transformers. For each AC component, sum the ratings of the controllable branches with exactly one endpoint inside it. This gives an upper bound on imports into the component. Sum the market-derived nodal demand and available generation over the same buses, including any fixed net injections. Any positive gap between net demand and available generation plus maximum imports is a lower bound on modeled unserved load.

In the 96-hour replay, only the Ireland and Northern Ireland AC component had a positive gap. Its 62 buses connect to the rest of the model through two 500 MW converter limits. The component balance reproduced the full shortfall to within `1e-7 MW` in every hour. The ten affected hours totaled 248.9 MWh and peaked at 47.8 MW.

| Physical solve | Modeled unserved load (MWh) | Hours with shortfall |
| --- | ---: | ---: |
| Standard AC limits | 248.9 | 10 |
| Relaxed AC limits | 248.9 | 10 |

The constrained solve assigned the shortfall to three buses in the Irish market area. Relaxing the AC limits changed which buses the solver selected within the component. The component total is the relevant quantity for this diagnosis. The snapshot models 1,000 MW of import capacity and omits the separate 500 MW Greenlink interconnector that entered commercial operation in 2025. The comparison diagnoses the modeled shortfall and uses no observations of outages or service interruptions. [Irish government announcement](https://www.gov.ie/en/department-of-climate-energy-and-the-environment/press-releases/minister-obrien-welcomes-new-electricity-interconnector-as-it-begins-powering-irelands-and-the-uks-energy-grids/)

## Replay the shortfall hours with Greenlink

The European physical replay accepts an optional CSV of supplemental HVDC links with columns `branch`, `bus0`, `bus1` and `rating_mw`. Each row assigns a lossless, bidirectional transfer limit between two existing AC buses. The Greenlink case connects Pembroke 400 kV in Wales to Great Island 220 kV in Ireland. It assumes the nominal 500 MW capacity is available throughout the study window. The physical replay uses the same archived market dispatch, commercial schedules, and nodal allocation as the reference case. [Greenlink technical details](https://greenlink.ie/greenlink-interconnector/) · [EirGrid connection diagram](https://cms.eirgrid.ie/sites/default/files/publications/SOEF-Advisory-Council-Meeting-9-Presentation-24-September-2024.pdf#page=94)

```powershell
python -m euroenergy swiss-grid-replay --replay-dir outputs/europe-march-19-22-2026 --schedules data/raw/swissgrid/Grenzfluesse-2026.csv --metered data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx --resolution 60 --network-scope europe --hvdc-links data/greenlink-hvdc.csv --workers 6 --output outputs/swiss-grid-greenlink-march-19-22
```

In `nodal_intervals.csv`, positive `hvdc_greenlink_before_mw` and `hvdc_greenlink_after_mw` indicate flow from Wales to Ireland. The scorecard records the supplement's SHA-256 digest and link parameters. The modelled flows reflect dispatch under the stated capacity assumption.

Both cases solved all 96 hours from 19 to 22 March 2026 UTC using the same market archive and Swissgrid observations. The nominal-capacity case removed the modeled shortfall in all ten affected hours. Modeled Greenlink imports after redispatch were 496.5 to 500 MW during those hours.

| Metric | Original network | With Greenlink |
| --- | ---: | ---: |
| Hours with modeled unserved load | 10 | 0 |
| Modeled unserved load (MWh) | 248.9 | 0.0 |
| European upward plus downward redispatch (GWh) | 67.28 | 60.54 |
| Post-redispatch line overloads | 0 | 0 |
| Swiss border-flow MAE, all 384 observations (MW) | 1,018.3 | 1,005.9 |
| Swiss border-flow MAE, 344 observations free of diagnostics in both cases (MW) | 1,005.0 | 991.2 |

The published commercial schedule had a mean absolute error of 589.9 MW against metered Swiss border flows over all 384 observations. The Greenlink case tests how the missing connection affects the physical replay. It uses no Greenlink availability or metered flow series and makes no changes to market clearing.
