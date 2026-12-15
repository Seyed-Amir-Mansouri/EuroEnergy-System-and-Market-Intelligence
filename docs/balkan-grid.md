# Bulgaria–Greece grid comparison

The [full-week comparison](#full-week-comparison) finds that revised Bulgarian transfer limits reduced flow MAE by 12.16 MW across 1,176 border-hours on the original grid. Adding a second 400 kV circuit had a smaller regional effect and increased error on Bulgaria–Greece itself. Keep the candidate separate from the reference pending better evidence on terminals, availability and ratings. The [initial comparison](benchmarks/march-2026-balkan-grid.json) covers the seven noon hours on each border.

## Grid evidence

Greece's transmission system operator IPTO [reported energizing the second connection](https://www.admie.gr/en/kentro-typoy/press-releases/new-greece-bulgaria-electrical-interconnection-has-been-completed) between Nea Santa and Maritsa East, with trial operation beginning 30 June 2023. The commissioning account gives 151 km. The earlier [project description](https://www.admie.gr/en/node/1312) lists about 130 km and a 2,000 MVA thermal limit. Neither page confirms the operating status or limits in each quarter of 23–29 March 2026.

The original 6,737-bus grid has one crossing, `merged_way/252077755-400+2`. The [12 February 2026 PyPSA-Eur OpenStreetMap network](https://zenodo.org/records/18619025) includes a second, `merged_way/1024246754-400+2`. Five ODbL 1.0 network files were checked against the archive's published MD5 values. [Source receipts](benchmarks/march-2026-balkan-grid.json) also record SHA-256 digests, retrieval dates and the two operator pages. The [topology check](../euroenergy/balkan_topology.py) verifies the crossing inventory, branch connections, voltage, AC status and bus geography before adding one line. The original 9,974 branches, bus assignments and equal site weights are identical in the two cases.

| Bus in the February network | Reference bus | Distance | Evidence |
| --- | --- | ---: | --- |
| `way/1287693974-400` | Same identifier | 20 m | Bulgarian endpoint with matching OSM identifier |
| `virtual_way/1024249021:0-400` | `GR3-400` | 2.211 km | Candidate Greek junction at the end of the existing segment |
| `way/141220249-400` | `GR4-400` | 77 m | Candidate inland connection shared by two lines |

The two Greek networks share segment `way/1330765242-400` and inland line `way/252078731-400`. The new crossing and the corresponding Greek segment in the February network span 152.83 km. The test retains the original Greek segment's 6.704 Ω reactance, adds 30.288 Ω for the crossing and uses the new line's numerical MVA rating as a 1,787.476 MW proxy in the lossless DC model. None of the three bus assignments has operator confirmation. The added line carried at most 403.81 MW, 22.59% of its proxy rating.

## Matched meter results

Each day from 23 through 29 March 2026, the model solved four quarters from 12:00 to 13:00 UTC. Seven consecutive days at one time of day provide a development sample of 28 quarters out of 672. The clock stays in UTC across the daylight saving change. Each observed value is the net of the two hourly ENTSO-E A11 directions. Each prediction is the mean of four constrained quarter-hour flows summed over all branches on that boundary, positive from the first area to the second. Greece–Albania is a physical crossing. Neither Turkish border is in this network. Country totals below use only the listed boundaries.

| Physical boundary | Original MAE (MW) | With second crossing (MW) | Original and revised hours with opposite sign |
| --- | ---: | ---: | ---: |
| Bulgaria–Greece | 554.38 | 653.26 | 3 and 3 |
| Bulgaria–Romania | 112.71 | 106.26 | 2 and 2 |
| Greece–southern Italy | 607.96 | 607.96 | 4 and 4 |
| Bulgaria–Serbia | 246.46 | 253.72 | 2 and 2 |
| Bulgaria–North Macedonia | 193.28 | 157.46 | 3 and 3 |
| Greece–North Macedonia | 850.10 | 773.53 | 5 and 5 |
| Greece–Albania | 320.68 | 310.19 | 2 and 2 |
| All 49 border-hours | 412.23 | 408.91 | 21 and 21 |

Twenty-four border-hours improved, 18 worsened and seven changed by less than 0.0001 MW. The modeled Bulgarian net export averaged +305.71 MW against −274.37 MW metered. Greece averaged −39.70 MW against +1,034.56 MW metered. The country MAEs stayed at 580.08 MW and 1,109.01 MW respectively. Additional crossing capacity redistributes flows without resolving the mismatch in national positions.

The [Bulgarian market experiment](bulgarian-capacity.md) altered commercial exchanges over the week. In the 28 selected quarters its two sets of transfer limits produced identical bus demand, dispatch, headroom and market balancing inputs. Repeating the physical solves with both sets confirms that they yield the same flows here. The paired cases contribute no additional measured hours.

## What changes the solution

Holding the original bus injections and controllable transfers fixed and solving the passive network with the new line changed Bulgaria–Greece exports by up to 256.55 MW. This diagnostic exceeded a branch limit in 16 quarters by at most 0.189 MW. Reoptimizing restored feasibility and changed those exports by at most another 1.17 MW. Only the constrained solutions enter the scores.

Both HiGHS dual simplex and interior point solved all requested cases. The [audit](../euroenergy/balkan_grid_audit.py) reopens all 224 dispatches, checks their source and file hashes, recomputes feasible redispatch and objectives, and verifies thermal limits, nodal balance and passive angle equations to 0.0001 MW. The original opening dual simplex result matched the March archive exactly. There was no additional grid load shedding or artificial balancing in the sample. Upward and downward redispatch each fell from 5,698.34 to 5,696.12 MWh. Solver time summed over both market cases was 534.3 and 529.7 seconds for dual simplex on the original and extended grids and 262.6 and 284.7 seconds for interior point. The runs overlapped on one machine.

### A British control explains a 4,500 MW solver difference

The largest solver difference on the seven measured boundaries was 0.000017 MW or less. Elsewhere the internal British AC line `way/635640632-400` differed by 4,500 MW. On 24 March at 12:15 UTC the original grid's two solutions sent −2,237.81 and +2,262.19 MW on that line. The neighboring DC link `relation/15775538-600-DC` ran at opposite ends of its ±2,250 MW modeled range.

The [converter path check](../euroenergy/converter_path.py) changes only the link and its two dedicated converters, solves the AC response and intersects every branch's thermal limits. On both grids the monitored line responds by −1 MW per MW of link flow. With reference dispatch, both endpoints passed the network equations for every solver, grid and quarter, giving 224 verified endpoints. The full range left the seven measured crossings unchanged. Choosing the feasible link flow closest to zero reduced the monitored line difference below 0.000001 MW. Differences up to 2,400 MW persisted elsewhere. This is a demonstration of non-unique routing. Determining the actual British link flow would require separate evidence.

## Full-week comparison

The [weekly replay](../euroenergy/balkan_grid_week.py) extends both markets and networks to all 672 quarters of 23–29 March 2026 UTC. The [verified report](benchmarks/march-2026-balkan-grid-week.json) compares four predictions per hour on the same seven ENTSO-E A11 boundaries. The 49 noon comparisons above are a subset of the 1,176 border-hours in each case. All noon estimates reproduced exactly.

The table gives MAE in MW. Revised limits apply the [hourly Bulgarian transfer offers and nominations](bulgarian-capacity.md) to both affected commercial corridors. The second circuit changes only the physical grid.

| Boundary | Original grid | Original grid, revised limits | Second circuit | Second circuit, revised limits |
| --- | ---: | ---: | ---: | ---: |
| Bulgaria–Greece | 451.52 | 440.27 | 585.47 | 561.42 |
| Bulgaria–Romania | 441.85 | 422.63 | 475.02 | 452.76 |
| Greece–southern Italy | 245.99 | 243.09 | 245.18 | 244.83 |
| Bulgaria–Serbia | 155.86 | 158.93 | 164.07 | 167.07 |
| Bulgaria–North Macedonia | 184.57 | 175.49 | 137.92 | 131.60 |
| Greece–North Macedonia | 682.98 | 651.90 | 573.28 | 548.64 |
| Greece–Albania | 289.28 | 274.61 | 269.84 | 255.50 |
| **All 1,176 border-hours** | **350.29** | **338.13** | **350.11** | **337.40** |

Revising the market limits reduced regional MAE on every day with both networks. On the original grid 394 border-hours improved, 196 worsened and 586 changed by at most 0.0001 MW. Bulgaria–Serbia error increased. For Greece, the matched net export MAE fell from 1,152.01 to 1,089.03 MW. Mean modeled net exports still reached only 96.97 MW against 1,020.05 MW metered.

Adding the line with revised market limits reduced regional error by 0.73 MW. The improvement on Greece–North Macedonia masked a 121.15 MW increase on Bulgaria–Greece, where 87 hours had the opposite sign to the meter. The [partial June study](routing-june-diagnostic.md) also cautions against selecting a topology from the March mean alone.

Each grid required 1,011 dispatches. For 333 quarters all five bus arrays matched exactly across the two markets, allowing reuse within that quarter and grid. The original grid used interior point for all solves and took 4,777.0 solver seconds. The extended grid took 4,857.9 seconds, with dual simplex fallback on 28 March at 18:00 and 29 March at 09:30 and 09:45 UTC. Both runs overlapped on one machine.

Redispatch across the four columns was 224.89, 224.04, 224.79 and 223.96 GWh respectively. No grid solution added unmet demand or artificial balancing. The market shortfalls remain. The largest nodal residual was 0.0000981 MW, within the 0.0001 MW tolerance. No branch exceeded its rating. Both audits reproduced the same report byte for byte from the saved solutions and separately generated market files.

After [reproducing the two market runs](bulgarian-capacity.md#reproduction), use a fresh directory for each topology. Rerunning the first two commands resumes the respective jobs. The last two commands require both completed summaries and verify the same saved solutions against separate market builds.

```powershell
$week = "$work/grid-week-01"
python -m euroenergy.balkan_grid_week --runs "$work/first" --output "$week/original"
python -m euroenergy.balkan_grid_week --runs "$work/first" --output "$week/extended" --add-crossing
python -m euroenergy.balkan_grid_week_audit --runs "$work/first" --grid-root $week --output "$week/verified-a.json"
python -m euroenergy.balkan_grid_week_audit --runs "$work/second" --grid-root $week --output "$week/verified-b.json"
Get-FileHash -LiteralPath "$week/verified-a.json", "$week/verified-b.json"
```

The [weekly audit](../euroenergy/balkan_grid_week_audit.py) recomputes dispatch feasibility and all 1,176 hourly border comparisons per case, checks the noon results against the previous study and reports the effects of topology and market limits separately. Incomplete weeks are ineligible.

## Reproduction

First recreate the [two market runs](bulgarian-capacity.md#reproduction). Use the same `$work`, original March grid, dated country assignments and local network capture under `data/raw/balkan-network-2026/osm-v0.7-01`. The four commands can resume from verified per-quarter receipts.

```powershell
python -m euroenergy.balkan_grid --runs "$work/first" --method highs-ds --output "$work/grid-ds-01"
python -m euroenergy.balkan_grid --runs "$work/first" --method highs-ipm --output "$work/grid-ipm-01"
python -m euroenergy.balkan_grid --runs "$work/first" --method highs-ds --add-crossing --output "$work/grid-ds-second-01"
python -m euroenergy.balkan_grid --runs "$work/first" --method highs-ipm --add-crossing --output "$work/grid-ipm-second-01"
python -m euroenergy.balkan_grid_audit --runs "$work/first" --grid-root $work --output "$work/grid-a.json"
python -m euroenergy.balkan_grid_audit --runs "$work/second" --grid-root $work --output "$work/grid-b.json"
Get-FileHash -LiteralPath "$work/grid-a.json", "$work/grid-b.json"
python -m pytest -q tests/test_balkan_grid.py
```

The two audits of the same physical solutions reproduced the same report byte for byte. Fresh optimization runs have different timings and summary hashes. Compare their numerical results with the stated tolerances. To recheck the public files in a new directory, run `python -m euroenergy.balkan_grid_sources --acquire data/raw/balkan-network-2026/osm-v0.7-02`. A new capture requires separate review before changing any pinned receipts.
