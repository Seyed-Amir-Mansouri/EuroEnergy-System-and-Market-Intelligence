# Norwegian hydropower and municipal demand on the transmission grid

The combined allocation reduced NO5 to NO2 flow MAE from **453.87 to 410.80 MW** across the 672 UTC quarters of 23–29 March 2026. Every day improved relative to the equal-site control. The market replay and meter series were identical across all six cases. The new control reproduced the [earlier five-zone control](zonal-replay.md) flow CSV byte for byte.

The [solver comparison](norwegian-cut-range.md) repeated both allocations over all 672 quarters. The improvement was 37.19 MW with an interior-point schedule solve and 38.35 MW using the midpoint of the feasible interval. In 627 quarters the meter was still outside the combined case's interval by more than 1 MW.

The [dated European register comparison](zone-configuration.md#norwegian-site-candidates) checks the NVE evidence against 115 stable Norwegian hydro facilities. It finds 73 same-zone name candidates. Five have matching capacity and voltage at a candidate bus. This comparison leaves the allocation experiment unchanged.

## Development results

| Allocation | Cut MAE (MW) | Mean signed error (MW) | External energy rerouted (GWh) | Days with lower MAE than control | Solve time (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Equal site weights | 453.87 | +81.32 | 128.97 | — | 78.1 |
| Hydro | 435.94 | +98.24 | 112.02 | 5 | 68.6 |
| All municipal demand | 430.10 | +10.42 | 140.85 | 7 | 66.7 |
| Private and business demand | 438.48 | −14.27 | 140.60 | 5 | 74.2 |
| Hydro and all municipal demand | **410.80** | +18.61 | 119.95 | 7 | 66.7 |
| Hydro with private and business demand | 418.46 | +3.96 | **111.94** | 6 | 77.8 |

The main comparison uses the [ENTSO-E](https://transparency.entsoe.eu/) A11 meter for the entire cut, positive from NO5 to NO2. The solver reads the meter only after solving every quarter. Signed error is model minus meter. Each case kept all 672 quarters within ratings with zero unserved energy and zero artificial balancing. The absolute national net exchange change stayed below 0.000001 MW. Rerouting counts each MWh once across the sending and receiving external borders.

The combined case moved 1,436.47 GWh of load and 841.30 GWh of generation between sites. The demand cap removed 1.086 GWh of proxy volume across 223 zone-quarters. The remaining proxy supplied 2,777.143 GWh of the 2,881.257 GWh of served load. The maximum absolute change to any zone's demand, output or headroom was below 0.000001 MW.

**Decision.** Keep both combined cases available for comparison. Using all demand gave the best measured cut accuracy. Leaving industrial load on equal weights gave the smallest bias and least rerouting. Both still require substantial changes to external schedules. One March development cut cannot establish performance in other seasons or resolve individual connections. The default regional allocation is unchanged.

## What can be located

The [NVE hydropower workbook](https://www.nve.no/energi/energisystem/vannkraft/modell-av-norsk-og-nordisk-vannkraft/) covers the end of 2024. The study carries its declared price areas and nameplate capacities forward as a sensitivity. All 673 available module areas agree with the workbook's plant area. Of 1,820 plant identifiers, 1,787 have positive capacity totalling 33,910.58 MW. The other 33 signed entries sum to −104.09 MW and receive no generation weight. The [station layer](https://kart.nve.no/enterprise/rest/services/Vannkraft1/MapServer/0) was captured on 14 December 2026. A later point snapshot cannot establish a March operating configuration.

| Evidence | Positive plants | Capacity (MW) |
| --- | ---: | ---: |
| Operator-confirmed connection to a named station | 1 | 250.00 |
| Unique registry match, in service by 2024 | 1,752 | 32,002.17 |
| Ambiguous, absent or later station | 34 | 1,658.41 |

[Statnett, section 5.3.1](https://www.statnett.no/contentassets/0b93953a778f438e946bb4c5e0513a03/melding---420-kv-blafalli-mauranger-samnanger-.pdf#page=23) confirms that the Mauranger plant connects to Mauranger substation. The [station relation](https://api.openstreetmap.org/api/0.6/relation/7805329/3.json) includes several voltage levels. Its NO5 300 kV model bus is a proxy. No generating unit has an operator-confirmed injection voltage in this exercise.

Another 294 positive plants have a unique nearest AC site within 5 km that agrees with their workbook zone. Ties, mismatched zones and more distant sites receive no such assignment. Across the station inventory, 88 nearest-site zones conflict with plant zones. The [earlier geographic screen](data-sources.md#norwegian-hydropower-stations-and-bidding-areas) used polygon membership and a different eligibility rule. It counted 297 records.

| Area | Inferred planning node | Eligible AC sites | Plants with a bus proxy / positive plants | Capacity with proxy / total (MW) | Municipal allocation before caps (GWh) |
| --- | --- | ---: | ---: | ---: | ---: |
| NO1 | NOS1 | 40 | 23 / 195 | 826 / 3,778 | 697.94 |
| NO2 | NOS2 | 92 | 119 / 499 | 8,756 / 11,538 | 765.30 |
| NO3 | NOM1 | 48 | 55 / 537 | 1,215 / 4,915 | 561.01 |
| NO4 | NON1 | 45 | 30 / 274 | 2,250 / 5,351 | 388.91 |
| NO5 | NOS3 | 65 | 68 / 282 | 6,067 / 8,328 | 365.07 |

The only matching onshore graph in the TYNDP 2026 [nodes](https://2026-data.entsos-tyndp-scenarios.eu/input/model-input/national-trends/Nodes.zip) and [line data](https://2026-data.entsos-tyndp-scenarios.eu/input/model-input/national-trends/Line-data.zip) is the same in 2030, 2035, 2040 and 2050, given the listed foreign-node assumptions. Offshore connections are excluded. This inference transfers no capacities or historical assignments to future years.

## Demand and allocation limits

[Elhub's hourly municipal file](https://data.elhub.no/download/consumption_per_group_municipality_hour/2026/consumption_per_group_municipality_hour-all-en-2026-03-00.csv) contains 743 hours in March 2026 local time, including the clock change. It has three consumer groups across 357 municipalities plus an unknown code. The loader checks all 797,982 rows and uses 168 UTC hours. Of 2,780.071 GWh of metered end use, 1.842 GWh had unknown municipality and received no local weight. Industrial users consumed 1,260.661 GWh of the identified total. Source credit [Elhub, CC BY 4.0](https://elhub.no/data-og-innsikt/datakatalog).

The [2025 Statistics Norway population grid](https://data.norge.no/nb/datasets/499fa3a0-67aa-33bc-936a-1af4210697a5/befolkning-pa-rutenett-1000-m-2025) places 5,585,868 residents in 55,268 one-kilometre cells. Cell centres must lie in one [2026 Kartverket municipality](https://nedlasting.geonorge.no/geonorge/Basisdata/Kommuner2026/GeoJSON/) and one dated zone polygon. A unique nearest site in that zone receives the population weight. All 357 municipalities matched. Centres representing 222 residents were outside municipal interiors. Repairs to self-intersections in polygons 4621 and 4641 changed the coordinate areas by less than two parts in ten trillion. Population provides a location estimate, with no evidence of individual supply circuits.

The municipal file is in kWh. Each hourly MWh value supplies average MW for four quarters. End use is capped independently at each zone's served load in each quarter. Any remainder retains equal AC site weights. The nonindustrial case maps only private and business demand. The hydro cases redistribute generation and available headroom in proportion to assigned positive nameplate MW within each zone. Reservoir, run-of-river and pumped generation share this proxy. The unresolved 14,795.95 MW stays in the denominator, leaving that share uniformly distributed. The comparison preserves zonal demand, generation, unused capacity and national net exchange. It changes no clearing prices or market schedules. The physical solver can redistribute flows across external paths.

On 14 December 2026 the [municipality capabilities endpoint](https://nedlasting.geonorge.no/api/capabilities/9bc064e3-6c34-4c3a-8421-00290052e9c0) and the [2025 population GeoPackage directory](https://nedlasting.geonorge.no/geonorge/Befolkning/BefolkningsstatistikkRutenett1km2025/GPKG/) returned HTTP 404. The alternatives were the 2026 municipality GeoJSON and 2025 population GML. The municipality archive has a July 2026 modification date. Original release and revision records for March are unavailable here. These are retrospective inputs. They are excluded from forecast preflight and independent evaluation. Keep the underlying archives local and review [NVE terms](https://www.nve.no/om-nve/aapne-data-og-api-fra-nve/) and [OpenStreetMap attribution and licensing](https://www.openstreetmap.org/copyright) before reuse.

## Reproduce the comparison

Use Python 3.11 with the `metered` and `spatial` extras. Prepare the five-zone [Norwegian replay](zonal-replay.md#reproduction), the same electrical crosswalk, the Fingrid country correction and the separate [meter archive](zonal-replay.md). The measured run used the EUR-checked `split-eur` market replay. The ordinary `split` replay has the same three market CSV hashes in this development archive. Use the exact same crosswalk as the selected replay.

`norwegian_archive` checks the pinned inputs and retrieves missing public files into `data/raw`. Existing files are preserved. A changed NVE snapshot, revised Elhub series or changed static archive requires the original local vintage to reproduce these figures. All subsequent commands run offline. Choose an unused prefix for each new run.

```powershell
$runs = 'outputs/data-foundation/market-geography/no-march-2026'
$prefix = "$runs/sites-v1"
$geo = 'data/raw/pilot-market-geography/norway-march-2026'
$market = "$runs/split-eur"
$crosswalk = 'outputs/data-foundation/commodities/other-non-res/norway-march-electrical'
$grid = @('--zone-crosswalk', $crosswalk, '--zone-registry', 'data/norway-market-march-2026.json',
          '--bus-country-assignments', "$geo/fingrid-utsjoki/replay-country-assignments.csv")
python -m euroenergy.norwegian_archive --root data
if ($LASTEXITCODE -ne 0) { throw 'Required spatial archives could not be verified' }
python -m euroenergy norway-spatial @grid --radius-km 5 --output $prefix
if ($LASTEXITCODE -ne 0) { throw 'Allocation failed' }
$variants = [ordered]@{
  control = @()
  hydro = @('--spatial-hydro')
  demand = @('--spatial-demand', 'all')
  both = @('--spatial-demand', 'all', '--spatial-hydro')
  nonindustrial = @('--spatial-demand', 'nonindustrial')
  mixed = @('--spatial-demand', 'nonindustrial', '--spatial-hydro')
}
foreach ($key in $variants.Keys) {
    $flags = $variants[$key]
    if ($key -ne 'control') { $flags += @('--norway-spatial', $prefix) }
    python -m euroenergy zonal-flow @grid @flags --replay-dir $market --preserve-net-exchange --origin NO5 --destination NO2 --observations data/raw/entsoe/no5-no2-20260323-20260330 --output "$prefix-$key"
    if ($LASTEXITCODE -ne 0) { throw "Regional replay failed for $key" }
}
python -m euroenergy.norwegian_comparison --weights $prefix --output "$prefix-results.json"
```

The comparison checks all six flow files, the registry, market replay, exact observation series, boundary, site manifest, energy balance and national net exchange. Each row represents a UTC quarter. Regional solve times exclude input processing and vary by machine and concurrent workloads. The [machine-readable results](benchmarks/march-2026-norwegian-spatial.json) include daily errors, movement volumes, coverage, hashes and source receipts.
