# Physical assignment evidence

This audit links asset identifiers, connection points, named sites, candidate model buses, bidding zones and planning areas. It checks the [March 2026 replay](norwegian-spatial.md) against the original grid and reports [coverage by source](benchmarks/physical-assignments-2026.json). It leaves dispatch and forecasts unchanged. No plant in these three studies has a confirmed historical injection bus and voltage.

## What the assignments mean

The [separate Swiss audit](swiss-configuration.md) extends the comparison to a fourth country. It uses resource and generating unit EICs, the federal plant inventory and documented export voltages. Its 42 unit records are excluded from the three-cohort file below.

| Population | Site or connection evidence | Model bus evidence |
| --- | --- | --- |
| [Germany](data-sources.md#german-generation-units-and-candidate-transmission-sites), 116 screened units, 30,562.955 MW net | 99 units have matching April and December register points, including six with corroborated 380 kV grid boundaries totalling 4,948 MW. | 76 have a single geographic candidate, totalling 18,641.705 MW. All six corroborated boundaries belong to units with competing geographic candidates. |
| [France](rte-connections.md), 829 and 848 direct RTE records | 816 December and 834 September records link to operating sites in the June catalog. The two snapshots support 742 March candidates totalling 99,459.741 MW installed. | The published site codes and line voltages do not identify a model bus. |
| [Norway](norwegian-spatial.md), 1,787 hydro plants, 33,910.578 MW positive inventory | One operator-confirmed named station, 1,752 unique NVE matches and 34 unresolved records. | One inferred voltage and 294 geographic candidates account for 19,114.626 MW. The other 14,795.952 MW remain on the existing weights. |

The November German inventory, the two French snapshots and Norway's end-2024 inventory have different dates and capacity measures. Every asset row carries a cohort, identifier scheme, inventory vintage and MW basis. Use the pair `cohort, asset_id` as its key. The 742 French candidates occur in both snapshots. Count those identifiers once when comparing the two dates. The same rule applies to counts of MW within one snapshot.

The [planning correspondence](planning-bridge.md) supplies distinct NO1–NO5 nodes. Germany uses DE00 as a German planning assumption within the wider DE-LU market. FR00 is also an external planning assumption. A planning node never supplies the network bus identifier.

## Optional French municipal screen

The [municipal and voltage comparison](french-spatial.md) overlays candidate buses for the March window. Supplying `--french-links` with that workflow's `links` folder leaves the original 3,580-row combined inventory intact and writes a separate result when a new output directory is chosen. Only the bus evidence and candidate bus columns change. The 173 eligible W-EICs appear in both French cohorts. The 346 updated rows represent 43,372.688 MW counted once. No assignment has a confirmed historical injection bus. Omitting the option reproduces the original [aggregate report](benchmarks/physical-assignments-2026.json).

## German point multiplicity

The two connection inventories agree on 107 unit-to-point links through 37 technical locations to 40 distinct connection points. Four units have two points and two units have three. Together these six units represent 1,954 MW. Summing per point would give 32,680.55 MW for 99 units instead of 29,407.55 MW, an overstatement of **3,273 MW**. The report sums once per unit. The six units with multiple points and the six with corroborated boundaries are separate sets in these captures.

The corroborated network boundaries are different evidence from the plant-side placement tested for three units at Niederaußem. That sensitivity covers 668 quarters in Berlin local time. No generation or flow result from that experiment is pooled with the 672 UTC quarters below.

## Norwegian demand after applying the zonal limits

The audit applies the hourly municipal profiles to all 290 sites, checking the zone and model voltage against the spatial study. Each quarter uses the lower of the municipal allocation and served market load in that zone. A binding limit scales that zone's site proxies proportionally. The remaining served load keeps the control weights. Site values are inferred, including where the municipal energy totals come from meters.

| Zone | Served GWh | Applied proxy GWh | Fallback GWh | Proxy above load MWh | Capped quarters |
| --- | ---: | ---: | ---: | ---: | ---: |
| NO1 | 728.456 | 697.941 | 30.515 | 3.19 | 1 |
| NO2 | 792.728 | 765.243 | 27.485 | 52.11 | 5 |
| NO3 | 580.064 | 561.013 | 19.051 | 0.50 | 2 |
| NO4 | 412.926 | 388.886 | 24.039 | 19.06 | 5 |
| NO5 | 367.083 | 364.059 | 3.024 | 1,011.12 | 210 |
| Total | 2,881.257 | 2,777.143 | 104.114 | 1,085.99 | 223 |

The total counts zone-quarters. NO5 contributed 93.1% of the excess. This identifies where the municipal proxy most often exceeded served demand. It does not identify a metering error. Municipal end use and the market load series have different scopes.

## Reproduce

Use the archived [German connection and boundary reports](data-sources.md#german-generation-units-and-candidate-transmission-sites), the [French audit](rte-connections.md), the [Norwegian weights and replay](norwegian-spatial.md) and their matching base grid. For newly reproduced weights, replace `spatial` with the directory from that workflow. Raw inputs and the three local CSVs remain outside Git.

```powershell
python -m euroenergy.assignment_evidence --generation outputs/data-foundation/generation-assets --norway outputs/data-foundation/market-geography/no-march-2026/spatial --market outputs/data-foundation/market-geography/no-march-2026/split --grid data/grid --output outputs/data-foundation/generation-assets/assignments-v1
python -m pytest -q tests/test_assignment_evidence.py
```

- `assignments.csv` separates site evidence, geographic candidates, inferred station voltage and corroborated network boundaries. The confirmed injection column is empty. The March status applies only to the French two-snapshot comparison.
- `de-location-points.csv` preserves the technical location, point identifier and names in each vintage. Join on the German MaStR identifier. The point count is unassessed in the other cohorts.
- `no-site-demand.csv` gives the municipal allocation before and after caps by bus, bidding zone and planning node for 23–29 March 2026 UTC.
- `summary.json` records source references by hash, dated inventory evidence, coverage and output digests. Both archived Norwegian weight reproductions gave byte-identical combined exports.

The [source notes](data-sources.md) and [Norwegian study](norwegian-spatial.md) give the providers and reuse terms, including Bundesnetzagentur, RTE, NVE, Elhub and Statistics Norway. All assignments here are retrospective. No source receipt supplies contemporaneous day-ahead eligibility.

## Four-country registry

The [Italian audit](italian-locations.md) supplies a separate fifth population with 45 geographic candidates at 36 model buses. The four-country files below preserve their original scope.

The [March registry](benchmarks/march-2026-physical-registry.json) links the French municipal screen, German connection points, Norwegian hydropower and Swiss generating units to the same 47-area network and planning registry. It retains **2,687 records**, including 548 candidate assignments at 268 buses. Of those assignments, 547 are geographic candidates and one uses an operator-confirmed station with inferred voltage. None establishes a historical injection bus.

| Population used for the week | Units with candidate / population | Distinct buses | Candidate MW / sample MW | MW coverage |
| --- | ---: | ---: | ---: | ---: |
| German extra-high-voltage screen | 76 / 116 | 22 | 18,641.705 / 30,562.955 | 60.99% |
| French stable direct connections | 173 / 742 | 91 | 43,372.688 / 99,459.741 | 43.61% |
| Norwegian positive-capacity hydro | 295 / 1,787 | 152 | 19,114.626 / 33,910.578 | 56.37% |
| Swiss listed A95 units | 4 / 42 | 3 | 2,983.000 / 12,923.700 | 23.08% |

These are separate denominators with different capacity definitions. German evidence comes from later registers, Norwegian values carry forward end-2024 data and the Swiss resources have separate effective dates. The French snapshots contain 862 distinct identifiers. Only the 742 consistent March pairs enter the table and each enters once. The Swiss parent resource table retains 32 facilities and flags the seven without unit detail. It stays separate from the unit capacities.

The German links recover control area names for 99 units. The six corroborated German network boundaries remain separate from candidate injection buses. Each candidate, boundary and alternative Swiss voltage is checked against the commercial zone of its actual model bus. The common study interval covers 23–29 March 2026 UTC. This interval bounds the retrospective comparison. It cannot certify that a connection was in service. No record is eligible for operational dispatch or day-ahead forecast use.

The 290 Norwegian site allocations reconcile with served demand in each of the five zones in the 47-area replay. The municipal proxies supply 2,777.143 GWh of 2,881.257 GWh (96.39%). The remaining 104.114 GWh retains the original fallback allocation.

A screening calculation sums modeled ratings on all branches incident to each candidate bus. This is a necessary bound on exports without local consumption. It cannot prove that the network can carry those exports simultaneously. Counting all incident branches, no assigned capacity exceeds this bound. Removing transformer paths from the sum flags one French bus with four candidate units totaling 3,660 MW against 2,513.64 MW of other branch ratings. This identifies a voltage-sensitive mapping for investigation.

### Rebuild the registry

Use the [assignment export with French candidates](french-spatial.md), the [Swiss register](swiss-configuration.md) and the original March joint grid. Choose a fresh destination. The source receipts, asset identifiers and full exports remain local.

```powershell
$base = 'outputs/data-foundation'
python -m euroenergy.physical_registry --folder "$base/generation-assets/fr-regional-02/assignments" --swiss "$base/swiss-units-2026/configuration-01" --output "$base/physical-registry-repeat"
python -m pytest -q tests/test_physical_registry.py tests/test_assignment_evidence.py tests/test_swiss_configuration.py
```

The two local builds used separate upstream exports. All five CSVs and the report were identical. The schema `euroenergy.assignment/1` uses the pair `cohort, asset_id` as its key and retains the study dates, original evidence status, candidate voltage, zone EIC and planning basis. Join the separate German point table by MaStR ID and the Swiss resource table by resource EIC. Use the Norwegian bus ID to link the municipal demand table.

## Five-country registry and transformer groups

The [five-country comparison](benchmarks/march-2026-transformer-groups.json) appends 138 reconciled Italian units to the March file. The first 2,687 records retain their original bytes. The combined set has 2,825 units or plants and 593 candidate assignments at 304 buses, including the 45 [Italian candidates](italian-locations.md). Each population keeps its own MW basis. None has an operator-confirmed injection bus. Demand coverage and operational dispatch are unchanged.

The test asks whether the modeled grid could export all candidate capacity simultaneously with zero local consumption and no other injections. It first sums the ratings incident to each bus. It then groups buses connected by transformers and counts each outgoing branch once, retaining parallel lines and excluding every internal branch. For a group, take the larger of the sum of individual shortfalls and the shortfall across the shared boundary. Adding those two quantities would count some of the same MW twice.

With the full network available, none of 296 groups violates either necessary condition. This check says nothing about internal electrical feasibility, downstream constraints or actual generation. For example, four French units totalling 3,660 MW at one candidate 225 kV bus exceed the 2,513.64 MW of direct non-transformer connections by 1,146.36 MW. Across both sides of that transformer group the model provides 13 outgoing branches totalling 16,813.448 MW. The discrepancy depends on how the transformer is treated.

Two sensitivities remove the largest outgoing model branch or one AC circuit, separately for each group. The line file agrees with all 8,994 active line identifiers, endpoints and ratings. Of those lines, 2,499 represent multiple circuits. The second test divides each line's rating equally between its listed circuits, removes the largest resulting circuit and leaves other types of branch intact. Both tests retain the replay convention of using the grid's nominal ratings as MW proxies.

| Population | Groups | One outgoing branch | Shortfall without largest branch | Shortfall without largest AC circuit | MW shortfall in circuit test |
| --- | ---: | ---: | ---: | ---: | ---: |
| Germany | 22 | 11 | 12 | 4 | 1,644.898 |
| France | 88 | 17 | 17 | 16 | 2,718.870 |
| Italy | 35 | 8 | 9 | 7 | 4,374.444 |
| Norway | 148 | 19 | 19 | 17 | 2,921.950 |
| Switzerland | 3 | 0 | 0 | 0 | 0 |
| Group count | 296 | 55 | 57 | 44 | — |

The multi-exit German group with 1,024.55 MW of candidates has a 41.438 MW shortfall under whole-branch removal. The largest single circuit is only 491.556 MW, so the shortfall disappears in that sensitivity. The multi-exit Italian group with 775 MW still exceeds the remaining 491.556 MW by 283.444 MW. These results identify priorities for checking grid simplification and facility locations. They cannot establish actual contingency performance, outages, connection limits or a need to change dispatch.

Use two independent runs of the four-country commands above and the [Italian workflow](italian-locations.md#reproduction). Keep all asset records local. The two builds reproduced all three CSVs and the report byte for byte. The original German point, Swiss resource and Norwegian demand files remain linked through the four-country report.

```powershell
$base = 'outputs/data-foundation'
foreach ($id in '01','02') {
    python -m euroenergy.transformer_groups --original "$base/physical-registry-march-$id" `
        --locations "$base/italian-assignments/march-$id" `
        --stable "$base/input-lineage/verified-zone-configuration-checked-$id/stable.json" `
        --output "$base/transformer-check-$id"
    if ($LASTEXITCODE -ne 0) { throw $id }
}
foreach ($name in 'assets.csv','candidate-buses.csv','transformer-groups.csv','verified.json') {
    if ((Get-FileHash "$base/transformer-check-01/$name").Hash -ne (Get-FileHash "$base/transformer-check-02/$name").Hash) { throw $name }
}
python -m pytest -q tests/test_transformer_groups.py tests/test_physical_registry.py tests/test_italian_locations.py
```
