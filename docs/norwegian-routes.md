# Norwegian cross-border routing and domestic grid flows

Clearing the Nordic market with flow-based constraints improved both the external and domestic flow comparisons in the **23–29 March 2026 UTC development week**. Changing route targets alone improved external accuracy but worsened NO5–NO2. The [four-case report](benchmarks/march-2026-norwegian-routes.json) separates those effects. A [second experiment](benchmarks/march-2026-norwegian-route-limits.json) measures how the missing domestic connection at Varangerbotn and the choice among equally feasible routes affect results.

## Matched comparison

Each case starts with a [47-area European market solution](nordic-domain.md), the [same Norwegian load and hydro allocation](norwegian-spatial.md), eleven external paths on nine borders and the three-line NO5–NO2 cut. Every case uses the nominal grid ratings. The [981 MW Mauranger sensitivity](mauranger-limit.md) is a separate experiment. Earlier Norway-only splits aggregate neighboring markets differently and have a different control.

The table reports mean absolute error in MW. The eight coupled routes contribute **5,376** quarter-hour observations. Adding Great Britain gives **6,048**. The domestic cut has a further **672**. Imports are positive for every external comparison. The domestic direction is NO5 to NO2. The market target columns compare the simulated schedules or projections directly with meters. All grid columns use the regional power-flow solution.

| Market and routing target | Eight routes, target | Eight routes, grid | Nine routes, grid | National net imports, grid | NO5–NO2, target | NO5–NO2, grid | Grid seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Transport, bilateral trades | 796.10 | 609.51 | 562.75 | 2,621.07 | 1,472.82 | 600.78 | 63.55 |
| Same transport dispatch, projected flows | 535.36 | 537.27 | 501.55 | 2,621.07 | 760.88 | 636.17 | 73.59 |
| Flow-based, retained external limits, fixed offers | 301.36 | 309.41 | 280.47 | 1,186.00 | 308.19 | 268.01 | 73.80 |
| Flow-based, retained external limits, reservoir blocks | 468.31 | 466.33 | 421.43 | 2,525.71 | 365.21 | 291.12 | 75.28 |

- **Market dispatch matters.** The first two rows use identical nodal injections, load and headroom. The second row changes only the routing targets. With the same projection method, changing market clearing in the third row reduced net import MAE by 1,435 MW. The third row beat the bilateral control on both the eight-route panel and the domestic cut on every UTC day. Net import error remains substantial.
- **The best case varies by connection.** The reservoir blocks yielded the lowest grid MAE on the five AC borders (200.31 MW). Their MAE across the three coupled converter borders was 909.69 MW against 434.10 MW with fixed offers. Use the fixed-offer case for follow-up on overall grid flows. Keep the [price comparison](nordic-domain.md) separate.
- **Regional balance.** None of the four regional runs shed load or used artificial balancing. Upward plus downward adjustments totalled 0.0168 MWh per run within the solver tolerance. The largest nodal residual was below 0.000001 MW. The wider European market still has shortages and artificial absorption. Omitting its ten diagnostic quarters as a separate check gave 609.35 versus 307.36 MW on the eight borders and 601.46 versus 268.72 MW on the domestic cut for the first and third rows. The primary scores include all 672 quarters.

## What determines the physical route?

Generation and unused plant capacity are rebuilt by bidding zone after combining any reservoir offer blocks. The control must reproduce the archived nodal arrays. All five zones retain their served demand. The projected targets use day-ahead JAO sensitivities and offsets applied to model positions. The British schedule enters once, outside coupled net positions. Its virtual terminal forecast is excluded. The projected sum differs from the market net exchange by at most 1.121 MW. The exterior bus always uses the cleared national balance. Target deviations affect only the second optimization, after minimizing domestic adjustments. Parallel paths initially share targets by nominal MW. The grid must satisfy each individual rating.

