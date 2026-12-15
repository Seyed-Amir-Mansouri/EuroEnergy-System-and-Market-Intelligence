# Why July French exports diverged from meters

The [independent comparison](france-independent.md) improved French regional demand and generation but increased the four-border error at noon. Two separate diagnostics explain why changing the flow solver alone cannot resolve it. We kept the original 6–12 July 2026 UTC inputs, all three historical market configurations and the two frozen spatial cases. This is a retrospective investigation of a regression. No parameters or defaults were fitted to July.

## National energy balance

The [market reconciliation](benchmarks/france-net-position-2026.json) compares simulated net exports against all six represented French borders. Each hour uses the average of four native quarters for Belgium, Germany–Luxembourg, Spain and northern Italy, plus the original hourly values for Switzerland and Great Britain. All 168 hours have paired ENTSO-E A11 physical measurements in both directions. The mean metered net export was **11,955 MW**. Mean commercial exports in Energy-Charts were 12,081 MW. Absolute differences between the two averaged 633 MW. A trading schedule and a physical flow can differ.

| Market replay | Mean export (MW) | Mean export bias (MW) | Net export MAE (MW) | Hours above meter | Lower bound on border MAE at this net position (MW) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 33 areas | 18,737 | +6,782 | 6,802 | 167 | 1,134 |
| 42 areas | 18,480 | +6,525 | 6,553 | 167 | 1,092 |
| 47 areas | 19,156 | +7,201 | 7,201 | 168 | 1,200 |

For any hourly flow pattern preserving a national net position, the sum of absolute border errors must be at least the absolute error of their sum. Divide by six and average over hours to get the last column. Redispatch that changes national output can also change the bound. This comparison covers hourly net positions. It does not extrapolate seven constrained dispatches to a full week.

**The largest mismatch was nuclear generation.** The 47-area case used a previous-week peak of 46,154.4 MW plus 10% as its available nuclear offer of 50,769.84 MW. Simulated generation averaged 49,822 MW, above the Energy-Charts series in all 672 quarters. Energy-Charts averaged 41,049 MW and the sum of RTE regional nuclear production averaged 41,283 MW. The two published series differ by 357 MW MAE on matched half-hours. Production alone cannot determine availability, outages or bid prices.

| Contribution to the 47-area mean net export difference | MW |
| --- | ---: |
| Simulated minus reported nuclear output | +8,773.97 |
| Simulated minus reported output of other fuels | −1,973.71 |
| Separately reported pumping and battery charging | +735.73 |
| Reported generation less reported load, charging and commercial exports | −460.56 |
| Reported commercial exports less physical exports | +125.94 |
| Total | **+7,201.37** |

Every hourly sum reconciles within 0.000001 MW. The storage and residual rows are a bookkeeping split. Adding a separate charging term to the model requires checking the scope of reported load. The residual is retained. The load series matches the replay, with zero French market shedding and artificial balancing. The six commercial series match the archived replay for every quarter. Swiss and British commercial exchanges were fixed inputs. The physical meters remained outside the solver. Energy-Charts partner imports are in GW and use the opposite sign. Their sum differs from the rounded total by up to 2 MW. Both raw exports include an extra timestamp at the exclusive end, removed by timestamp before calculation.

## Solver and route diagnostics

The [routing report](benchmarks/france-routing-2026.json) covers both allocations and solver preferences at 12:00 UTC on each day. The default reproduced every original branch flow exactly. Of 14 dual-simplex-first solves, the 7 July equal-site control fell back to the interior-point method. All 14 interior-point-first solves used that method. Across the paired solutions the largest objective difference was below 0.000063 and the largest individual branch difference was 2,400 MW. None shed load or used artificial balancing.

| First method | Allocation | Dispatch time for seven solves (s) | Measured MAE (MW) | Lower bound at fixed bus injections (MW) |
| --- | --- | ---: | ---: | ---: |
| Dual simplex | Equal sites | 66.93 | 2,085.17 | 2,052.11 |
| Dual simplex | Profiles and shares | 63.61 | 2,321.71 | 2,214.73 |
| Interior point | Equal sites | 27.12 | 2,085.93 | 2,052.11 |
| Interior point | Profiles and shares | 30.05 | 2,284.98 | 2,214.73 |

