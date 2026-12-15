# French regional demand, generation and candidate buses

For **23–29 March 2026 UTC**, using prior-week regional demand profiles and generation shares reduced regional demand MAE from 649.26 to **220.81 MW**, generation MAE from 3,214.94 to **772.78 MW** and net import MAE from 3,376.63 to **897.18 MW**. Each comparison uses 4,032 region–half-hour pairs. The [machine-readable results](benchmarks/march-2026-french-spatial.json) include every region, daily errors, a repeat run and a second calculation from the saved model arrays.

These are retrospective spatial comparisons within the [47-area European replay](european-price-evidence.md). All six cases retain the same French quarter-hour totals for demand, generation and available headroom. Regional net import is allocated demand minus allocated generation. It is compared with RTE's reported regional exchange. This checks regional net positions only. It cannot validate individual lines, power-flow distribution, plant injections or prices.

## Where the model can place assets

The archived [June 2026 RTE catalogue](https://odre.opendatasoft.com/explore/dataset/postes-electriques-rte/) includes site codes and departments. RTE explains that access to infrastructure coordinates has changed for public safety reasons. The public file has no site coordinates. The [two-register audit](rte-connections.md) established 742 March candidates totalling 99,459.741 MW. Those records retain their W-EICs and source codes. The delivery municipality (`codeinseecommune`) differs from the installation municipality (`codeinseecommuneimplantation`) for 59 units representing 5,128.45 MW. Both fields and the reported voltage must agree across the December 2025 and September 2026 snapshots.

We assigned existing model buses to the [2026 administrative boundaries from data.gouv.fr](https://www.data.gouv.fr/datasets/contours-administratifs) using the connected in-service AC inventory. The 5 m and 100 m variants describe different simplifications of the same administrative data. Agreement checks sensitivity to simplification. It provides no independent evidence of a physical connection. Paris, Lyon and Marseille include both municipal and district polygons. A district contributes its parent code only when the parent polygon also covers the bus.

- Of 1,210 connected AC buses, **1,206** have matching region and fine municipal evidence. Four remain unassigned to regions. **1,192** have the same municipality under both simplifications. Sixteen invalid mainland polygons in the coarser data were skipped.
- At the same declared voltage, 224 records have one stable delivery-municipality candidate, compared with 211 using the installation municipality. These preliminary counts precede the site and department checks.
- Require the published site department to agree with the delivery department, the municipality and voltage to give one bus under both maps, the bus to be in the same region, and different sites to have distinct candidates. Reject multiple delivery municipalities at the same site and voltage. A common bus may still serve multiple units of one site.

| First applicable outcome | Records | Installed MW |
| --- | ---: | ---: |
| Voltage absent from this AC grid | 449 | 8,725.263 |
| Site and delivery departments differ | 73 | 33,581.750 |
| No matching bus in the municipality at that voltage | 20 | 3,719.440 |
| Competing model buses | 27 | 10,060.600 |
| Geographic candidate | 173 | 43,372.688 |

The 173 records span 90 sites and 91 candidate buses. A site may have several voltage levels. The department mismatch can reflect a genuine remote connection. It is insufficient grounds for relocating the plant. No injection bus is operator-confirmed. FR remains the market zone and FR00 an external planning assumption. The combined assignment workflow preserves each register vintage and the exclusions. Count these 173 W-EICs once across the two snapshots.

## Regional comparison

The consolidated [RTE éCO2mix regional archive](https://odre.opendatasoft.com/explore/dataset/eco2mix-regional-cons-def/) reports consumption, production by source, pumping and physical exchange every 30 minutes. The archive blends measurements with estimated components. It can be revised. Calibration uses **16–22 March UTC** only. The 23–29 March observations enter scoring after allocation. All 672 simulated quarters are retained. The scorer averages each pair into one half-hour before calculating errors.

| Allocation | Demand MAE (MW) | Generation MAE (MW) | Net import MAE (MW) |
| --- | ---: | ---: | ---: |
| Existing equal site weights | 649.26 | 3,214.94 | 3,376.63 |
| Prior-week demand shares | 240.10 | 3,214.94 | 3,254.36 |
| Weekday and weekend demand profiles | 220.81 | 3,214.94 | 3,254.33 |
| Prior-week demand and generation shares | 240.10 | 772.78 | 919.87 |
| Same shares with nuclear capacity allocation | 240.10 | 961.04 | 1,080.13 |
| Demand profiles and prior-week generation shares | 220.81 | 772.78 | 897.18 |

Demand profiles use separate UTC half-hour buckets for weekdays and weekends. Generation shares come from the calibration week's regional energy by technology. Gas and oil form the thermal group. Biomass and waste proxy bioenergy. Run-of-river, reservoir and pumped generation form the hydro group. Negative pumping stays separate. The model has no battery generation in these quarters. Reserve follows each fuel's allocation. Within each region the original bus weights remain proportional. The four unresolved buses keep their original share of national totals, including 30.118 GWh of load and 39.786 GWh of generation during the week. They are excluded from regional sums and retained in the national reconciliation.

The nuclear sensitivity divides the replay's nuclear output and headroom by reported installed capacity for 57 units. It places 24 geographic candidates (25,340 MW) at their candidate buses, with the remaining capacity on regional weights. This worsened generation error relative to using preceding production shares. Capacity alone does not capture availability. Regional scores cannot establish whether a candidate bus within a region was correct.

The final row combines the two promising alternatives after the first comparison. It is exploratory. Its errors improved on each UTC day versus equal site weights. Weekly demand error still increased in Occitanie and Auvergne-Rhône-Alpes. All 12 regions improved for generation and net imports. No day-ahead or other frozen validation period informed the choices. The [independent comparison](france-independent.md) later confirmed the aggregate regional gains on two fresh weeks. The July physical grid test favoured the existing allocation.

## Source quality and reproducibility

The UTC export had 8,088 rows. On **29 March 2026** each of 12 regions had duplicate UTC starts at 01:00 and 01:30. The 02:00 and 02:30 Paris labels did not exist on that Sunday. We preserved both in the raw export and required a single row whose local date and time agree with the UTC timestamp. This leaves 8,064 valid rows across the two weeks. Twelve excluded rows differed in modelled fields. The 01:30 UTC variants differed by 872 MW in national demand. Excluding both half-hours across all regions gives 220.48, 772.96 and 898.38 MW respectively for the combined case.

RTE generation plus signed physical imports and pumping less consumption has 4.43 MW mean absolute residual in the scoring week and a 101 MW maximum. We did not add artificial generation to balance these observations. On the 3,422 region–half-hours with residuals at most 5 MW, the combined errors were 223.03, 785.78 and 911.91 MW. Treating pumping as additional demand changes the full-panel load MAE to 311.37 MW. The primary panel retains every valid half-hour.

Two complete runs matched across 12 files, including all six sets of bus arrays. A second calculation built UTC instants from the local RTE labels, reaggregated bus values using a separate grouping and checked each national total against the original market files. The largest national discrepancy was below 0.000001 MW. The source schema preserves RTE's Licence Ouverte 2.0, the retrospective capture, processing timestamp and unknown initial publication. The 2026 boundary catalogue identifies ODbL. Keep the underlying geometry, register rows and bus arrays local. None is eligible for forecasting.

## Reproduce

Use the [original French archives](rte-connections.md#reproduction), the [audited European market replay](european-price-evidence.md#reproduction) and the spatial dependency. The archive command downloads the regional data and the three geographic resources only when a new folder is specified. The historical benchmark uses the original December capture. A fresh capture can differ as RTE revises its estimates.

```powershell
$raw = 'data/raw/pilot-unit-registry/rte/regional-2026-03'
if (Test-Path -LiteralPath $raw) {
    python -m euroenergy.french_archive --folder $raw
} else {
    python -m euroenergy.french_archive --folder $raw --acquire
}
$base = 'outputs/data-foundation/generation-assets'
$one = "$base/fr-regional-reproduction"
$two = "$base/fr-regional-repeat"
foreach ($folder in @($one, $two)) {
    python -m euroenergy.french_geography --folder $raw --output $folder
    python -m euroenergy.french_bus_candidates --folder $raw --areas $folder --output "$folder/links"
    python -m euroenergy.french_spatial --folder $raw --areas $folder --links "$folder/links" --output "$folder/comparison"
}
python -m euroenergy.french_validation --first $one --second $two --output "$one/verified.json"
$no = 'outputs/data-foundation/market-geography/no-march-2026'
python -m euroenergy.assignment_evidence --generation $base --norway "$no/spatial" --market "$no/split" --grid data/grid --french-links "$one/links" --output "$one/assignments"
python -m pytest -q tests/test_french_spatial.py tests/test_assignment_evidence.py tests/test_source_inventory.py
```

The optional French attachment requires the benchmark's register audit, source digests and geography. The [cross-source inventory](source-inventory.md) can also verify the regional observations separately. A byte comparison assumes consistent source bytes and serialization versions. Run timings are retained separately.
