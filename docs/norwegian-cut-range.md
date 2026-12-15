# How much the solver changes Norwegian flows

The combined hydro and municipal allocation improved weekly NO5 to NO2 flow MAE by **37.19 to 43.07 MW** under three flow selection rules for 23–29 March 2026 UTC. The improvement holds for each tested rule. The LP also permits other solutions, including ones that reverse the ranking. The [machine-readable results](benchmarks/march-2026-cut-range.json) include input hashes, daily errors, solver counts and constraint residuals.

| Selection rule | Equal weights MAE (MW) | Combined MAE (MW) | Improvement (MW) | Days improved |
| --- | ---: | ---: | ---: | ---: |
| Default dual simplex | 453.87 | 410.80 | 43.07 | 7 |
| Interior point for the schedule step | 450.65 | 413.47 | 37.19 | 6 |
| Midpoint of the attainable cut interval | 450.65 | 412.30 | 38.35 | 7 |

The archived default flows reproduced to within 0.000001 MW. The interior-point comparison slightly worsened on 26 March. Keep the existing default. These results concern the development week and one cut. They do not establish which selection rule will work better in another week.

| Diagnostic | Equal weights | Combined |
| --- | ---: | ---: |
| Mean difference between methods before matching paths (MW) | 209.74 | 256.60 |
| Mean difference after matching paths (MW) | 23.46 | 26.21 |
| Quarters with a difference over 1 MW after matching paths | 328 | 377 |
| Mean feasible interval width (MW) | 45.65 | 51.97 |
| Maximum feasible interval width (MW) | 150.28 | 168.86 |
| Quarters with width over 100 MW | 139 | 160 |
| Quarters allowing both directions by more than 1 MW | 21 | 31 |
| Meter outside interval by over 1 MW | 637 | 627 |
| Diagnostic minimum to maximum MAE (MW) | 428.92–473.47 | 388.17–438.28 |
| Time for six solves per quarter (seconds, whole week) | 125.64 | 100.71 |

All 8,064 solves used their requested method without a fallback. The secondary objective greatly reduced solver dependence. Even a choice informed by the meter could only reduce the combined MAE to 388.17 MW under these constraints. Taking the two cases' permissible outcomes independently gives a weekly benefit from **−9.36 to +85.30 MW**. This range describes what is possible under the solver constraints. The meter never enters the optimization.

The [next comparison](norwegian-cut-limits.md) separates how much the path objective, AC line ratings and transformer ratings constrain those intervals.

## Method and limits

Both cases use the [March Norwegian spatial replay](norwegian-spatial.md), the same 672 UTC quarters, market schedules, branches, thermal limits and ENTSO-E A11 observations. The signed cut has three lines. The equal-site control and combined hydro and municipal allocation both hold the country's simulated net exchange fixed. External trading partners are represented by a balance equation. This regional study makes no assertion about feasibility elsewhere in Europe.

Each case solves six linear programs per quarter. Two compare HiGHS dual simplex and interior point on minimum redispatch. Two compare the methods again on minimum absolute deviation from the eleven external path schedules. They share the original dual simplex action limits so the second comparison isolates solver choice at that stage. The last two minimize and maximize signed NO5 to NO2 flow while holding the action limits and the optimal total absolute path deviation to within 0.0001 MW. The first-stage allowance for aggregate up and down redispatch remains 0.0001 MW. The check rejects unserved load or artificial balance over 0.00001 MW, invalid solver outputs, branch bound violations over 0.00001 MW or equation residuals over 0.0001 MW. The report counts the actual method used at each stage, including any fallback.

The midpoint is fixed before scoring. A convex combination of two feasible LP solutions is feasible, so averaging the two endpoints gives an attainable flow for this one cut. Different cuts' midpoints need not share one dispatch. The interval quantifies choices the LP allows given its inputs and objective tolerances. It gives no probability or confidence level.

The scoring step opens observations only after verifying both complete runs. It checks the source receipt, XML digests, signed cut, original flows, redispatch and path changes. The diagnostic lower error is the distance from the meter to the feasible interval, zero inside it. The upper error is the distance to the farther endpoint. These extremes select a solution with knowledge of the meter and cannot be used as forecast or reconstruction scores. Quarters have separate network solves, so their mean distances bound the whole week's MAE for this fixed market trajectory.

## Reproduction

Use the archived `split-eur` market replay and the `spatial`, `spatial-control` and `spatial-both` directories from the [allocation workflow](norwegian-spatial.md#reproduce-the-comparison). Adjust directory names together for a fresh run. The solve command can resume after complete blocks of 24 quarters with matching inputs, code and package versions. The validator writes a new file.

```powershell
python -u -m euroenergy.norwegian_cut_range --replay outputs/data-foundation/market-geography/no-march-2026/split-eur --grid-dir data/grid --registry data/norway-market-march-2026.json --crosswalk outputs/data-foundation/commodities/other-non-res/norway-march-electrical --country-assignments data/raw/pilot-market-geography/norway-march-2026/fingrid-utsjoki/replay-country-assignments.csv --spatial outputs/data-foundation/market-geography/no-march-2026/spatial --output outputs/data-foundation/market-geography/no-march-2026/cut-range-01
python -m euroenergy.cut_range_validation --solutions outputs/data-foundation/market-geography/no-march-2026/cut-range-01 --spatial outputs/data-foundation/market-geography/no-march-2026/spatial --observations data/raw/entsoe/no5-no2-20260323-20260330 --output outputs/data-foundation/market-geography/no-march-2026/cut-range-01/summary.json
python -m pytest -q --tb=short tests/test_cut_range.py tests/test_zonal_flow.py tests/test_regional_grid.py
```