For each solved point we kept every bus's net injection fixed and minimized and maximized each border separately. All 28 measured pairs lay more than 1 MW outside their respective intervals in each of the four cases. The distance to the nearest interval gives a lower bound. Independently optimized borders need not be jointly attainable. Even this optimistic bound for profiles exceeds the equal-site error under both solver preferences. Routing alone cannot rescue these bus injections. This argument leaves open other redispatch patterns with the same objective.

The direct effect of moving demand and generation is obtained from the passive network equations. Each location change balances within its AC component. Changes in redispatch and converter flows need not balance separately, so we report their joint contribution. The detailed report centers each contribution uniformly in its own component before solving. The offsets cancel when the contributions are added. The maximum reconstruction difference across branches was below 0.000001 MW.

| Mean change in French exports under the original solver preference (MW) | Demand location | Generation location | Redispatch and controls | Total |
| --- | ---: | ---: | ---: | ---: |
| Belgium | −109.15 | +46.09 | −38.52 | −101.57 |
| Switzerland | +56.11 | −68.62 | +375.74 | +363.23 |
| Germany–Luxembourg | +284.42 | +328.55 | +468.68 | +1,081.64 |
| Spain | 0.00 | 0.00 | 0.00 | 0.00 |
| Great Britain | 0.00 | 0.00 | −1,157.71 | −1,157.71 |
| Northern Italy | −231.38 | −306.03 | +503.50 | −33.91 |

The location change alone would exceed at least one branch rating in every snapshot. The modelled 225 kV French underground line `relation/9938273-225` exceeded its 502.728 MW proxy in five of seven snapshots, by up to 160.99 MW. The Swiss 380 kV line `way/1200670020-380` exceeded its 1,698.103 MW proxy in three under the original solver preference. These are diagnostic violations before redispatch. Final dispatches respect the model ratings. Actual operator ratings and the assumed transformer reactances remain unverified.

## Reduced calculation and verification

The 9,869 passive lines and transformers define 76 components including isolated terminals. Collapse each component and use independent cycles of the 105 controllable branches to preserve component balance. This gives 30 free changes. A sparse factorization maps those changes back to AC flows with one reference angle per component. The solver retains each branch's original rating and checks all 336 endpoints against nodal injection, angle and thermal equations. It does not use meter values to select routes.

For all 56 Germany–Luxembourg extrema we independently solved the full 16,711-variable change in flows and angles with zero changes to injections. The largest disagreement was below 0.000001 MW. Including setup, the full checks took 123.12 seconds and the reduced checks took 1.42 seconds on this machine. This speed comparison applies only to fixed-injection range calculations. It excludes market clearing, solving for redispatch and other validation work.

## Reproduce

Use the [French validation archives and outputs](france-independent.md#reproduce). The commands assume the first run is under `$work/one` and the input paths `$rte` and `$a11` are already set. Preserve the prior run and choose a new diagnostic directory. The transfer investigation reads only July, its preceding calibration week and previously verified manifests. These source receipts establish retrospective provenance. Review the [source-specific terms](data-sources.md) before reuse.

```powershell
$check = "$work/diagnostics"
$base = @('--allocations', "$work/one/regional", '--original', "$work/one/grid")
python -m euroenergy.french_solvers @base --output "$check/solvers"
python -m euroenergy.french_route_bounds @base --folder "$check/solvers" --output "$check/limits.json"
python -m euroenergy.french_routing @base --folder "$check/solvers" --check "$check/limits.json" --output "$check/routing.json"
python -m euroenergy.french_balance --rte "$rte/snapshot-01" --archive "$a11/snapshot-01" --retry "$a11/retry-01" --output "$check/net-position.json"
python -m pytest -q tests/test_grid_routing.py tests/test_french_routing.py tests/test_french_grid.py
```

The same dispatch archive regenerated both diagnostic reports byte for byte. Fresh dispatch and range timings can change. Keep the existing grid control and the original acceptance rules. The [March nuclear comparison](france-nuclear.md) tests unit availability on a development week and reports the resulting price and trade errors.
