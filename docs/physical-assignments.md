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