**Varangerbotn.** In this network, the 220 kV bus has one Finnish path and no domestic branch. [Operator evidence](pilot-validation.md#maurangerblåfalli-metered-flow-check) identifies a 220/132 kV transformer and missing domestic circuits. For each of the 2,688 case-quarters we rebuilt the site's scheduled demand less generation. The Finnish flow matched that requirement to within 0.000051 MW. In the fixed-offer flow-based case, moving from the market target to this grid raised FI–NO4 error from 25.86 to 68.43 MW. The grid cannot represent transit through that station. Keep its effects separate from evidence of actual Finnish scheduling errors.

We calculated the minimum gross movement of all eleven paths, first with just their ratings and national exchange, then also fixing the Finnish path to the scheduled local deficit. For each path take the point nearest its target within its bounds. Add the absolute remaining national imbalance to the sum of those distances. If aggregate capacity is sufficient, adjusting in one direction attains this bound. This calculation uses no meter readings. Gross movement counts both sides of any reroute.

| Case | Ratings and net only (GWh) | Also fixing isolated terminal (GWh) | Full grid (GWh) | Quarters above second calculation by over 1 kW |
| --- | ---: | ---: | ---: | ---: |
| Bilateral | 303.238 | 320.224 | 366.828 | 221 |
| Transport, projected | 18.312 | 27.756 | 89.807 | 247 |
| Flow-based, fixed offers | 5.652 | 27.501 | 27.501 | 0 |
| Flow-based, blocks | 5.652 | 34.628 | 34.628 | 0 |

For both flow-based cases, the site constraint and simple terminal bounds explain the minimum gross movement to solver tolerance. The full grid allows up to 0.0001 MW of redispatch per quarter, accounting for the small difference from fixing the site exactly. The comparison does not establish how much error a real transformer would remove. Operating limits, impedance and historical switching remain unresolved. No substitute branch was added.

## Converter targets and alternative grid solutions

The GB–NO2 schedule is a fixed historical input. It exceeds the represented 1,400 MW rating in 232 quarters by up to 49 MW. Physical A11 magnitudes exceed it in 198 quarters. Such differences require a check of terminal conventions, losses and applicable historical ratings before changing the model. The scheduled sum still determines national exchange. The power flow may change the individual British route.

For the fixed-offer flow-based case we repeated both optimization stages, kept total absolute path deviation within 0.0001 MW of its minimum, then minimized deviations on either the five converter paths or the six AC paths. The selected group includes both parallel paths where present. The additional solves took 143.73 seconds for the week. Neither variant required unserved load or artificial balancing.

| Tie-breaker | Gross converter change (GWh) | Eight-route MAE (MW) | Nine-route MAE (MW) | NO5–NO2 MAE (MW) |
| --- | ---: | ---: | ---: | ---: |
| Original solver | 16.228 | 309.41 | 280.47 | 268.01 |
| Preserve converter targets first | 2.808 | 304.89 | 275.62 | 266.88 |
| Preserve AC targets first | 16.229 | 309.41 | 280.47 | 268.01 |

Converter priority removed 13.42 GWh of converter movement. The remaining 2.808 GWh came from the British target exceeding the rating. Dutch border MAE fell from 234.07 to 210.02 MW, while NO1–SE3 rose from 401.37 to 410.37 MW. The choice moved NO5–NO2 by an average absolute 14.27 MW for a 1.13 MW reduction in MAE. **No default changed.** These alternatives were investigated after the March comparison. No independent period was used to select them.

## Evidence and reproduction

The solve reads no physical observations. Validation separately checks the archived ENTSO-E A11 physical flows for **23 March 00:00 through 30 March 00:00 UTC exclusive**. Both directional requests for the virtual NO2_NSL and GB pair returned HTTP 200 with reason 999, no matching data. The physical NO2 and GB bidding-zone pair returned all 672 native quarters in both directions. All nine signed series reproduce the original outward-positive normalization after sign reversal. A second capture agrees on all eight coupled routes. The GB pair has one capture. A separate [NO5–NO2 archive](zonal-replay.md) supplies the domestic measurements. A11 is validation-only. These retrospective records provide no evidence of pre-auction availability.

Use the archived [March Nordic cases](nordic-domain.md#reproduction), [spatial inputs](norwegian-spatial.md) and the two A11 captures. The workflow pins the original receipts and the grid and market files. To request all nine pairs separately, supply an ENTSO-E key in the environment and run `python -m euroenergy.nordic_meters --include-gb --acquire --output <new-folder>`. A new capture has its own receipt. Keep the original archive intact.

Two executions produced identical hashes for all four dispatch files and reproduced every score. Timing is recorded separately. The following commands use new result directories. The baseline uses NumPy 2.3.4 and SciPy 1.17.1. Byte comparisons require the same solver, CSV serialization and source file conventions.

```powershell
$base = 'outputs/data-foundation/nordic-domain'
$one = "$base/routes-reproduction"
$two = "$base/routes-repeat"
$limits = "$base/route-limits-reproduction"
python -m euroenergy.norwegian_routes --output $one
python -m euroenergy.norwegian_route_validation --folder $one --output "$one/scores.json"
python -m euroenergy.norwegian_routes --output $two
python -m euroenergy.norwegian_route_limits --folder $one --output $limits
python -m euroenergy.norwegian_route_validation --folder $one --priorities $limits --repeat $two --output "$limits/scores.json"
python -m pytest -q tests/test_nordic_replay.py tests/test_norwegian_routes.py tests/test_norwegian_route_limits.py
```

The Germany–Luxembourg forecast holdout remains separate and sealed.
