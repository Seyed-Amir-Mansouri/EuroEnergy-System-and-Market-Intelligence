# European market and grid evidence

The [machine-readable report](benchmarks/european-evidence-2026.json) combines the original [historical coverage assessment](european-price-evidence.md), the [dated planning registry](planning-bridge.md), five independent market comparisons, annual and dated production registers, and [physical assignments](physical-assignments.md). It distinguishes evidence for different uses. A supported historical price series says nothing about forecast eligibility or the location of a particular generating machine.

## Reading the coverage fields

- `areas` contains 53 price-zone entries and the reasons for each March classification. Among the 50 catalogued areas, 38 are supported at quarter-hour resolution, six are approximated and six are unsupported. BA, GB and MD are three further entries outside that catalog. The [coverage definitions](european-price-evidence.md) apply to the March price comparison. The country and territory section retains load provenance, observed and interpolated intervals, market areas and bus counts.
- `split_market` links the 18 priority zones to their control-area EICs, inferred planning references, six-phase connectivity and unserved energy in the reference scenario through 2050. It distinguishes reconciled generating units, annual production-facility matches, Norwegian municipal demand proxies and Italian geographic candidates. The [five-country comparison](physical-assignments.md#five-country-registry-and-transformer-groups) keeps each network cohort's own MW definition.
- Each of the 18 zones includes every independent week's network bus count, register status and screened capacities. The [Italian scale exclusions](independent-configuration.md#capacity-quality-and-exclusions) leave quantities null for August and November. Null means missing or outside the study. A count of zero in SE2 means no reconciled machine list. The [annual capacity check](annual-capacity.md) separately finds 52 matching parent ratings there.

## Independent comparison

The original 33-area national control and 47-area joint reconstruction are compared on the same UTC quarters, 38 observed zones and 17 domestic spreads. The independent panel consists of 3,360 quarters. The March development week remains separate. These simulations use retrospective inputs, including observed generation. They cannot establish day-ahead forecast performance. The control and joint cases also differ in load and offer allocation. The differences cannot be attributed solely to zone boundaries.

| Replay dates in 2026 | National price MAE | Joint price MAE | National spread MAE | Joint spread MAE |
| --- | ---: | ---: | ---: | ---: |
| 18–24 May | 43.975 | 43.013 | 12.967 | 13.178 |
| 6–12 July | 45.830 | 43.375 | 13.595 | 13.698 |
| 20–26 July | 58.276 | 55.620 | 15.299 | 15.889 |
| 24–30 August | 78.631 | 77.726 | 17.603 | 17.884 |
| 9–15 November | 139.742 | 138.056 | 35.891 | 36.931 |
| **Five independent weeks** | **73.291** | **71.558** | **19.071** | **19.516** |
| March development, 23–29 March | 48.918 | 44.105 | 18.092 | 18.782 |

All four columns use €/MWh. The joint case lowered price MAE and raised spread MAE in every independent week. Omitting each week in turn left price gains of €1.502–1.940/MWh and spread regressions of €0.296–0.531/MWh. These are descriptive sensitivity checks. No independent outcome was used to tune a model.

Price error fell in 31 zones. It rose in DK2, NO5, Calabria, Centre-South Italy, Sardinia, Sicily and South Italy. The largest deterioration was DK2 at €7.865/MWh. The Danish internal spread worsened by €8.603/MWh. Seven domestic spreads improved, five worsened and five were unchanged within €0.00000001/MWh. The joint reconstruction preserves commercial distinctions even where measured errors remain high.

## Other measures

| Five independent weeks | Comparable observations | National | Joint |
| --- | ---: | ---: | ---: |
| Zonal price MAE (€/MWh) | 127,680 | 73.291 | 71.558 |
| Spread MAE (€/MWh) | 57,120 | 19.071 | 19.516 |
| Generation MAE (MW) | 976,849 | 287.128 | 288.899 |
| Generation MAE excluding realized output proxies (MW) | 653,979 | 428.865 | 431.510 |
| Free commercial exchange MAE (MW) | 90,720 | 1,137.196 | 1,138.800 |
| Simulated unserved demand (MWh) | 3,360 quarters | 499,031.308 | 499,031.308 |
| Artificial supply (MWh) | 3,360 quarters | 0 | 0 |
| Artificial absorption (MWh) | 3,360 quarters | 994.600 | 994.600 |
| Archived elapsed time (seconds) | Five original runs each | 231.57 | 321.04 |

The joint model took 89.47 seconds longer across the original runs. Those timings depend on local conditions. It also represented 56,160.457 MWh more demand and generation over these weeks. Commercial exchanges are distinct from [physical meter comparisons](data-foundation-readiness.md). The full comparison shows regressions in generation and commercial exchange despite the aggregate price improvement.

A second calculation excludes the union of diagnostic times across controls for each week. The common sample has 3,312 quarters. Price MAE changes from 72.823 to 71.107 €/MWh and spread MAE from 19.037 to 19.501 €/MWh. The commercial exchange comparison reverses direction, from 1,134.824 to 1,134.266 MW. Keep both samples visible when assessing robustness.

## Generation, commercial exchanges and physical flows

The [dispatch and meter report](benchmarks/european-dispatch-2026.json) checks each comparison against source records. It verifies the input manifests and the original dispatch, recalculates energy balance and reopens the raw production and trade archives. It preserves missing and negative net production as exclusions from the gross generation comparison. For reported trade, the sign convention is positive from the first named area to the second. Source imports in GW are converted to MW before comparison. Only freely cleared corridors enter the exchange score.

Across the five independent weeks, reservoir generation MAE rose from 671.32 to 720.05 MW over 73,911 country-quarters. Weighted by its share of 976,849 observations, this contributed +3.69 MW to the overall change of +1.77 MW. Gas generation improved by 16.70 MW over 98,090 observations, offsetting 1.68 MW of that increase. The report separates all 17 fuels. The largest improvement among the 27 commercial corridors was Belgium–Netherlands at 113.55 MW. Spain–France worsened by 77.07 MW. Overall, 14 commercial corridors improved and 13 worsened.

The paired [physical meter studies](independent-replay.md#metered-flows) cover 6–12 July and 9–15 November 2026 UTC. Both use the national and joint cases with the original regional dispatch rules. The reader checks the archived model traces and reloads the meter observations after clearing. Swedish and Italian totals pool observations across their signed boundaries. The Great Belt comparison averages four simulated quarters per native hour and retains separate readings at both terminals of one link.

| Meter comparison | Matched observations | National MAE (MW) | Joint MAE (MW) |
| --- | ---: | ---: | ---: |
| NO5 → NO2 | 1,344 quarters | 291.44 | 452.65 |
| Sweden, three cuts | 4,032 boundary-quarters | 3,197.46 | 2,362.03 |
| Italy, seven cuts | 9,408 boundary-quarters | 1,430.71 | 1,211.13 |
| Great Belt west | 336 hours | 530.55 | 276.58 |
| Great Belt east | 336 hours | 529.27 | 275.45 |

The largest reduction was 3,068.37 MW on SE2 → SE3, while SE3 → SE4 worsened by 928.69 MW. Sicily → Calabria and Centre-North → North also worsened. The direction of each change held after excluding 36 diagnostic quarters and the corresponding nine Great Belt hours. These results apply to the two weeks with matching regional controls. The other independent studies have different physical comparisons. No meter readings or scores were used to adjust the models.

## Reproduction

Use the original [March](european-price-evidence.md), [May](italian-independent.md), [July and November](independent-replay.md), [late July](external-independent.md) and [August](nordic-independent.md) archives. The reader checks the input hashes, aligns each actual price and diagnostic timestamp, rebuilds every paired price and spread MAE from the original CSV exports, and checks each result against its frozen study. Generation and exchange errors use the archived observation counts and means. Pooling requires equal counts between models in each period. Missing comparisons cannot enter as zeros.

```powershell
python -m euroenergy.european_evidence --base outputs/data-foundation --output outputs/data-foundation/european-evidence-repeat.json
python -m scripts.verify_european_dispatch --root data --base outputs/data-foundation --output outputs/data-foundation/dispatch-assessment-repeat.json
python -m pytest -q tests/test_european_evidence.py tests/test_european_dispatch.py tests/test_planning_windows.py tests/test_annual_capacity.py
```

The first command produced byte-identical reports under Python hash seeds 146 and 219. The dispatch and meter check reproduced under seeds 123 and 9017 with SHA-256 `96e74851142de9d33693aab3196938b1788df6efaeb54bd815af7f51f437ebbf`.
